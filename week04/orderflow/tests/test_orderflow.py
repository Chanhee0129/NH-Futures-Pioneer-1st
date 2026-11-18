"""오프라인 테스트. NH·Claude 접속 없음.

fixtures/real_nh_demo_ws_20261106.jsonl: 2026-11-06 09:17 KST NH DEMO 웹소켓에서 실제 수신한 국내 KA/KB
(A676C000, 3년국채선물 12월물) 메시지. 오류 감사 기록에서 시세 필드만 추출했다.
E2E 테스트는 이 실제 호가 본문을 시각만 다시 배치해 재생하고, 진입 임계값을 테스트에서만 낮춘다
(실제 신호 판단이 아니라 주문·체결·청산 배관 확인용).
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from orderflow.book import Bar, MinuteBars, parse_kb, persistent_signal, BookError
from orderflow.brokers import FakeBroker
from orderflow.config import StrategyConfig
from orderflow.engine import Engine
from orderflow.nh import KST

FIXTURE = Path(__file__).parent / "fixtures" / "real_nh_demo_ws_20261106.jsonl"
SYM = "A676C000"


def real_rows():
    return [json.loads(l) for l in FIXTURE.read_text(encoding="utf-8").splitlines() if l.strip()]


def real_kb():
    return [r for r in real_rows() if r["header"]["action_code"] == "KB"]


T0 = datetime(2026, 11, 19, 10, 30, 0, tzinfo=KST)


def test_real_kb_imbalance_formula():
    body = real_kb()[0]["body"]
    book = parse_kb(body, T0, SYM)
    bid = sum(float(body[f"bid_qty_{i}"]) for i in range(1, 6))
    ask = sum(float(body[f"ask_qty_{i}"]) for i in range(1, 6))
    assert book.bid_qty == bid and book.ask_qty == ask
    assert book.imbalance == pytest.approx((bid - ask) / (bid + ask))
    assert book.best_bid < book.best_ask


def test_all_real_kb_rows_parse_and_bounded():
    values = [parse_kb(r["body"], T0, SYM).imbalance for r in real_kb()]
    assert len(values) >= 15
    assert all(-1 <= v <= 1 for v in values)


def test_kb_validation_rejects_missing_level_and_crossed_book():
    body = dict(real_kb()[0]["body"])
    body.pop("bid_qty_5")
    with pytest.raises(BookError):
        parse_kb(body, T0, SYM)
    body = dict(real_kb()[0]["body"])
    body["bid_pric_1"] = body["ask_pric_1"]
    with pytest.raises(BookError):
        parse_kb(body, T0, SYM)
    with pytest.raises(BookError):
        parse_kb(real_kb()[0]["body"], T0, "A056C000")


def _bar(minute, imb, n=10, complete=True):
    b = Bar(T0 + timedelta(minutes=minute), snapshots=n, imbalance_sum=imb * n, complete=complete)
    return b


def test_persistent_signal_rules():
    assert persistent_signal([_bar(0, .4), _bar(1, .35), _bar(2, .3)]).side == "LONG"
    assert persistent_signal([_bar(0, -.4), _bar(1, -.35), _bar(2, -.31)]).side == "SHORT"
    assert persistent_signal([_bar(0, .5), _bar(1, -.1), _bar(2, .9)]) is None          # 방향 불일치
    assert persistent_signal([_bar(0, .2), _bar(1, .2), _bar(2, .2)]) is None           # 평균 미달
    assert persistent_signal([_bar(0, .5), _bar(2, .5), _bar(3, .5)]) is None           # 연속 아님
    assert persistent_signal([_bar(0, .5), _bar(1, .5, complete=False), _bar(2, .5)]) is None


def test_minute_bars_close_and_gap_breaks_continuity():
    bars = MinuteBars(min_snapshots=2)
    rows = real_kb()
    for i in range(3):
        bars.add(parse_kb(rows[i]["body"], T0 + timedelta(seconds=10 * i), SYM))
    closed = bars.advance(T0 + timedelta(minutes=3, seconds=2))
    assert [b.complete for b in closed] == [True, False, False]


class Log(list):
    def __call__(self, kind, **data):
        self.append({"type": kind, **data})

    def types(self):
        return [e["type"] for e in self]


class ScriptedDecider:
    """테스트 대역. 실제 실행은 ClaudeDecider만 사용한다."""

    def __init__(self, entry="ENTER_LONG", position=("HOLD", "EXIT")):
        self.entry, self.position, self.calls = entry, list(position), []

    def __call__(self, payload):
        self.calls.append(payload)
        if payload["state"] == "FLAT":
            d = self.entry
        else:
            d = self.position.pop(0) if self.position else "HOLD"
        return {"decision": d, "confidence": 0.6, "reason": "test", "valid": True, "source": "test"}


def make_engine(decider, **cfg_over):
    base = dict(symbol=SYM, name="3년국채 실제 호가 재생", multiplier=1_000_000, tick_size=0.01,
                entry_threshold=0.05, min_snapshots_per_bar=3, max_spread_ticks=2,
                entry_start="09:00", entry_cutoff="15:00", flatten_time="15:20",
                stop_loss_ticks=50, max_notional_krw=1e9)
    cfg = StrategyConfig(**{**base, **cfg_over})
    log = Log()
    holder = {}
    broker = FakeBroker(lambda: holder["e"].book)
    eng = Engine(cfg, broker, decider, log, sleep=lambda s: None)
    holder["e"] = eng
    return eng, broker, log


def replay(eng, minutes, start=T0, per_minute=6, rows=None):
    """실제 KB 본문을 분당 per_minute개씩 시각만 재배치해 공급."""
    rows = rows or real_kb()
    k = 0
    now = start
    for m in range(minutes):
        for s in range(per_minute):
            now = start + timedelta(minutes=m, seconds=s * (60 // per_minute))
            r = rows[k % len(rows)]
            k += 1
            body = {**r["body"], "exch_tm": now.strftime("%H%M%S")}  # 재배치한 수신 시각에 맞춤
            eng.on_market({"header": r["header"], "body": body}, now)
            eng.step(now)
    return now


def positive_rows():
    return [r for r in real_kb() if parse_kb(r["body"], T0, SYM).imbalance > 0.05]


def test_fakebroker_e2e_entry_fill_exit_reconcile():
    dec = ScriptedDecider("ENTER_LONG", ("HOLD", "EXIT"))
    eng, broker, log = make_engine(dec)
    rows = positive_rows()
    assert rows, "실제 기록에 양(+) 불균형 호가가 필요"
    now = replay(eng, 7, rows=rows)
    t = log.types()
    assert "signal" in t and "llm_decision" in t
    assert t.index("risk_check") < t.index("order_send") < t.index("fill") < t.index("position_open")
    assert "position_closed" in t
    closed = next(e for e in log if e["type"] == "position_closed")
    assert closed["reason"] == "llm_exit"
    assert [o["side"] for o in broker.sent][:2] == ["BUY", "SELL"]
    recs = [e for e in log if e["type"] == "reconcile"]
    assert all(r["ok"] for r in recs)
    assert eng.shutdown(now) is True
    assert broker.position == 0


def test_llm_no_trade_blocks_order():
    dec = ScriptedDecider("NO_TRADE")
    eng, broker, log = make_engine(dec)
    replay(eng, 6, rows=positive_rows())
    assert dec.calls and not broker.sent
    assert "no_trade" in log.types()


def test_llm_opposite_side_is_not_executed():
    dec = ScriptedDecider("ENTER_SHORT")
    eng, broker, log = make_engine(dec)
    replay(eng, 6, rows=positive_rows())
    assert not broker.sent


def test_max_hold_forces_exit():
    dec = ScriptedDecider("ENTER_LONG", ())  # 보유 중 HOLD만
    eng, broker, log = make_engine(dec, max_hold_seconds=120, max_entries_per_day=1)
    replay(eng, 9, rows=positive_rows())
    closed = [e for e in log if e["type"] == "position_closed"]
    assert closed and closed[0]["reason"] == "max_hold_10min"
    assert broker.position == 0


def test_stale_quote_blocks_entry_before_llm():
    dec = ScriptedDecider("ENTER_LONG")
    eng, broker, log = make_engine(dec, max_quote_age_seconds=0.5)
    # 분 경계에서 마지막 호가가 오래된 상태로 신호가 평가되도록 advance만 호출
    rows = positive_rows()
    for m in range(3):
        for s in range(4):
            at = T0 + timedelta(minutes=m, seconds=s)
            eng.on_market({"header": rows[0]["header"],
                           "body": {**rows[s % len(rows)]["body"], "exch_tm": at.strftime("%H%M%S")}}, at)
    eng.step(T0 + timedelta(minutes=3, seconds=5))  # 세 번째 구간이 오래된 호가 상태에서 닫힘
    blocks = [e for e in log if e["type"] == "risk_block"]
    assert blocks and any(r.startswith("quote_stale") for r in blocks[-1]["reasons"])
    assert not broker.sent


class UnknownOrderOutcome(Exception):
    pass


def test_unknown_order_outcome_hard_blocks_new_orders():
    dec = ScriptedDecider("ENTER_LONG")
    eng, broker, log = make_engine(dec)

    def boom(*a, **k):
        raise UnknownOrderOutcome("response_unconfirmed")
    broker.market_order = boom
    replay(eng, 8, rows=positive_rows())
    assert "order_status_unknown" in eng.hard_blocks
    sends = [e for e in log if e["type"] == "order_send"]
    assert len(sends) == 1  # 재전송·추가 진입 없음


def test_pending_order_blocks_entry_at_risk_stage():
    dec = ScriptedDecider("ENTER_LONG", ())
    eng, broker, log = make_engine(dec, max_hold_seconds=120)
    real_account = broker.account

    def wrong(symbol):
        acct = real_account(symbol)
        return {**acct, "pending": 1}
    broker.account = wrong
    replay(eng, 5, rows=positive_rows())
    assert "account_not_flat" not in eng.hard_blocks
    t = log.types()
    # pending 1이 보이므로 risk 단계에서 차단되어 주문 없음
    assert not broker.sent and "risk_check" in t


def test_forced_flatten_time():
    dec = ScriptedDecider("ENTER_LONG", ())
    eng, broker, log = make_engine(dec, flatten_time="10:34", max_hold_seconds=3600)
    replay(eng, 6, rows=positive_rows())
    closed = [e for e in log if e["type"] == "position_closed"]
    assert closed and closed[0]["reason"] == "forced_flatten_time"


def test_wide_spread_blocks():
    dec = ScriptedDecider("ENTER_LONG")
    eng, broker, log = make_engine(dec, max_spread_ticks=0)
    replay(eng, 5, rows=positive_rows())
    assert not broker.sent
    assert any("spread_wide" in r for e in log if e["type"] == "risk_block" for r in e["reasons"])


def test_live_requires_demo_orders_and_daily_approval():
    from orderflow import runner
    with pytest.raises(SystemExit, match="demo-orders"):
        runner.main(["live"])
    with pytest.raises(SystemExit, match="APPROVE"):
        runner.main(["live", "--demo-orders", "--approve", "APPROVE A056C000 20200101"])


def test_order_window_guard_blocks_outside_window():
    from orderflow import nh

    class P:
        environ = {"NH_ENV": "DEMO"}

        def get_access_token(self):
            return "x"
    b = nh.OrderflowBroker(provider=P(), orders_enabled=True, order_window=("09:46", "16:33"))
    b.order_day = datetime(2026, 11, 19).date()
    b.now = lambda: datetime(2026, 11, 19, 9, 40, tzinfo=KST)
    with pytest.raises(nh.BrokerNotSent):
        b.send_order("A056C000", "BUY", 1)
    b.now = lambda: datetime(2026, 11, 19, 16, 40, tzinfo=KST)
    with pytest.raises(nh.BrokerNotSent):
        b.send_order("A056C000", "BUY", 1)
    with pytest.raises(nh.BrokerNotSent):  # 2계약 금지
        b.now = lambda: datetime(2026, 11, 19, 11, 0, tzinfo=KST)
        b.send_order("A056C000", "BUY", 2)
    assert b.orders_sent == 0


def test_terminal_renders_trace(tmp_path):
    from orderflow import terminal
    dec = ScriptedDecider("ENTER_LONG", ("EXIT",))
    eng, broker, log = make_engine(dec)
    replay(eng, 6, rows=positive_rows())
    with (tmp_path / "events.jsonl").open("w", encoding="utf-8") as fh:
        fh.write(json.dumps({"seq": 0, "ts": T0.isoformat(), "type": "run_start", "mode": "TEST",
                             "config": eng.cfg.to_dict()}) + "\n")
        for i, e in enumerate(log, 1):
            fh.write(json.dumps({"seq": i, "ts": T0.isoformat(), **e}, default=str) + "\n")
    html = terminal.render(tmp_path)
    assert "ENTER_LONG" in html and "llm_exit" in html and "EXPLORATORY_UNVALIDATED" in html


def test_post_fill_account_mismatch_blocks_and_adopts_account():
    dec = ScriptedDecider("ENTER_LONG", ())
    eng, broker, log = make_engine(dec, max_hold_seconds=120)
    real_account = broker.account
    state = {"fills": 0}
    real_order = broker.market_order

    def order(*a, **k):
        state["fills"] += 1
        return real_order(*a, **k)

    def account(symbol):
        acct = real_account(symbol)
        if state["fills"]:  # 체결 후 계좌가 2계약으로 보이는 불일치
            return {**acct, "position": acct["position"] * 2}
        return acct
    broker.market_order, broker.account = order, account
    replay(eng, 6, rows=positive_rows())
    assert "account_mismatch" in eng.hard_blocks
    assert any(e["type"] == "position_adopted" for e in log) or eng.position is None
