"""NH client / approval gate / DEMO mirror safety. Mocks only - no network, no orders."""
import json
import time
from datetime import datetime

import pytest
import requests

from ai_futures_league.execution import approval
from ai_futures_league.execution.approval import ApprovalError, ApprovalGate, OrderPermit, write_approval
from ai_futures_league.execution.nh_client import NHDemoClient, NHError
from ai_futures_league.settings import ConfigError, KST, config_hash


class Resp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self.content = json.dumps(data or {}).encode()


class FakeSession:
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def mount(self, *a):
        pass

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return self.handler(url, kw)


def env(tmp_path, text):
    p = tmp_path / "demo.env"
    p.write_text(text, encoding="utf-8")
    return p


GOOD = "NH_ENV=DEMO\nNH_DEMO_OVERSEAS_APP_KEY=k123456789\nNH_DEMO_OVERSEAS_APP_SECRET=s" + "x" * 31 + "\n"


def client(tmp_path, handler, text=GOOD):
    return NHDemoClient(env_file=env(tmp_path, text), session=FakeSession(handler), min_interval=0)


def ok_handler(url, kw):
    if url.endswith("/token"):
        return Resp(200, {"access_token": "tok", "token_type": "Bearer"})
    return Resp(200, {"Occurs1": [], "nrec": "0"})


def test_demo_only_credentials(tmp_path):
    with pytest.raises(ConfigError):
        client(tmp_path, ok_handler, GOOD.replace("NH_ENV=DEMO", "NH_ENV=REAL"))
    with pytest.raises(ConfigError):
        client(tmp_path, ok_handler, GOOD + "NH_API_HOST=https://api.futures.co.kr\n")
    with pytest.raises(ConfigError):
        client(tmp_path, ok_handler, "NH_ENV=DEMO\n")
    c = client(tmp_path, ok_handler)
    assert c.environment == "DEMO"
    assert all(u.startswith("https://apidemo.futures.co.kr") for u, _ in c._session.calls)


def test_read_allowlist_and_auth_error(tmp_path):
    c = client(tmp_path, ok_handler)
    with pytest.raises(NHError):
        c.read("order", {})
    bad = client(tmp_path, lambda u, kw: Resp(401, {"msg": "no"}))
    with pytest.raises(NHError):
        bad.authenticate()


def test_secrets_redacted_in_errors(tmp_path):
    def h(url, kw):
        if url.endswith("/token"):
            return Resp(200, {"access_token": "tok-secret", "token_type": "Bearer"})
        return Resp(500, {"msg": "token tok-secret leaked k123456789"})
    c = client(tmp_path, h)
    with pytest.raises(NHError) as e:
        c.read("deposit", {})
    assert "tok-secret" not in str(e.value) and "k123456789" not in str(e.value)


def test_order_requires_valid_permit(tmp_path):
    c = client(tmp_path, ok_handler)
    c.authenticate()
    with pytest.raises(NHError):
        c.send_order(None, sym="MGCG27", side="LONG", qty=1, closing=False)
    p = OrderPermit(c.account_tag, "MGCG27", "LONG", 1, False)
    with pytest.raises(NHError):
        c.send_order(p, sym="MCLF27", side="LONG", qty=1, closing=False)        # symbol mismatch
    expired = OrderPermit(c.account_tag, "MGCG27", "LONG", 1, False, issued=time.monotonic() - 10)
    with pytest.raises(NHError):
        c.send_order(expired, sym="MGCG27", side="LONG", qty=1, closing=False)
    wrong_acct = OrderPermit("other", "MGCG27", "LONG", 1, False)
    with pytest.raises(NHError):
        c.send_order(wrong_acct, sym="MGCG27", side="LONG", qty=1, closing=False)
    assert not any(u.endswith("/order") for u, _ in c._session.calls)


def test_order_timeout_is_unknown_and_never_resent(tmp_path):
    def h(url, kw):
        if url.endswith("/token"):
            return Resp(200, {"access_token": "tok", "token_type": "Bearer"})
        raise requests.Timeout()
    c = client(tmp_path, h)
    c.authenticate()
    p = OrderPermit(c.account_tag, "MGCG27", "LONG", 1, False)
    r = c.send_order(p, sym="MGCG27", side="LONG", qty=1, closing=False)
    assert r["outcome"] == "UNKNOWN"
    assert sum(u.endswith("/order") for u, _ in c._session.calls) == 1
    with pytest.raises(NHError):                                               # permit is single-use
        c.send_order(p, sym="MGCG27", side="LONG", qty=1, closing=False)


def test_order_ack_and_reject(tmp_path):
    def h(url, kw):
        if url.endswith("/token"):
            return Resp(200, {"access_token": "tok", "token_type": "Bearer"})
        return Resp(200, {"ord_no": "0000123", "err_cd": "0"}) if kw["json"]["trd_div_cd"] == "1" else Resp(200, {"err_cd": "5021", "msg": "x"})
    c = client(tmp_path, h)
    c.authenticate()
    assert c.send_order(OrderPermit(c.account_tag, "MGCG27", "LONG", 1, False), sym="MGCG27", side="LONG", qty=1,
                        closing=False) == {"outcome": "ACK", "order_id": "123", "code": "OK"}
    assert c.send_order(OrderPermit(c.account_tag, "MGCG27", "SHORT", 1, True), sym="MGCG27", side="SHORT", qty=1,
                        closing=True)["outcome"] == "REJECTED"
    with pytest.raises(NHError):
        c.send_order(OrderPermit(c.account_tag, "MGCG27", "LONG", 2, False), sym="MGCG27", side="LONG", qty=2, closing=False)


# ------------------------------------------------------------------ approval gate
def at(h, m):
    return lambda: datetime(2026, 11, 30, h, m, tzinfo=KST)


def approve(cfg, tag="tag1", **kw):
    args = dict(date="2026-11-30", account_tag=tag, agent=cfg["nh_demo"]["designated_agent"], max_contracts=1,
                daily_loss_usd=100, window="15:00-18:00", no_new_entry="17:45", flatten="17:55",
                confirm=f"I APPROVE NH DEMO ORDERS FOR 2026-11-30 AGENT {cfg['nh_demo']['designated_agent']}", cfg=cfg)
    args.update(kw)
    return write_approval(**args)


def test_gate_blocks_without_approval(flags, cfg):
    g = ApprovalGate("tag1", "M-A", environment="DEMO", cfg=cfg, clock=at(15, 5))
    with pytest.raises(ApprovalError, match="NO_APPROVAL"):
        g.permit(symbol="MGCG27", side="LONG", qty=1, closing=False)


def test_write_approval_requires_exact_phrase_and_designated_agent(flags, cfg):
    with pytest.raises(ApprovalError):
        approve(cfg, confirm="yes")
    with pytest.raises(ApprovalError):
        approve(cfg, agent="N-B", confirm="I APPROVE NH DEMO ORDERS FOR 2026-11-30 AGENT N-B")
    with pytest.raises(ApprovalError):
        approve(cfg, max_contracts=3)
    with pytest.raises(ApprovalError):
        approve(cfg, daily_loss_usd=500)


def test_gate_conditions(flags, cfg):
    approve(cfg)
    mk = lambda **kw: ApprovalGate(kw.get("tag", "tag1"), kw.get("agent", "M-A"), environment=kw.get("env", "DEMO"),
                                   cfg=cfg, clock=kw.get("clock", at(15, 5)))
    assert isinstance(mk().permit(symbol="MGCG27", side="LONG", qty=1, closing=False), OrderPermit)
    for kw, reason in [({"env": "REAL"}, "ENVIRONMENT_NOT_DEMO"), ({"tag": "other"}, "ACCOUNT_MISMATCH"),
                       ({"agent": "M-B"}, "AGENT_MISMATCH"), ({"clock": at(14, 50)}, "OUTSIDE_APPROVED_WINDOW"),
                       ({"clock": lambda: datetime(2026, 12, 1, 15, 5, tzinfo=KST)}, "NO_APPROVAL_FOR_TODAY")]:
        with pytest.raises(ApprovalError, match=reason):
            mk(**kw).permit(symbol="MGCG27", side="LONG", qty=1, closing=False)
    late = mk(clock=at(17, 50))
    with pytest.raises(ApprovalError, match="NO_NEW_ENTRY"):
        late.permit(symbol="MGCG27", side="LONG", qty=1, closing=False)
    assert late.permit(symbol="MGCG27", side="SHORT", qty=1, closing=True)      # closing still allowed
    with pytest.raises(ApprovalError, match="QTY_ABOVE"):
        mk().permit(symbol="MGCG27", side="LONG", qty=2, closing=False)
    (flags / "STOP").write_text("x")
    with pytest.raises(ApprovalError, match="STOP_FLAG"):
        mk().permit(symbol="MGCG27", side="LONG", qty=1, closing=False)
    assert mk().permit(symbol="MGCG27", side="SHORT", qty=1, closing=True)
    (flags / "KILL").write_text("x")
    with pytest.raises(ApprovalError, match="KILL"):
        mk().permit(symbol="MGCG27", side="SHORT", qty=1, closing=True)


def test_gate_config_hash_binding(flags, cfg):
    approve(cfg)
    changed = json.loads(json.dumps(cfg))
    changed["risk"]["max_trade_loss_usd"] = 500
    g = ApprovalGate("tag1", "M-A", environment="DEMO", cfg=changed, clock=at(15, 5))
    with pytest.raises(ApprovalError, match="CONFIG_HASH"):
        g.permit(symbol="MGCG27", side="LONG", qty=1, closing=False)


# ------------------------------------------------------------------ DEMO mirror
class FakeNH:
    environment = "DEMO"
    account_tag = "tag1"

    def __init__(self, positions=(), pending=(), send="ACK", fill=True):
        self._pos, self._pend, self.send, self.fill = list(positions), list(pending), send, fill
        self.sent, self.hist = [], []

    def positions(self):
        return self._pos

    def orders(self, pending_only=False):
        return self._pend if pending_only else self.hist

    def deposit_view(self):
        return {"ord_psb_amt": 99000.0, "fee": 0.0, "cls_pl_amt": 0.0}

    def orderable(self, sym, price=None):
        return {"buy": 5, "sell": 5}

    def send_order(self, permit, *, sym, side, qty, closing, limit_price=None, cancel_order_id=None):
        assert permit.valid_for(self.account_tag, sym, side, qty, closing)
        permit.consume()
        self.sent.append((sym, side, closing))
        oid = str(101 + len(self.hist))
        if self.send == "ACK" and self.fill:
            self.hist.append({"order_id": oid, "symbol": sym, "side": side, "qty": 1, "filled": 1, "remaining": 0,
                              "status": "FILLED", "avg_price": 3600.0 if side == "LONG" else 3601.0})
        return {"outcome": self.send, "order_id": oid if self.send == "ACK" else None, "code": "OK"}


def mirror(cfg, nh, clock=at(15, 5)):
    from ai_futures_league.execution.nh_demo_engine import NHDemoMirror
    from ai_futures_league.market_data.specs import specs
    gate = ApprovalGate("tag1", "M-A", environment="DEMO", cfg=cfg, clock=clock)
    return NHDemoMirror(client=nh, gate=gate, agent="M-A", contracts={"MGC": "MGCG27"}, specs=specs(cfg), cfg=cfg,
                        ledger_path=approval.APPROVAL_DIR.parent / "orders.jsonl", sleep=lambda s: None, fill_wait_s=0.2)


INTENT = {"product": "MGC", "side": "LONG", "stop_loss": 3596.0, "take_profit": 3610.0}


def test_mirror_sends_nothing_without_approval(flags, cfg):
    nh = FakeNH()
    m = mirror(cfg, nh)
    m.on_entry(INTENT, "DEC-1")
    assert nh.sent == [] and m.position is None


def test_mirror_fill_stop_and_flat(flags, cfg):
    approve(cfg)
    nh = FakeNH()
    m = mirror(cfg, nh)
    assert m.preflight()["blocked_reason"] is None
    m.on_entry(INTENT, "DEC-1")
    assert nh.sent == [("MGCG27", "LONG", False)] and m.position["entry"] == 3600.0
    m.on_entry(INTENT, "DEC-2")
    assert len(nh.sent) == 1                                       # no averaging while a DEMO position is open
    m.on_quotes({"MGC": {"ok": True, "bid": 3595.9, "ask": 3596.1}})
    assert nh.sent[-1] == ("MGCG27", "SHORT", True) and m.position is None
    assert m.final_reconcile()["state"] == "FLAT"


def test_mirror_blocks_when_account_not_flat(flags, cfg):
    approve(cfg)
    nh = FakeNH(positions=[{"symbol": "MCLF27", "side": "LONG", "qty": 1}])
    m = mirror(cfg, nh)
    assert "ACCOUNT_NOT_FLAT" in m.preflight()["blocked_reason"]
    m.on_entry(INTENT, "DEC-1")
    assert nh.sent == []                                           # existing position never touched either


def test_mirror_unknown_order_never_resent(flags, cfg):
    approve(cfg)
    nh = FakeNH(send="UNKNOWN", fill=False)
    m = mirror(cfg, nh)
    m.on_entry(INTENT, "DEC-1")
    assert len(nh.sent) == 1 and "UNKNOWN" in m.blocked_reason
    m.on_entry(INTENT, "DEC-2")
    assert len(nh.sent) == 1


def test_account_lock_exclusive(tmp_path):
    from ai_futures_league.execution.nh_demo_engine import AccountLock
    a, b = AccountLock(tmp_path / "l.lock"), AccountLock(tmp_path / "l.lock")
    a.acquire()
    with pytest.raises(RuntimeError):
        b.acquire()
    a.release()
    b.acquire()
    b.release()


def test_mirror_adopts_own_position_after_restart(flags, cfg):
    approve(cfg)
    nh = FakeNH()
    m = mirror(cfg, nh)
    m.preflight()
    m.on_entry(INTENT, "DEC-1")
    assert m.position is not None
    # process restarts: NH still shows exactly our 1-lot position -> the new engine re-adopts it (stop/tp kept)
    nh2 = FakeNH(positions=[{"symbol": "MGCG27", "side": "LONG", "qty": 1}])
    nh2.hist = list(nh.hist)
    m2 = mirror(cfg, nh2)
    pf = m2.preflight()
    assert pf["blocked_reason"] is None and pf["adopted_own_position"]["stop"] == 3596.0
    assert m2.entries == 1
    m2.on_quotes({"MGC": {"ok": True, "bid": 3590.0, "ask": 3590.2}})
    assert nh2.sent[-1] == ("MGCG27", "SHORT", True) and m2.position is None
    # a foreign position (not in our ledger) is never adopted or touched
    nh3 = FakeNH(positions=[{"symbol": "MCLF27", "side": "SHORT", "qty": 1}])
    m3 = mirror(cfg, nh3)
    assert "ACCOUNT_NOT_FLAT" in m3.preflight()["blocked_reason"] and m3.position is None


def test_runner_resume_restores_virtual_state(tmp_path, cfg):
    from ai_futures_league.league.runner import GenerationRunner
    from ai_futures_league.llm.provider import CallGate, CostLedger, ScriptedProvider
    gate = CallGate(ScriptedProvider(lambda s, u, seed: "{}"), CostLedger(tmp_path / "l.jsonl"), cfg["budget"], "x")
    r1 = GenerationRunner(base=tmp_path, cfg=cfg, generation=4, day="2026-11-30", mode="LIVE", market=None, gate=gate)
    acct = r1.accounts["M-A"]
    acct.realized_gross_usd, acct.fees_usd, acct.entries_today, acct.trades_closed = 12.0, 6.0, 2, 1
    acct.cash_usd = 100006.0
    from ai_futures_league.league.accounts import Position
    acct.position = Position("MES", "MESZ26", "LONG", 1, 7000.0, "t", 6995.0, 7010.0, 2.0, "DEC-004-M-A-R2", "TRD-004-M-A-2")
    r1.books["M"].holders["MES"] = "M-A"
    r1.round_index = 3
    r1._state()
    r2 = GenerationRunner(base=tmp_path, cfg=cfg, generation=4, day="2026-11-30", mode="LIVE", market=None, gate=gate)
    done = r2._resume()
    a = r2.accounts["M-A"]
    assert done == 3 and a.cash_usd == 100006.0 and a.entries_today == 2 and a.position.trade_id == "TRD-004-M-A-2"
    assert r2.books["M"].holders == {"MES": "M-A"} and r2.accounts["N-A"].position is None
