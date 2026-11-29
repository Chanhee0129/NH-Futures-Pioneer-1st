from datetime import datetime

import pytest

from ai_futures_league.league.accounts import Position, VirtualAccount
from ai_futures_league.league.decision import DecisionFormatError, day_loss_limit, no_trade, parse, validate
from ai_futures_league.settings import KST

from .conftest import make_snapshot


# ------------------------------------------------------------------ finance
def test_contract_specs_match_cme(specs):
    expect = {"MGC": (0.1, 1.0, 10), "MCL": (0.01, 1.0, 100), "MES": (0.25, 1.25, 5), "MNQ": (0.25, 0.5, 2),
              "MYM": (1.0, 0.5, 0.5), "M2K": (0.1, 0.5, 5)}
    for root, (tick, tv, mult) in expect.items():
        s = specs[root]
        assert (s.tick_size, s.tick_value, s.multiplier) == (tick, tv, mult)
        assert abs(s.tick_size * s.multiplier - s.tick_value) < 1e-12


def test_long_short_pnl(specs):
    mgc = specs["MGC"]
    assert mgc.pnl("LONG", 3600.0, 3601.0) == 10.0
    assert mgc.pnl("SHORT", 3600.0, 3601.0) == -10.0
    assert specs["MCL"].pnl("SHORT", 80.00, 79.90) == pytest.approx(10.0)
    assert specs["MES"].pnl("LONG", 7000.0, 7000.25) == pytest.approx(1.25)
    assert specs["MYM"].pnl("LONG", 50000, 49999) == pytest.approx(-0.5)


def test_account_fees_and_close(specs):
    a = VirtualAccount("M-A", 100000)
    a.open(Position("MGC", "MGCG27", "LONG", 1, 3600.0, "t", 3595.0, None, 2.0, "D", "T"))
    assert a.cash_usd == 99998.0 and a.entries_today == 1
    res = a.close(specs["MGC"], 3602.0, 2.0)
    assert res == {"gross_usd": 20.0, "fees_usd": 4.0, "net_usd": 16.0}
    assert a.realized_net_usd == 16.0 and a.equity() == 100016.0 and a.position is None


def test_no_averaging_and_integer_contracts(specs):
    a = VirtualAccount("M-A", 100000)
    a.open(Position("MGC", "MGCG27", "LONG", 1, 3600.0, "t", 3595.0, None, 2.0, "D", "T"))
    with pytest.raises(ValueError):
        a.open(Position("MGC", "MGCG27", "LONG", 1, 3600.0, "t", 3595.0, None, 2.0, "D", "T2"))
    b = VirtualAccount("M-B", 100000)
    with pytest.raises(ValueError):
        b.open(Position("MGC", "MGCG27", "LONG", 2, 3600.0, "t", 3595.0, None, 2.0, "D", "T"))


def test_daily_loss_limit_rule(cfg):
    assert day_loss_limit(cfg, 100000) == 100.0
    assert day_loss_limit(cfg, 10000) == 50.0          # 0.5% is smaller


# ------------------------------------------------------------------ parsing
def entry(**kw):
    d = no_trade("M-A", 1, "2026-11-25T15:00:00+09:00", "")
    d.update(action="LONG", product="MGC", contract="MGCG27", quantity=1, entry_type="MARKET", stop_loss=3596.0,
             take_profit=3610.0)
    d.update(kw)
    return d


def test_parse_valid_and_fenced():
    d = parse('```json\n{"action":"long","product":"mgc","quantity":1,"stop_loss":"3596","reason_summary":"x"}\n```')
    assert d["action"] == "LONG" and d["product"] == "MGC" and d["stop_loss"] == 3596.0 and d["evidence_ids"] == []


@pytest.mark.parametrize("bad", ['not json', '{"action":"BUY"}', '{"product":"MGC"}', '{"action":"LONG","quantity":1.5}', '[1,2]'])
def test_parse_rejects(bad):
    with pytest.raises(DecisionFormatError):
        parse(bad)


# ------------------------------------------------------------------ risk validation
def v(d, cfg, specs, snap=None, acct=None, now=None):
    return validate(d, account=acct or VirtualAccount("M-A", 100000), snapshot=snap or make_snapshot(), specs=specs,
                    cfg=cfg, now_kst=now or datetime(2026, 11, 25, 15, 0, tzinfo=KST), day_loss_limit=100)


def test_valid_entry(cfg, specs):
    ok, reasons, intent = v(entry(), cfg, specs)
    assert ok, reasons
    assert intent["side"] == "LONG" and intent["qty"] == 1 and intent["planned_max_loss_usd"] <= 50


def test_stop_required_and_risk_limit(cfg, specs):
    assert "STOP_LOSS_REQUIRED" in v(entry(stop_loss=None), cfg, specs)[1]
    ok, reasons, intent = v(entry(stop_loss=3590.0), cfg, specs)   # 100 ticks = 100 USD
    assert not ok and "TRADE_RISK_ABOVE_LIMIT" in reasons
    assert "STOP_WRONG_SIDE" in v(entry(stop_loss=3601.0), cfg, specs)[1]
    assert "STOP_TOO_CLOSE" in v(entry(stop_loss=3599.9), cfg, specs)[1]
    assert "TAKE_PROFIT_WRONG_SIDE" in v(entry(take_profit=3590.0), cfg, specs)[1]


@pytest.mark.parametrize("qty", [0, 2, 5])
def test_quantity_must_be_one(cfg, specs, qty):
    assert "QUANTITY_MUST_BE_1" in v(entry(quantity=qty), cfg, specs)[1]


def test_unknown_product_and_contract(cfg, specs):
    assert v(entry(product="ZZZ"), cfg, specs)[1] == ["UNKNOWN_PRODUCT"]
    assert "CONTRACT_NOT_TRADABLE" in v(entry(contract="MGCZ26"), cfg, specs)[1]   # expiring month rejected
    ok, _, intent = v(entry(product="MGCG27", contract=None), cfg, specs)          # contract code in product field
    assert ok and intent["product"] == "MGC"


def test_time_position_entries_loss_tradable(cfg, specs):
    late = datetime(2026, 11, 25, 17, 45, tzinfo=KST)
    assert "NO_NEW_ENTRY_WINDOW" in v(entry(), cfg, specs, now=late)[1]
    a = VirtualAccount("M-A", 100000)
    a.open(Position("MGC", "MGCG27", "LONG", 1, 3600.0, "t", 3595.0, None, 2.0, "D", "T"))
    assert "POSITION_ALREADY_OPEN" in v(entry(), cfg, specs, acct=a)[1]
    b = VirtualAccount("M-B", 100000)
    b.entries_today = 2
    assert "MAX_ENTRIES_REACHED" in v(entry(), cfg, specs, acct=b)[1]
    c = VirtualAccount("M-C", 100000)
    c.realized_gross_usd, c.fees_usd = -96.0, 4.0
    assert "DAILY_LOSS_LIMIT_REACHED" in v(entry(), cfg, specs, acct=c)[1]
    assert any(r.startswith("NOT_TRADABLE") for r in v(entry(), cfg, specs, snap=make_snapshot(tradable=False))[1])


def test_live_spread_counts_in_risk(cfg, specs):
    snap = make_snapshot(mode="LIVE", spread=3)
    ok, reasons, intent = v(entry(stop_loss=3596.0), cfg, specs, snap=snap)
    assert intent["reference_price"] == pytest.approx(3600.2)   # ask
    assert intent["planned_max_loss_usd"] > 40


def test_close_hold_notrade(cfg, specs):
    a = VirtualAccount("M-A", 100000)
    assert v(entry(action="CLOSE"), cfg, specs, acct=a)[1] == ["NO_POSITION_TO_CLOSE"]
    a.open(Position("MGC", "MGCG27", "LONG", 1, 3600.0, "t", 3595.0, None, 2.0, "D", "T"))
    ok, _, intent = v(entry(action="CLOSE", product=None), cfg, specs, acct=a)
    assert ok and intent["side"] == "LONG"
    ok, _, intent = v(entry(action="NO_TRADE"), cfg, specs, acct=a)
    assert ok and intent["action"] == "HOLD"                 # existing position kept under its stop


def test_marketable_limit_converted(cfg, specs):
    ok, reasons, intent = v(entry(entry_type="LIMIT", entry_price=3601.0), cfg, specs)
    assert ok and intent["entry_type"] == "MARKET"
    ok, reasons, intent = v(entry(entry_type="LIMIT", entry_price=3599.0, stop_loss=3596.0), cfg, specs)
    assert ok and intent["entry_type"] == "LIMIT" and intent["limit_price"] == 3599.0
    assert "LIMIT_PRICE_TOO_FAR" in v(entry(entry_type="LIMIT", entry_price=3400.0, stop_loss=3396.0), cfg, specs)[1]
