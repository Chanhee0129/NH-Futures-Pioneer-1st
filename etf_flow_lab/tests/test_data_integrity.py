"""Data-integrity and look-ahead checks. Tests that need collected (git-ignored) data skip when it is absent."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from etf_flow_lab.data.collectors.managers import classify, futures_contract_from
from etf_flow_lab.quant.contracts import add_trading_days, is_trading_day
from etf_flow_lab.settings import ARTIFACTS

DATA = ARTIFACTS / "data"
need = pytest.mark.skipif(not (DATA / "exposure_panel.parquet").exists(), reason="collected data not present")


def test_contract_parsing_from_manager_formats():
    assert futures_contract_from("2026-12 삼성전자개별선물", "A116C0") == "A116C000"
    assert futures_contract_from("삼성전자선물2606", "KR4A11660003") == "A1166000"
    assert futures_contract_from("2026-06 SK하이닉스개별선물", "KR4A50660005") == "A5066000"
    assert futures_contract_from("삼성전자", "005930") is None
    assert classify("100%현금설정액", "CASH00000001") == "CASH_SETTLE"
    assert classify("RISE 삼성전자단일종목레버리지", "0192M0") == "ETF"


def test_calendar_holidays():
    assert not is_trading_day(date(2026, 11, 29))          # Sunday: no quotes is not evidence of untradability
    assert not is_trading_day(date(2026, 9, 24))
    assert add_trading_days(date(2026, 10, 2), 1) == date(2026, 10, 6)


@need
def test_exposure_signs_and_cu_values():
    e = pd.read_parquet(DATA / "exposure_panel.parquet")
    inv = e[e["leverage"] < 0]
    lev = e[e["leverage"] > 0]
    assert (inv["fe"] < 0).all() and (lev["fe"] > 0).all()
    assert (inv["stock_w"] == 0).all()
    assert e["cu_value"].dropna().gt(0).all()
    assert not e.duplicated(["etf_code", "pdf_date"]).any()


@need
def test_disclosure_available_only_from_publication_day():
    e = pd.read_parquet(DATA / "exposure_panel.parquet")
    pub = pd.to_datetime(e["pdf_date"])
    assert (e["available_at"] >= pub).all()           # never usable before its own date


@need
def test_basket_price_equals_previous_trading_day_nh_close():
    h = pd.read_parquet(DATA / "pdf_holdings.parquet")
    f = h[(h["etf_code"] == "0194M0") & (h["contract"] == "A116C000") & (h["pdf_date"] == "20261127")]
    px = float((f["value_krw"] / f["qty_per_cu"] / 10).iloc[0])
    nh = pd.read_parquet(DATA / "nh" / "daily" / "A116C000.parquet").set_index("date")["close"]
    assert px == pytest.approx(nh["20261126"])


@need
def test_h1_features_have_no_lookahead():
    f = pd.read_parquet(ARTIFACTS / "research" / "h1_features.parquet")
    # entry after the signal bar, exit before the closing auction, pressure normalised with past days only
    assert f["pressure_ratio"].iloc[:9].isna().all()
    m = pd.read_parquet(DATA / "nh" / "minute" / "005930_CONT.parquet")
    d = f[f["underlying"] == "005930"].iloc[20]
    g = m[m["date"] == d["date"]].set_index("hhmm")
    assert d["entry"] == g.loc["1501", "open"] and d["exit"] == g.loc["1533", "close"]
    in_auction = (m["hhmm"] > "1534") & (m["hhmm"] < "1545") & (m["date"] != "20261119")   # CSAT day shifted +1h
    assert not in_auction.any()                                                             # no fills in the auction


@need
def test_expiry_days_excluded_and_missing_not_zero():
    f = pd.read_parquet(ARTIFACTS / "research" / "h1_features.parquet")
    assert "20261112" not in set(f["date"]) and "20261113" not in set(f["date"])
    assert f["fwd"].notna().all()                        # days without bars are dropped, never filled with 0
    t = pd.read_csv(ARTIFACTS / "research" / "h1_trades.csv")
    assert t["gross"].notna().all() and (t["gross"] % 10 == 0).all()   # integer contracts x multiplier 10


@need
def test_r0_uses_post_close_returns_only_as_explanatory():
    p = pd.read_parquet(ARTIFACTS / "research" / "r0_panel.parquet")
    assert np.isfinite(p["r_post"]).all()
    assert set(p["etf_code"]) == {"0193K0", "0193L0"}
