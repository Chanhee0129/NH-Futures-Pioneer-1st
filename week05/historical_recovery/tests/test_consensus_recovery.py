import csv
from datetime import date,timezone
from pathlib import Path
import unittest
from bs4 import BeautifulSoup
from week05.historical_recovery.recover_consensus import calendar_week,table_grid,dt,numeric,ROOT

class ConsensusValidationTests(unittest.TestCase):
    def test_exact_week_rejects_neighboring_week(self):
        first,last=calendar_week('Economic Calendar for 18 – 22 Nov 2024 with Inflation')
        self.assertEqual((first,last),(date(2024,11,18),date(2024,11,22)))
        self.assertFalse(first<=date(2024,11,27)<=last)
        self.assertIsNone(calendar_week('Economic Calendar 18 – 29 Nov 2024'))

    def test_rowspan_keeps_nation_and_day(self):
        soup=BeautifulSoup('<table><tr><td rowspan="2">Wednesday</td><td>Japan</td><td>CPI</td><td>1</td><td>2</td></tr><tr><td>UK</td><td>CPI</td><td>3</td><td>4</td></tr></table>','html.parser')
        grid=table_grid(soup.table)
        self.assertEqual(grid[1],['Wednesday','UK','CPI','3','4'])

    def test_timestamp_precision_and_timezone(self):
        self.assertEqual(dt('2026-02-17T11:44:47.3280000Z').microsecond,328000)
        with self.assertRaises(ValueError):dt('2026-02-17T11:44:47.3280001Z')
        self.assertEqual(dt('2024-11-18T09:58:57+07:00').astimezone(timezone.utc).hour,2)
        self.assertEqual(numeric('−0.3%'),'-0.3')
        self.assertEqual(numeric('1.0% actual vs 0.4% forecast'),'')

    def test_evidence_cannot_be_promoted_from_archive(self):
        with (ROOT/'consensus_pit.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
        self.assertEqual(len({r['event_id'] for r in rows}),48)
        for r in rows:
            self.assertEqual(r['final_snapshot_verified'],'False')
            if r['source']=='CME_ECONODAY_ARCHIVE':self.assertEqual(r['pre_release_verified'],'False')
            if r['pre_release_verified']=='True':
                self.assertLess(dt(r['published_at']),dt(r['release_time_utc']))
                self.assertLess(dt(r['modified_at']),dt(r['release_time_utc']))
        distinct=[r for r in rows if r['event_id']=='consumerpriceinflationukmarch2025' and r['source']=='MNI_PUBLIC_PREVIEW']
        self.assertEqual({r['consensus_value'] for r in distinct},{'2.62','2.7'})
        revised=[r for r in rows if r['verification_status']=='POST_RELEASE_MODIFICATION']
        self.assertTrue(revised)
        self.assertTrue(all(r['pre_release_verified']=='False' for r in revised))

if __name__=='__main__':unittest.main()
