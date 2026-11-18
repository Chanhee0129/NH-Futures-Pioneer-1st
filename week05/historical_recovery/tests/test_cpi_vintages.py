"""CPI vintage checks use downloaded official workbooks, never fabricated prices."""
import csv
from datetime import datetime
import json
from pathlib import Path
import unittest

from week05.historical_recovery.recover_cpi_vintages import extract_vintage, hashfile

ROOT = Path(__file__).resolve().parents[1]


class CPIVintageAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT/'ons_cpi_vintages.json'
        if not path.exists():
            raise unittest.SkipTest('CPI vintage probe not yet run')
        cls.mapping = json.loads(path.read_text(encoding='utf-8'))
        cls.cells = json.loads((ROOT/'ons_cpi_vintage_cells.json').read_text(encoding='utf-8'))
        with (ROOT/'ons_first_release.csv').open(encoding='utf-8-sig', newline='') as f:
            cls.bulletins = {(r['event_id'],r['metric']): r for r in csv.DictReader(f) if r['event_type']=='CPI'}

    def test_superseded_date_is_not_publication_date(self):
        self.assertEqual(len(self.mapping), 24)
        for row in self.mapping:
            self.assertEqual(row['valid_from'], row['release_time_utc'])
            if row['archived']:
                self.assertGreater(datetime.fromisoformat(row['valid_until']), datetime.fromisoformat(row['valid_from']))
                self.assertIn('/previous/v', row['source_url'])

    def test_cpi_cdid_and_original_values(self):
        for row in self.cells:
            self.assertEqual(row['cdid'], {'CPI_HEADLINE_YOY':'D7G7', 'CPI_CORE_YOY':'DKO8'}[row['metric']])
            self.assertEqual(row['actual_value'], float(self.bulletins[(row['event_id'],row['metric'])]['actual_value']))
            self.assertEqual(row['publication_clock_source'], 'ONS_VERSION_INDEX_VALID_FROM_AND_CALENDAR')
            if row['first_release_verified']:
                self.assertTrue(row['archived'])
                self.assertTrue(row['workbook_modified_before_release'])
                self.assertTrue(row['bulletin_actual_matches'])
                self.assertTrue(row['bulletin_previous_matches'])
            if not row['archived']:
                self.assertFalse(row['first_release_verified'])

    def test_both_workbook_layouts_and_misaligned_version_rejection(self):
        # June 2026 uses the full "June" label whereas the other columns use
        # abbreviated months; verify the actual official workbook variant.
        for month, expected_sheet in [('2024-10','Table 28'), ('2026-08','Table 21'), ('2026-06','Table 21')]:
            row = next(r for r in self.mapping if r['reference_month']==month)
            path = ROOT/row['local_file']
            if not path.exists():
                self.skipTest('Private OGL workbook intentionally omitted from Git')
            self.assertEqual(hashfile(path), row['source_sha256'])
            extracted = extract_vintage(row, self.bulletins)
            self.assertEqual(len(extracted), 2)
            self.assertEqual({x['sheet'] for x in extracted}, {expected_sheet})
            # Adversarial metadata only: an adjacent version must fail instead
            # of becoming a false first-release observation.
            wrong = dict(row, valid_from=row['valid_until'])
            with self.assertRaisesRegex(AssertionError, 'Archive interval'):
                extract_vintage(wrong, self.bulletins)


if __name__=='__main__':
    unittest.main()
