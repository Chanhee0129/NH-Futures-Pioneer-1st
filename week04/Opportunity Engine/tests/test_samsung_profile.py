"""삼성전자 전환의 종목 식별·일봉 보정·장중 기준·호가 경계를 검증한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.calibration import build_daily_calibration
from opportunity.engine import OpportunityEngine
from opportunity.models import EngineConfig, PairSnapshot
from opportunity.profiles import prepare_stock_config, public_config
from opportunity.sizing import choose_quantities
from opportunity.statistics import describe, spread_value
from tests.helpers import config, history, shock, snapshot, START
from tests.test_calibration import fixture, NOW


def samsung_report():
    cfg, report = fixture()
    old_stock, old_index = cfg.stock.symbol, cfg.index.symbol
    base = replace(cfg,
                   naver=replace(cfg.stock, symbol="A566B000", name="이전 NAVER 선물", fee_per_contract=99),
                   index=replace(cfg.index, symbol="A056B000", multiplier=50000,
                                 tick_size=0.02, fee_per_contract=None))
    report["stocks"][0].update(symbol="A116B000", name="삼성전자", master_multiplier=10.0)
    report["index"].update(symbol="A056B000", multiplier=50000)
    report["analysis"]["index_symbol"] = "A056B000"
    for row in report["analysis"]["common_daily_returns"]:
        row["returns"] = {"A116B000": row["returns"][old_stock],
                          "A056B000": row["returns"][old_index]}
    report["quotes"] = {
        "A116B000": {**report["stocks"][0], "status": "available", "identity_verified": True,
                     "multiplier": 10.0, "last_price": 192700},
        "A056B000": {**report["index"], "status": "available", "identity_verified": True,
                     "last_price": 793.2},
    }
    return base, report


def daily_config(*, baseline=60):
    cfg, report = fixture()
    created = START.replace(hour=9, minute=0)
    report["as_of"] = (created - timedelta(minutes=2)).isoformat()
    report["completed_at"] = (created - timedelta(minutes=1)).isoformat()
    cfg = replace(cfg, baseline_window=baseline, beta_window=120,
                  naver=replace(cfg.stock, name="삼성전자 주식선물", underlying_name="삼성전자"))
    return replace(cfg, beta_calibration=build_daily_calibration(report, cfg, created)), created


def selected_row(row, cfg):
    return replace(row, naver=replace(row.stock, symbol=cfg.stock.symbol),
                   index=replace(row.index, symbol=cfg.index.symbol))


class SamsungProfileTests(unittest.TestCase):
    def test_new_stock_config_and_legacy_naver_config_roundtrip(self):
        cfg = config()
        public = public_config(cfg)
        self.assertIn("stock", public)
        self.assertNotIn("naver", public)
        self.assertEqual(EngineConfig.from_dict(public), cfg)
        self.assertEqual(EngineConfig.from_dict(cfg.to_dict()), cfg)
        self.assertIs(cfg.stock, cfg.naver)
        row = snapshot(0, 1000, 100)
        data = row.to_dict()
        data["stock"] = data.pop("naver")
        self.assertEqual(PairSnapshot.from_dict(data), row)
        self.assertIs(row.stock, row.naver)

    def test_duplicate_stock_and_naver_are_rejected_even_if_equal(self):
        for loader, data in ((EngineConfig.from_dict, config().to_dict()),
                             (PairSnapshot.from_dict, snapshot(0, 1000, 100).to_dict())):
            data["stock"] = deepcopy(data["naver"])
            with self.subTest(loader=loader), self.assertRaises(ValueError):
                loader(data)

    def test_profile_uses_confirmed_samsung_contract_and_does_not_invent_fees(self):
        base, report = samsung_report()
        selected = prepare_stock_config(base, report, "samsung", NOW)
        self.assertEqual(selected.stock.symbol, "A116B000")
        self.assertEqual(selected.stock.underlying_name, "삼성전자")
        self.assertEqual(selected.index.symbol, "A056B000")
        self.assertEqual(selected.stock.multiplier, 10)
        self.assertEqual(selected.stock.tick_rule, "krx_stock_futures")
        self.assertEqual(selected.stock.tick_size, 100)
        self.assertIsNone(selected.stock.fee_per_contract)
        self.assertIsNone(selected.index.fee_per_contract)
        self.assertEqual(base.stock.fee_per_contract, 99)
        self.assertEqual(base.stock.symbol, "A566B000")
        self.assertEqual(selected.beta_calibration["window"], 20)
        self.assertEqual(choose_quantities(selected, 1.2, 192700, 793.2, 192700, 793.2)["reason"],
                         "unverified_instrument_metadata")

    def test_profile_rejects_unverified_or_conflicting_identity(self):
        base, report = samsung_report()
        for change in ("identity", "expiry", "multiplier", "duplicate"):
            bad = deepcopy(report)
            if change == "identity":
                bad["quotes"]["A116B000"]["identity_verified"] = False
            elif change == "expiry":
                bad["quotes"]["A116B000"]["expiry_date"] = "2026-12-10"
            elif change == "multiplier":
                bad["quotes"]["A116B000"]["multiplier"] = 100
            else:
                bad["stocks"].append(deepcopy(bad["stocks"][0]))
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare_stock_config(base, bad, "samsung", NOW)

    def test_explicit_fees_are_preserved_separately_for_both_legs(self):
        base, report = samsung_report()
        selected = prepare_stock_config(base, report, "samsung", NOW, stock_fee=15, index_fee=30)
        self.assertEqual(selected.stock.fee_per_contract, 15)
        self.assertEqual(selected.index.fee_per_contract, 30)

    def test_daily_twenty_return_beta_works_with_sixty_minute_baseline(self):
        cfg, _ = daily_config()
        engine = OpportunityEngine(cfg)
        rows = [selected_row(row, cfg) for row in history(60, beta=0.35)]
        outputs = [engine.update(row) for row in rows]
        self.assertTrue(all(result["reason"] == "insufficient_baseline_samples" for result in outputs))
        self.assertIsNone(engine.model)
        row = selected_row(shock(rows), cfg)
        result = engine.update(row)
        self.assertAlmostEqual(engine.model["beta"], 1.2)
        self.assertEqual(engine.model["samples"], 20)
        self.assertEqual(engine.model["beta_source"], "daily_returns")
        self.assertEqual(engine.model["return_frequency"], "daily")
        self.assertEqual(result["metrics"]["baseline"]["samples"], 60)
        self.assertEqual(result["metrics"]["baseline"]["last_bar_end"], rows[-1].stock.bar_end.isoformat())
        self.assertLess(rows[-1].stock.bar_end, row.stock.bar_end)
        expected = [spread_value(value.stock.close, value.index.close, 1.2,
                                 rows[0].stock.close, rows[0].index.close) for value in rows]
        mu, sigma = describe(expected)
        self.assertAlmostEqual(result["metrics"]["baseline"]["mean"], mu)
        self.assertAlmostEqual(result["metrics"]["baseline"]["std"], sigma)

    def test_next_session_rejects_previous_daily_calibration(self):
        cfg, _ = daily_config()
        engine = OpportunityEngine(cfg)
        first = selected_row(snapshot(0, 1000, 100), cfg)
        engine.update(first)
        later = replace(first, observed_at=first.observed_at + timedelta(days=1),
                        naver=replace(first.stock, bar_end=first.stock.bar_end + timedelta(days=1),
                                      quote_time=first.stock.quote_time + timedelta(days=1)),
                        index=replace(first.index, bar_end=first.index.bar_end + timedelta(days=1),
                                      quote_time=first.index.quote_time + timedelta(days=1)))
        result = engine.update(later)
        self.assertEqual(result["reason"], "invalid_daily_calibration")
        self.assertIsNone(engine.model)
        self.assertIsNone(engine.pending_candidate)

    def test_samsung_tick_boundary_accepts_valid_quotes_and_rejects_200100(self):
        base, report = samsung_report()
        cfg = prepare_stock_config(base, report, "samsung", NOW)
        engine = OpportunityEngine(cfg)
        self.assertEqual(cfg.stock.tick_at(199900), 100)
        self.assertEqual(cfg.stock.tick_at(200000), 500)
        row = selected_row(snapshot(0, 200000, 793.2), cfg)
        row = replace(row, naver=replace(row.stock, bid=199900, ask=200000),
                      index=replace(row.index, bid=793.18, ask=793.2))
        self.assertIsNone(engine._quote_problem(row, row.observed_at))
        above = replace(row, naver=replace(row.stock, bid=200000, ask=200500))
        self.assertIsNone(engine._quote_problem(above, above.observed_at))
        bad = replace(row, naver=replace(row.stock, bid=200000, ask=200100))
        self.assertEqual(engine._quote_problem(bad, bad.observed_at), "invalid_tick_price")

    def test_candidate_tells_llm_actual_company_despite_legacy_field_name(self):
        cfg, _ = daily_config(baseline=20)
        engine = OpportunityEngine(cfg)
        rows = [selected_row(row, cfg) for row in history(35)]
        for row in rows:
            engine.update(row)
        result = engine.update(selected_row(shock(rows), cfg))
        self.assertEqual(result["status"], "candidate", result)
        candidate = result["candidate"]
        self.assertEqual(candidate["pair_context"]["stock_name"], "삼성전자")
        self.assertEqual(candidate["pair_context"]["stock_symbol"], cfg.stock.symbol)
        self.assertTrue(candidate["pair_context"]["legacy_field_is_not_company_identity"])
        self.assertEqual(candidate["legs"][0]["symbol"], cfg.stock.symbol)
        self.assertEqual(candidate["model"]["beta_source"], "daily_returns")
        self.assertEqual(candidate["execution_mode"], "none")


if __name__ == "__main__":
    unittest.main()
