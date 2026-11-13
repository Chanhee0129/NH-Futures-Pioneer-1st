from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.statistics import beta_fit, describe, spread_value
from opportunity.sizing import choose_quantities
from tests.helpers import config, snapshot


class EstimationTests(unittest.TestCase):
    def test_regression_recovers_beta_and_intercept_from_paired_returns(self):
        stock, index = 1000.0, 100.0
        rows = [snapshot(0, stock, index)]
        returns = [0.001, -0.002, 0.003, -0.001, 0.002, -0.003] * 4
        for minute, value in enumerate(returns, 1):
            index *= 1 + value
            stock *= 1 + 0.0001 + 1.2 * value
            rows.append(snapshot(minute, stock, index))
        fit = beta_fit(rows, 20, 60)
        self.assertTrue(fit["ready"])
        self.assertAlmostEqual(fit["beta"], 1.2, places=10)
        self.assertAlmostEqual(fit["intercept"], 0.0001, places=10)
        self.assertAlmostEqual(fit["r_squared"], 1.0, places=10)

    def test_zero_variance_and_missing_intervals_do_not_supply_a_fake_beta(self):
        rows = [snapshot(i, 1000, 100) for i in range(21)]
        fit = beta_fit(rows, 20, 60)
        self.assertFalse(fit["ready"])
        self.assertEqual(fit["reason"], "zero_return_variance")
        missing = beta_fit(rows[:10] + rows[11:], 20, 60)
        self.assertFalse(missing["ready"])
        self.assertEqual(missing["samples"], 18)
        overnight = [rows[0], replace(rows[1],
                     naver=replace(rows[1].naver, bar_end=rows[1].naver.bar_end + timedelta(days=1)),
                     index=replace(rows[1].index, bar_end=rows[1].index.bar_end + timedelta(days=1)))]
        self.assertEqual(beta_fit(overnight, 3, 60)["samples"], 0)

    def test_spread_units_and_sample_standard_deviation(self):
        self.assertAlmostEqual(spread_value(102, 101, 1.2, 100, 100), 0.008)
        mu, sigma = describe([0.002, 0.005, 0.008])
        self.assertAlmostEqual(mu, 0.005)
        self.assertAlmostEqual(sigma, 0.003)


class SizingTests(unittest.TestCase):
    def test_one_mini_contract_anchor_stays_within_combined_notional_budget(self):
        base = config()
        cfg = replace(base, max_hedge_error=0.05, max_gross_notional=100_000_000,
                      naver=replace(base.stock, multiplier=10, max_contracts=30),
                      index=replace(base.index, multiplier=50_000, max_contracts=1))
        size = choose_quantities(cfg, 1.17, 190_000, 780, 190_000, 780)
        self.assertTrue(size['ready'])
        self.assertEqual((size['naver_quantity'], size['index_quantity']), (17, 1))
        self.assertEqual(size['gross_notional'], 71_300_000)
        self.assertLessEqual(size['hedge_error'], cfg.max_hedge_error)
        # 1억원 미만이라는 이유로 헤지 허용오차 밖의 수량을 대신 택하지 않는다.
        blocked = choose_quantities(replace(cfg, max_gross_notional=71_299_999),
                                    1.17, 190_000, 780, 190_000, 780)
        self.assertFalse(blocked['ready'])

    def test_one_contract_anchor_never_scales_up_to_find_a_feasible_hedge(self):
        base = config()
        cfg = replace(base, max_hedge_error=0.05,
                      naver=replace(base.stock, multiplier=1, max_contracts=30),
                      index=replace(base.index, multiplier=1, max_contracts=1))
        self.assertFalse(choose_quantities(cfg, 2.0, 100, 100, 100, 100)['ready'])
        # 비교 조건에서는 지수 2계약을 쓰면 가능하지만 고정 1계약 조건은 우회하지 않는다.
        flexible = replace(cfg, index=replace(cfg.index, max_contracts=2))
        self.assertEqual(choose_quantities(flexible, 2.0, 100, 100, 100, 100)['index_quantity'], 2)

    def test_feasible_hedge_at_quantity_limit_is_not_lost_by_nearest_rounding(self):
        base = config()
        cfg = replace(base, max_hedge_error=0.05,
                      naver=replace(base.naver, multiplier=1, max_contracts=1),
                      index=replace(base.index, multiplier=1, max_contracts=30))
        size = choose_quantities(cfg, 1.0, 31.0, 1.0, 31.0, 1.0)
        self.assertTrue(size["ready"])
        self.assertEqual((size["naver_quantity"], size["index_quantity"]), (1, 30))
        self.assertLessEqual(size["hedge_error"], 0.05)

    def test_integer_hedge_is_not_one_to_one_and_has_consistent_cash_spread(self):
        cfg = config(max_hedge_error=0.001)
        size = choose_quantities(cfg, 1.2, 1000, 100, 1000, 100)
        self.assertTrue(size["ready"])
        self.assertEqual((size["naver_quantity"], size["index_quantity"]), (5, 6))
        self.assertLessEqual(size["hedge_error"], cfg.max_hedge_error)
        weight = size["naver_quantity"] * cfg.naver.multiplier * 1000
        a0, b0, a1, b1 = 1000, 100, 1010, 102
        spread_change = spread_value(a1, b1, size["effective_beta"], 1000, 100)
        cash_pnl = 5 * cfg.naver.multiplier * (a1 - a0) - 6 * cfg.index.multiplier * (b1 - b0)
        self.assertAlmostEqual(weight * spread_change, cash_pnl, places=8)

    def test_unknown_metadata_or_infeasible_budget_prevents_sizing(self):
        cfg = config()
        for field in ("multiplier", "tick_size", "fee_per_contract"):
            with self.subTest(field=field):
                unknown = replace(cfg, naver=replace(cfg.naver, **{field: None}))
                self.assertEqual(choose_quantities(unknown, 1.2, 1000, 100, 1000, 100)["reason"],
                                 "unverified_instrument_metadata")
        too_small = config(max_gross_notional=100)
        self.assertEqual(choose_quantities(too_small, 1.2, 1000, 100, 1000, 100)["reason"],
                         "no_feasible_integer_hedge")


if __name__ == "__main__":
    unittest.main()
