"""Offline unit tests (no NH or LLM calls)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.backtest import dsr, engine
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.risk import limits

UTC = timezone.utc


def synth_frame(code="AAA", n=3000, seed=0, start="2026-09-01 00:00", sym=None, drift=0.0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=n, freq="5min", tz="UTC")
    r = rng.normal(drift, 0.001, n)
    close = 100 * np.exp(np.cumsum(r))
    open_ = np.r_[close[0], close[:-1]]
    f = pd.DataFrame({"start_utc": idx, "open": open_, "high": np.maximum(open_, close) * 1.0005,
                      "low": np.minimum(open_, close) * 0.9995, "close": close, "volume": 100.0,
                      "symbol": sym or code + "Z26", "roll": False})
    f["adj_close"] = f["close"]
    f["ret"] = np.log(f["close"] / f["close"].shift())
    return f


# ----------------------------------------------------------------------------------------------- DSL
@pytest.mark.parametrize("expr", [
    "__import__('os')", "open('x')", "px('AAA').values", "lag(px('AAA'), -1)", "lag(px('AAA'), 0)",
    "px('AAA') ** 2", "[1,2]", "lambda x: x", "px(AAA)", "ts_mean(px('AAA'), n)", "eval('1')",
])
def test_dsl_rejects_unsafe_or_lookahead(expr):
    with pytest.raises(dsl.DSLError):
        dsl.parse(expr)


def test_dsl_accepts_and_evaluates():
    f = {"AAA": synth_frame("AAA"), "BBB": synth_frame("BBB", seed=1)}
    idx = pd.DatetimeIndex(f["AAA"]["start_utc"])
    ev = dsl.Evaluator(f, idx)
    p = dsl.parse('zscore(resid(log(px("AAA")), log(px("BBB")), 288), 48) + 0.5 * cumret("AAA", 3)')
    v = ev.eval(p)
    assert v.notna().sum() > 2000
    assert set(p.products) == {"AAA", "BBB"}


def test_dsl_prefix_invariance_no_lookahead():
    from futures_alpha_graph.validation.static import prefix_invariance
    f = {"AAA": synth_frame("AAA"), "BBB": synth_frame("BBB", seed=1)}
    idx = pd.DatetimeIndex(f["AAA"]["start_utc"])
    ev = dsl.Evaluator(f, idx)
    assert prefix_invariance(ev, dsl.parse('ts_corr(ret("AAA"), ret("BBB"), 100) * ewm(ret("AAA"), 12)'))


def test_duplicate_structure_detection():
    a = dsl.parse('cumret("AAA", 3) - ts_beta(ret("BBB"), ret("AAA"), 288) * cumret("BBB", 3)')
    b = dsl.parse('cumret("AAA", 6) - ts_beta(ret("BBB"), ret("AAA"), 100) * cumret("BBB", 6)')
    assert dsl.canonical(a) == dsl.canonical(b)
    assert dsl.max_common_subtree(a, b) >= 5


# ----------------------------------------------------------------------------------------------- backtest
def test_entry_fills_next_bar_open_not_signal_close():
    fr = synth_frame("AAA", n=600)
    idx = pd.DatetimeIndex(fr["start_utc"])
    sig = pd.Series(0.0, index=idx)
    sig.iloc[400] = 50.0   # a single large impulse
    leg = engine.Leg("AAA", 0.01, 1.0, fr)
    cfg = engine.Config(horizon=3, threshold=1.0, direction=1, window=("00:00", "23:59"), z_lookback=288)
    res = engine.run(sig, [leg], cfg, engine.Costs(0, 0, 0))
    t = res.trades.iloc[0]
    assert t["signal_time"] == idx[400]
    assert t["entry_time"] == idx[401]
    assert t["legs"][0]["entry"] == pytest.approx(fr["open"].iloc[401])
    assert t["legs"][0]["exit"] == pytest.approx(fr["open"].iloc[404])


def test_costs_and_multiplier():
    fr = synth_frame("AAA", n=600)
    idx = pd.DatetimeIndex(fr["start_utc"])
    sig = pd.Series(0.0, index=idx)
    sig.iloc[400] = 50.0
    leg = engine.Leg("AAA", 0.01, 1.0, fr)       # multiplier 100
    cfg = engine.Config(horizon=1, threshold=1.0, direction=1, window=("00:00", "23:59"))
    r0 = engine.run(sig, [leg], cfg, engine.Costs(0, 0, 0)).trades.iloc[0]
    r1 = engine.run(sig, [leg], cfg, engine.Costs(2.5, 0.5, 0.5)).trades.iloc[0]
    assert r0["gross"] == pytest.approx((fr["open"].iloc[402] - fr["open"].iloc[401]) * 100)
    assert r1["cost"] == pytest.approx(2 * (2.5 + 1.0 * 1.0))
    assert r1["net"] == pytest.approx(r1["gross"] - r1["cost"])


def test_no_trade_across_contract_roll():
    fr = synth_frame("AAA", n=600)
    fr.loc[402:, "symbol"] = "AAAH27"
    idx = pd.DatetimeIndex(fr["start_utc"])
    sig = pd.Series(0.0, index=idx)
    sig.iloc[400] = 50.0
    leg = engine.Leg("AAA", 0.01, 1.0, fr)
    cfg = engine.Config(horizon=3, threshold=1.0, direction=1, window=("00:00", "23:59"))
    assert engine.run(sig, [leg], cfg, engine.Costs()).trades.empty


def test_flat_by_window_end():
    fr = synth_frame("AAA", n=2000, start="2026-09-01 00:00")
    idx = pd.DatetimeIndex(fr["start_utc"])
    sig = pd.Series(np.random.default_rng(3).normal(0, 1, len(idx)), index=idx)
    leg = engine.Leg("AAA", 0.01, 1.0, fr)
    cfg = engine.Config(horizon=12, threshold=0.5, direction=1, window=("15:00", "18:00"))
    tr = engine.run(sig, [leg], cfg, engine.Costs()).trades
    assert not tr.empty
    kst_exit = pd.to_datetime(tr["exit_time"]).dt.tz_convert("Asia/Seoul")
    # exit bar starts before 18:00 KST (exit at its close at the latest)
    assert (kst_exit.dt.hour * 60 + kst_exit.dt.minute < 18 * 60).all()


def test_pair_quantities_integer_hedge():
    q = engine.pair_quantities(1.0, 100_000, 50_000, 5)
    assert q == (1, 2)
    assert engine.pair_quantities(1.0, 100_000, 1_000_000, 5) is None   # cannot hedge within 5 contracts


# ----------------------------------------------------------------------------------------------- DSR
def test_dsr_matches_paper_example():
    # Bailey & Lopez de Prado (2014) worked example: SR0 ~ 0.1132 for V[SR]=0.5/250 (annual 0.5), N=100
    assert dsr.expected_max_sr(0.5 / 250, 100) == pytest.approx(0.1132, abs=1e-3)


# ----------------------------------------------------------------------------------------------- roll rule
def test_roll_rule_hysteresis(tmp_path, monkeypatch):
    from futures_alpha_graph.data import panel
    a = synth_frame("XX", n=288 * 6, sym="XXZ26")
    b = synth_frame("XX", n=288 * 6, sym="XXH27", seed=4)
    a["business_date"] = a["start_utc"].dt.tz_convert("Asia/Seoul").dt.strftime("%Y%m%d")
    b["business_date"] = a["business_date"]
    b["volume"] = 1.0
    # one-day data gap in the front contract must NOT trigger a permanent roll
    day = a["business_date"].unique()[2]
    a = a[a["business_date"] != day]
    store = {"XXZ26": a, "XXH27": b}
    monkeypatch.setattr(panel, "product_symbols", lambda code: ["XXZ26", "XXH27"])
    monkeypatch.setattr(panel, "load_bars", lambda kind, s: store[s].copy())
    s = panel.continuous("XX")
    assert set(s["symbol"]) == {"XXZ26"} or (s["symbol"] == "XXZ26").mean() > 0.6


# ----------------------------------------------------------------------------------------------- risk / orders
def _risk_cfg():
    return limits.RiskConfig(allowed_symbols={"MGCG27"})


def test_pre_trade_blocks():
    now = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)      # 16:00 KST
    st = limits.RiskState()
    ok, _ = limits.pre_trade(_risk_cfg(), st, now=now, signal_id="s1", symbols=["MGCG27"], quantities=[1],
                             quote_ages_s=[1.0], bar_delay_s=10, is_entry=True)
    assert ok
    st.sent_signal_ids.add("s1")
    assert not limits.pre_trade(_risk_cfg(), st, now=now, signal_id="s1", symbols=["MGCG27"], quantities=[1],
                                quote_ages_s=[1.0], bar_delay_s=10, is_entry=True)[0]
    assert not limits.pre_trade(_risk_cfg(), limits.RiskState(), now=now, signal_id="s2", symbols=["CLF27"],
                                quantities=[1], quote_ages_s=[1.0], bar_delay_s=10, is_entry=True)[0]
    assert not limits.pre_trade(_risk_cfg(), limits.RiskState(), now=now, signal_id="s3", symbols=["MGCG27"],
                                quantities=[1], quote_ages_s=[1.0], bar_delay_s=500, is_entry=True)[0]
    late = datetime(2026, 12, 1, 8, 50, tzinfo=UTC)      # 17:50 KST, after no-new-entry cutoff
    assert not limits.pre_trade(_risk_cfg(), limits.RiskState(), now=late, signal_id="s4", symbols=["MGCG27"],
                                quantities=[1], quote_ages_s=[1.0], bar_delay_s=10, is_entry=True)[0]
    st2 = limits.RiskState(realised_pnl_today=-1000)
    assert not limits.pre_trade(_risk_cfg(), st2, now=now, signal_id="s5", symbols=["MGCG27"], quantities=[1],
                                quote_ages_s=[1.0], bar_delay_s=10, is_entry=True)[0]


class FakeReader:
    _token = "t"

    def __init__(self):
        self.posts = []

    def _post(self, path, body, form=False):
        self.posts.append((path, body))
        return 200, {"ord_no": "0000123"}

    @staticmethod
    def _codes(d):
        return [str(d.get(k) or "") for k in ("errorCode", "msg_cd", "err_cd")]

    @staticmethod
    def _ok_code(c):
        return c in ("", "EGW002") or (c.isdecimal() and int(c) == 0)


def test_gateway_closed_by_default(monkeypatch):
    from futures_alpha_graph.trading.gateway import DemoGateway, OrderBlocked
    r = FakeReader()
    g = DemoGateway(enable_orders=False, reader=r)
    with pytest.raises(OrderBlocked):
        g.market_order("MGCG27", "BUY", 1, signal_id="x")
    monkeypatch.delenv("FAG_ENABLE_DEMO_ORDERS", raising=False)
    g2 = DemoGateway(enable_orders=True, approval={"valid": True, "symbols": ["MGCG27"], "max_contracts_per_leg": 1},
                     reader=r)
    with pytest.raises(OrderBlocked):          # env switch missing
        g2.market_order("MGCG27", "BUY", 1, signal_id="x")
    assert r.posts == []


def test_gateway_all_gates_open_uses_fake_reader_only(monkeypatch):
    from futures_alpha_graph.trading.gateway import DemoGateway, OrderBlocked
    monkeypatch.setenv("FAG_ENABLE_DEMO_ORDERS", "1")
    monkeypatch.setattr("futures_alpha_graph.trading.gateway.kill_switch_on", lambda: False)
    r = FakeReader()
    g = DemoGateway(enable_orders=True, approval={"valid": True, "symbols": ["MGCG27"], "max_contracts_per_leg": 1},
                    reader=r)
    with pytest.raises(OrderBlocked):
        g.market_order("MGCG27", "BUY", 2, signal_id="x")       # above approved size
    with pytest.raises(OrderBlocked):
        g.market_order("CLF27", "BUY", 1, signal_id="x")        # not approved symbol
    rec = g.market_order("MGCG27", "BUY", 1, signal_id="x")
    assert rec["outcome"] == "ACK" and rec["order_id"] == "123"
    assert len(r.posts) == 1 and r.posts[0][0] == "/trade/v1/overseas/order"


def test_readonly_client_refuses_order_endpoint(tmp_path, monkeypatch):
    from futures_alpha_graph.connectors import nh_readonly
    env = tmp_path / "demo.env"
    env.write_text("NH_ENV=DEMO\nNH_DEMO_OVERSEAS_APP_KEY=k\nNH_DEMO_OVERSEAS_APP_SECRET=s\n")
    monkeypatch.setenv("FAG_NH_OVERSEAS_ENV", str(env))
    monkeypatch.setattr(nh_readonly, "credential_file", lambda name: env)
    c = nh_readonly.NHReadOnly("overseas")
    for api in ("order", "open-interest"):
        with pytest.raises(nh_readonly.NHError):
            c.call(api, {})


def test_readonly_client_rejects_real_env(tmp_path, monkeypatch):
    from futures_alpha_graph.connectors import nh_readonly
    from futures_alpha_graph.settings import ConfigError
    env = tmp_path / "real.env"
    env.write_text("NH_ENV=REAL\nNH_DEMO_OVERSEAS_APP_KEY=k\nNH_DEMO_OVERSEAS_APP_SECRET=s\n")
    monkeypatch.setattr(nh_readonly, "credential_file", lambda name: env)
    with pytest.raises(ConfigError):
        nh_readonly.NHReadOnly("overseas")


def test_approval_requires_matching_hash(tmp_path, monkeypatch):
    from futures_alpha_graph.trading import approval
    strategies = [{"strategy_id": "STR-X", "spec_sha256": "abc", "state": "OOS_PASSED"}]
    art = tmp_path / "artifacts"
    (art / "backtest").mkdir(parents=True)
    (art / "backtest" / "strategies.json").write_text(json.dumps(strategies))
    appr = tmp_path / "demo_approval.json"
    monkeypatch.setattr(approval, "ARTIFACTS", art)
    monkeypatch.setattr(approval, "APPROVAL_FILE", appr)
    now = datetime(2026, 12, 1, 16, 0, tzinfo=timezone(timedelta(hours=9)))
    assert not approval.load(now)["valid"]
    base = {"strategy_id": "STR-X", "approved_by": "op", "approved_at": "2026-12-01T15:00:00+09:00",
            "expires_at": "2026-12-01T18:30:00+09:00", "symbols": ["MGCG27"]}
    appr.write_text(json.dumps({**base, "spec_sha256": "zzz"}))
    assert not approval.load(now)["valid"]
    appr.write_text(json.dumps({**base, "spec_sha256": "abc"}))
    assert approval.load(now)["valid"]
    strategies[0]["state"] = "OOS_REJECTED"
    (art / "backtest" / "strategies.json").write_text(json.dumps(strategies))
    assert not approval.load(now)["valid"]


def test_llm_prompt_guard():
    from futures_alpha_graph.research.llm import LLMError, assert_no_data
    with pytest.raises(LLMError):
        assert_no_data("factor F01 had net_pnl 1200 in the holdout")
    assert_no_data("Products: MGC gold, SI silver. Schema: open, high, low, close.")
