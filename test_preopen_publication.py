"""Offline regression: synthetic OHLCV only, no public/provider traffic."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime
import pandas as pd
import atlas_preopen_job as job
from atlas_market_calendar import krx_session, CalendarUnavailable


def at(time, day='2026-11-11'):
    return datetime.fromisoformat(day+'T'+time+'+09:00')


def history(last='2026-11-10'):
    return pd.DataFrame({'Close':[100000]*30,'High':[101000]*30,
                         'Low':[99000]*30,'Volume':[100000]*30},
                        index=pd.bdate_range(end=last,periods=30))


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root/'snapshot.json'
        self.output.write_bytes(b'previous bytes\n')
        self.universe = self.root/'universe.csv'
        self.universe.write_text('code,name,sector\n000660,SK,semiconductor\n')
        for name,value in [('OUTPUT',self.output),('UNIVERSE',self.universe)]:
            p=patch.object(job,name,value); p.start(); self.addCleanup(p.stop)
        p=patch.object(job,'krx_session',return_value=True)
        self.calendar=p.start(); self.addCleanup(p.stop)
        self.calls=[]
    def load(self, symbol):
        self.calls.append(symbol)
        return history()
    def run_job(self, start='07:55:00', finish='07:56:00', **kw):
        return job.main(at(start),clock=lambda:at(finish),load_history=self.load,**kw)
    def preserved(self):
        self.assertEqual(self.output.read_bytes(),b'previous bytes\n')
        self.assertEqual(list(self.root.glob('*.tmp')),[])
    def test_observed_nov11_1038_is_failure_not_green(self):
        self.assertEqual(self.run_job('10:38:23','10:38:24'),2)
        self.assertEqual(self.calls,[]); self.preserved()
    def test_intended_first_cannot_be_relabelled_recheck(self):
        self.assertEqual(self.run_job(expected_phase='first'),2)
        self.preserved()
    def test_before_recheck_is_missed(self):
        self.assertEqual(self.run_job('07:49:59',expected_phase='recheck'),2)
    def test_0754_0755_0759_actual_phase_boundaries(self):
        # Current contract allows recheck from 07:50, not just 07:55.
        for t in ('07:54:00','07:55:00','07:59:59'):
            with self.subTest(t=t):
                self.assertEqual(self.run_job(t,t,expected_phase='recheck'),0)
    def test_at_0800_fails(self):
        self.assertEqual(self.run_job('08:00:00','08:00:00'),2); self.preserved()
    def test_scan_crosses_deadline(self):
        self.assertEqual(self.run_job(finish='08:00:00'),3); self.preserved()
    def test_scan_crosses_phase(self):
        self.assertEqual(self.run_job('07:49:00','07:50:00'),3); self.preserved()
    def test_scan_crosses_date_same_phase(self):
        self.assertEqual(job.main(at('07:55:00'),clock=lambda:at('07:56:00','2026-11-12'),load_history=self.load),3)
        self.preserved()
    def test_clock_moves_back(self):
        self.assertEqual(self.run_job(finish='07:54:59'),3); self.preserved()
    def test_empty_history_is_failure(self):
        self.assertEqual(job.main(at('07:55:00'),clock=lambda:at('07:56:00'),load_history=lambda _:None),4)
        self.preserved()
    def test_stale_history_is_failure(self):
        self.assertEqual(job.main(at('07:55:00'),clock=lambda:at('07:56:00'),load_history=lambda _:history('2026-10-30')),4)
        self.preserved()
    def test_unknown_calendar_fails(self):
        self.calendar.side_effect=CalendarUnavailable()
        self.assertEqual(self.run_job(),6); self.preserved()
    def test_known_non_session_skips(self):
        self.calendar.return_value=False
        self.assertEqual(self.run_job(),0); self.assertEqual(self.calls,[]); self.preserved()
    def test_no_live_or_buy_claim(self):
        self.assertEqual(self.run_job(),0)
        data=json.loads(self.output.read_text())
        self.assertEqual(data['session_date'],'20261111')
        self.assertEqual(data['phase'],'recheck')
        self.assertIn('NOT LIVE',data['candidates'][0]['source'])
        self.assertTrue(data['candidates'][0]['status'].startswith('WATCH'))
    def test_expiry_during_serialization_preserves_previous(self):
        times=iter([at('07:59:58'),at('08:00:00')])
        self.assertEqual(job.main(at('07:55:00'),clock=lambda:next(times),load_history=self.load),3)
        self.preserved()
    def test_receipt_crossing_deadline_not_certified(self):
        times=iter([at('07:59:58'),at('07:59:59'),at('08:00:00')])
        self.assertEqual(job.main(at('07:55:00'),clock=lambda:next(times),load_history=self.load),3)
    def test_replace_failure_keeps_previous(self):
        with patch.object(Path,'replace',side_effect=OSError('simulated disk fault')):
            with self.assertRaises(OSError): self.run_job()
        self.preserved()
    def test_repeat_is_safe_and_complete_json(self):
        self.assertEqual(self.run_job(),0)
        first=self.output.read_bytes()
        self.assertEqual(self.run_job(),0)
        self.assertEqual(self.output.read_bytes(),first)
    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError):
            job.main(datetime(2026,11,11,7,55))
    def test_strict_calendar_does_not_change_legacy_fail_closed(self):
        class Bad:
            def is_session(self,day): raise ValueError('unavailable')
        day=at('07:55:00').date()
        self.assertFalse(krx_session(day,calendar=Bad()))
        with self.assertRaises(CalendarUnavailable): krx_session(day,calendar=Bad(),strict=True)

if __name__=='__main__': unittest.main()
