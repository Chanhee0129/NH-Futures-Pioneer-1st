from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.models import Instrument, EngineConfig
from opportunity.synthetic import demo_config, demo_snapshots
from opportunity.engine import OpportunityEngine


class FeeRateTests(unittest.TestCase):
    def test_percentage_fee_scales_with_notional_and_price(self):
        stock = Instrument('A116B000', '삼성전자', multiplier=10, fee_rate=0.000085)
        index = Instrument('A056B000', '미니코스피200', multiplier=50000, fee_rate=0.0000145)
        self.assertAlmostEqual(stock.fee_at(190000), 161.5)
        self.assertAlmostEqual(index.fee_at(790), 572.75)
        self.assertAlmostEqual(stock.fee_at(200000), 170.0)

    def test_fixed_fees_remain_supported_and_ambiguous_rates_fail(self):
        stock = Instrument('A', '가상', multiplier=10, fee_per_contract=100)
        self.assertEqual(stock.fee_at(190000), 100)
        for rate in (-1, float('nan'), float('inf'), True, 1):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                replace(stock, fee_per_contract=None, fee_rate=rate)
        with self.assertRaises(ValueError):
            replace(stock, fee_rate=0.000085)

    def test_rate_configuration_roundtrip_and_candidate_costs(self):
        cfg = demo_config()
        cfg = replace(cfg, naver=replace(cfg.naver, fee_per_contract=None, fee_rate=0.000085),
                      index=replace(cfg.index, fee_per_contract=None, fee_rate=0.0000145))
        self.assertEqual(cfg, EngineConfig.from_dict(cfg.to_dict()))
        engine = OpportunityEngine(cfg)
        seen = []
        for snapshot in demo_snapshots():
            result = engine.update(snapshot)
            if result['status'] == 'candidate':
                c = result['candidate']
                expected = 2 * sum(leg['quantity'] * instrument.fee_at(quote.ask)
                                   for leg, instrument, quote in zip(c['legs'], (cfg.stock, cfg.index),
                                                                    (snapshot.stock, snapshot.index)))
                self.assertAlmostEqual(c['trade_estimate']['cost_components']['fees'], expected)
                self.assertTrue(c['trade_estimate']['fees_estimated'])
                seen.append(c)
        self.assertTrue(seen)

    def test_unknown_fee_is_not_assumed_zero(self):
        self.assertIsNone(Instrument('A', '가상', multiplier=10).fee_at(100))
        self.assertIsNone(Instrument('A', '가상', fee_rate=0.001).fee_at(100))


if __name__ == '__main__':
    unittest.main()
