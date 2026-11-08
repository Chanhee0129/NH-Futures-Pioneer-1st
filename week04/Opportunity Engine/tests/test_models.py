import math
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.models import EngineConfig, PairSnapshot, parse_time
from tests.helpers import config, snapshot


class InputContractTests(unittest.TestCase):
    def test_snapshot_roundtrip_keeps_timezone_provenance_and_missing_quotes(self):
        original = snapshot(0, 1000.0, 100.0)
        no_book = replace(original.naver, bid=None, ask=None, bid_qty=None, ask_qty=None, quote_time=None)
        original = replace(original, naver=no_book)
        restored = PairSnapshot.from_dict(original.to_dict())
        self.assertEqual(restored, original)
        self.assertEqual(restored.data_kind, "synthetic")
        self.assertIsNone(restored.naver.bid)

    def test_unknown_fields_do_not_silently_change_configuration(self):
        value = config().to_dict()
        value["entry_threshold"] = 0
        with self.assertRaises(ValueError):
            EngineConfig.from_dict(value)

    def test_timezone_is_required_for_replay_and_llm_expiry(self):
        with self.assertRaises(ValueError):
            parse_time(datetime(2026, 11, 9, 9, 0))

    def test_nan_infinity_boolean_and_negative_prices_are_rejected(self):
        row = snapshot(0, 1000.0, 100.0)
        for invalid in (math.nan, math.inf, True, -1, 0):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                replace(row.naver, close=invalid)

    def test_unknown_contract_metadata_can_be_represented_without_fake_defaults(self):
        cfg = config()
        unknown = replace(cfg.naver, multiplier=None, tick_size=None, fee_per_contract=None)
        restored = EngineConfig.from_dict(replace(cfg, naver=unknown).to_dict())
        self.assertIsNone(restored.naver.multiplier)
        self.assertIsNone(restored.naver.tick_size)
        self.assertIsNone(restored.naver.fee_per_contract)

    def test_inconsistent_entry_exit_stops_and_session_times_are_rejected(self):
        for changes in ({"stop_z": 1.5}, {"exit_z": 2.5}, {"entry_cutoff": "15:40"}, {"beta_window": 2}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                config(**changes)

    def test_expiry_is_canonicalized_for_safe_session_comparison(self):
        instrument = replace(config().naver, contract_month="2026-11", expiry_date="20261109")
        self.assertEqual(instrument.expiry_date, "2026-11-09")


if __name__ == "__main__":
    unittest.main()
