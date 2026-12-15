from datetime import date, datetime, timedelta, timezone
from copy import deepcopy
import sys, types, importlib.util
import unittest
import pandas as pd

if importlib.util.find_spec("requests") is None:
    stub = types.ModuleType("requests")
    stub.get = lambda *a, **k: (_ for _ in ()).throw(AssertionError("Unexpected network call"))
    stub.RequestException = RuntimeError
    sys.modules["requests"] = stub

from atlas_preopen_background import build_snapshot
from atlas_preopen_published import validate_snapshot

NOW = datetime(2026, 12, 14, 22, 55, tzinfo=timezone.utc)
TODAY = date(2026, 12, 15)
MON = date(2026, 12, 14)
FRI = date(2026, 12, 11)

class Calendar:
    def __init__(self, prior=MON, open_=True):
        self.prior = prior
        self.open = open_
    def is_session(self, day):
        return day == TODAY.isoformat() and self.open
    def previous_session(self, day):
        if self.prior is None:
            raise ValueError("Unavailable session calendar")
        return self.prior

def history(last):
    return pd.DataFrame({"Close": 50000, "High": 51000, "Low": 49000, "Volume": 100000},
                        index=pd.bdate_range(end=last, periods=27))

def payload(*dates):
    return dict(schema_version=1, market="KR", session_date="20261215",
                phase="recheck", generated_at_utc=NOW.isoformat(),
                coverage={"attempted": len(dates), "validated": len(dates)},
                candidates=[dict(symbol=f"{i+1:06d}", name=str(i), score=60, last_close=50000,
                                 last_trading_date=d.isoformat(), source="FDR · NOT LIVE")
                            for i,d in enumerate(dates)])

class FreshnessTest(unittest.TestCase):
    def test_build_excludes_friday_when_monday_was_open(self):
        s = build_snapshot([("000001","stale","A"),("000002","fresh","B")],
                           lambda code: history(FRI if code=="000001" else MON),
                           now=NOW, calendar=Calendar())
        self.assertEqual([r["symbol"] for r in s["candidates"]], ["000002"])
        self.assertEqual(s["coverage"], {"attempted": 2, "validated": 1})

    def test_mixed_payload_is_rejected(self):
        self.assertIsNone(validate_snapshot(payload(MON, FRI), now=NOW, calendar=Calendar()))

    def test_correct_bars_survive(self):
        self.assertIsNotNone(validate_snapshot(payload(MON), now=NOW, calendar=Calendar()))

    def test_previous_session_can_span_a_long_holiday(self):
        previous = TODAY-timedelta(days=7)
        s=build_snapshot([("000001","after break","A")],lambda _:history(previous),
                         now=NOW,calendar=Calendar(previous))
        self.assertEqual(len(s["candidates"]),1)
        self.assertIsNotNone(validate_snapshot(s,now=NOW,calendar=Calendar(previous)))

    def test_calendar_closed_or_missing_fails_closed(self):
        for c in (Calendar(open_=False), Calendar(prior=None)):
            with self.subTest(calendar=c):
                self.assertIsNone(build_snapshot([], lambda _: self.fail("must not query"), now=NOW, calendar=c))
                self.assertIsNone(validate_snapshot(payload(MON),now=NOW,calendar=c))
