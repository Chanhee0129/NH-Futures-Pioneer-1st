"""Regression tests against actual captured ONS documents, never invented events."""
import csv
import hashlib
import json
from pathlib import Path
import unittest

from bs4 import BeautifulSoup
from week05.historical_recovery.recover_ons import cpi_metric, retail_metrics
from week05.historical_recovery.recover_ons_vintages import index_versions, extract_vintage

ROOT = Path(__file__).resolve().parents[1]


def soup(name):
    return BeautifulSoup((ROOT/'raw/ons'/name).read_bytes(), 'html.parser')


class OnsRecoveryTests(unittest.TestCase):
    def test_frozen_48_originals_have_exact_manifest_hashes(self):
        manifest = json.loads((ROOT/'input_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(48,len(manifest['ons_cached']))
        for row in manifest['ons_cached']:
            with self.subTest(event_id=row['event_id']):
                self.assertEqual(row['sha256'],hashlib.sha256((ROOT/row['file']).read_bytes()).hexdigest())

    def test_cpi_excludes_cpih_and_hypothetical_corrected_rate(self):
        doc = soup('cpi_2025-04_v1.html')
        self.assertEqual((3.5,2.6),cpi_metric(doc)[:2])
        self.assertEqual((3.8,3.4),cpi_metric(doc,True)[:2])
        self.assertEqual(3.5,cpi_metric(soup('cpi_2025-04.html'))[0])

    def test_retail_keeps_sign_and_monthly_vs_annual_distinct(self):
        mom,yoy = retail_metrics(soup('retail_sales_2025-05.html'),'2025-05')
        self.assertEqual((-2.7,1.3),mom[:2])
        self.assertEqual(-1.3,yoy[0])

    def test_retail_annual_flat_and_list_format(self):
        self.assertEqual(0.0,retail_metrics(soup('retail_sales_2026-04.html'),'2026-04')[1][0])
        self.assertEqual(4.2,retail_metrics(soup('retail_sales_2026-06.html'),'2026-06')[1][0])

    def test_first_vintage_gate_and_revised_previous(self):
        with (ROOT/'ons_first_release.csv').open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f))
        self.assertEqual(96,len(rows))
        self.assertTrue(all(r['actual_value'] != '' for r in rows))
        expected={('consumerpriceinflationukdecember2024','CPI_HEADLINE_YOY'),('consumerpriceinflationukdecember2024','CPI_CORE_YOY'),
                  ('consumerpriceinflationukapril2025','CPI_HEADLINE_YOY'),('consumerpriceinflationukapril2025','CPI_CORE_YOY'),
                  ('retailsalesgreatbritainoctober2025','RETAIL_VOLUME_MOM'),('retailsalesgreatbritainoctober2025','RETAIL_VOLUME_YOY')}
        for name in ('ons_dataset_cells.json','ons_cpi_vintage_cells.json'):
            file=ROOT/name
            if file.exists():
                expected|={(r['event_id'],r['metric']) for r in json.loads(file.read_text()) if r.get('first_release_verified')}
        self.assertEqual(expected,{(r['event_id'],r['metric']) for r in rows if r['first_release_verified']=='True'})
        for r in rows:
            if r['first_release_verified']=='True':
                self.assertIn('/previous/v',r['first_release_source_url'])
                self.assertEqual(r['actual_value'],r['first_release_actual_value'])
            else:
                self.assertEqual('',r['first_release_actual_value'])
        r=next(r for r in rows if r['reference_month']=='2026-09' and r['metric']=='RETAIL_VOLUME_MOM')
        self.assertEqual('0.7',r['previous_value_at_release'])
        self.assertEqual('0.5',r['previous_dated_bulletin_value'])
        self.assertEqual('0.2',r['previous_revision_pp'])

    def test_archive_mapping_uses_supersession_as_end_not_start(self):
        rows=index_versions()
        october=next(r for r in rows if r['reference_month']=='2024-10')
        self.assertIn('/previous/v119/',october['source_url'])
        self.assertEqual('2024-11-22T07:00:00+00:00',october['valid_from'])
        self.assertEqual('2024-12-20T07:00:00+00:00',october['valid_until'])

    def test_raw_workbook_proves_period_clock_and_direct_prior_yoy(self):
        manifest=json.loads((ROOT/'ons_dataset_vintages.json').read_text())
        sample=next(r for r in manifest if r['reference_month']=='2024-10')
        if not (ROOT/sample['local_file']).exists():
            self.skipTest('Large public source workbook is intentionally gitignored; run --fetch to verify cells')
        rows=extract_vintage(sample)
        yoy=next(r for r in rows if r['metric']=='RETAIL_VOLUME_YOY')
        self.assertEqual(3.2,yoy['previous_value_at_release'])
        self.assertTrue(yoy['first_release_verified'])
        self.assertEqual('KPSA1',yoy['sheet'])
        self.assertEqual('B449',yoy['previous_cell'])


if __name__ == '__main__':
    unittest.main()
