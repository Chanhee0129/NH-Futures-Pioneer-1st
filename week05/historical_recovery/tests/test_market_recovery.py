"""Safety/coverage invariants on actual recovered artifacts; no generated market data."""
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import unittest

from week05.historical_recovery.recover_market_data import candidate, stamp, digest
from week05.models import Bar

ROOT = Path(__file__).resolve().parents[1]


def read_csv(name):
    with (ROOT / name).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


class MarketArtifactAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = read_csv('events_48.csv')
        cls.coverage = read_csv('market_data_coverage.csv')
        cls.mapping = read_csv('futures_contract_map.csv')

    def test_frozen_event_set_not_expanded_by_free_sample(self):
        ids = {e['event_id'] for e in self.events}
        self.assertEqual(len(ids), 48)
        self.assertEqual({r['event_id'] for r in self.coverage}, ids)
        self.assertEqual(len({(r['event_id'], r['product']) for r in self.coverage}), 96)

    def test_missing_minutes_never_become_zero_volume_bars(self):
        gaps = json.loads((ROOT / 'market_gap_audit.json').read_text(encoding='utf-8'))
        indexes = {(r['event_id'], r['product']): r for r in gaps}
        for r in self.coverage:
            n = int(r['bars_available'])
            missing = indexes[(r['event_id'], r['product'])]['missing_minutes_utc']
            self.assertEqual(n + len(missing), 90)
            self.assertEqual(r['full_90min'] == 'True', n == 90)
            self.assertIn('UNKNOWN_NO_TRADE_VS_FEED_LOSS', indexes[(r['event_id'], r['product'])]['classification'])
            self.assertLessEqual(int(r['zero_volume_bars']), n)

    def test_quarterly_rule_is_not_all_z26(self):
        self.assertEqual(candidate('6B', date(2024, 11, 20))[0], '6BZ24')
        self.assertEqual(candidate('M6B', date(2024, 12, 18))[0], 'M6BH25')
        self.assertEqual(candidate('6B', date(2026, 6, 17))[0], '6BU26')
        self.assertEqual(candidate('6B', date(2026, 9, 16))[0], '6BZ26')
        self.assertGreater(len({r['candidate_contract'] for r in self.mapping}), 2)
        for r in self.mapping:
            self.assertEqual(r['contract_verified'], 'False')
            self.assertEqual(r['active_contract_verified'], 'False')

    def test_real_extract_preserves_download_availability_and_utc(self):
        path = ROOT / '_private/event_bars.json'
        source = ROOT / '_private/market_dataset.json'
        if not path.exists() or not source.exists():
            self.skipTest('Private licensed/source artifacts intentionally not in Git')
        extracted = json.loads(path.read_text(encoding='utf-8'))
        self.assertFalse(extracted['synthetic'])
        self.assertEqual(extracted['source_sha256'], digest(source))
        original = json.loads(source.read_text(encoding='utf-8'))
        lookup = {(b['symbol'], b['start']): b for b in original['bars']}
        seen = set()
        for row in extracted['bars']:
            b = Bar(**row)
            key = b.symbol, row['start']
            self.assertNotIn(key, seen)
            seen.add(key)
            self.assertEqual(row, lookup[key])
            self.assertFalse(b.synthetic)
            self.assertEqual(b.start.utcoffset(), timedelta(0))
            self.assertGreaterEqual(b.available_at, b.end)
            self.assertGreaterEqual(b.available_at, b.received_at)
        self.assertEqual(len(seen), sum(int(r['bars_available_95']) for r in self.coverage))


if __name__ == '__main__':
    unittest.main()
