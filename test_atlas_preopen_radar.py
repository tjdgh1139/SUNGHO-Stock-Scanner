from datetime import datetime, date, timedelta, timezone
import unittest
from atlas_market_radar import universe
from atlas_preopen_radar import Bar, freeze_preopen, sell_levels

OPEN=datetime(2026,12,2,tzinfo=timezone.utc)
RUN=OPEN-timedelta(minutes=10)
DATES=[date(2026,11,18)+timedelta(days=i) for i in range(14)
       if (date(2026,11,18)+timedelta(days=i)).weekday()<5]
CLOSES=[97,99,105,102,100,98,95,96,97,99]

def fixture(n=8):
    roster=universe([dict(Code=f"{i:06d}",Name=str(i),Market="KOSPI" if i%2 else "KOSDAQ")
              for i in range(1,n+1)])
    history={c:[Bar(day,price,4e9 if i<9 else 6e9) for i,(day,price)
               in enumerate(zip(DATES,CLOSES))] for c in roster}
    return roster,history

class TestPreopen(unittest.TestCase):
    def test_complete_and_only_top_five(self):
        roster,history=fixture()
        snap=freeze_preopen(roster,history,DATES,RUN,OPEN)
        self.assertEqual((snap.expected,snap.observed,snap.eligible,len(snap.top)),(8,8,8,5))
        self.assertEqual(snap.top[0][1],"000001")

    def test_missing_last_market_bar_blocks(self):
        roster,history=fixture()
        history["000008"].pop()
        snap=freeze_preopen(roster,history,DATES,RUN,OPEN)
        self.assertEqual(snap.top,())
        self.assertEqual(snap.missing,("000008",))

    def test_future_bars_and_no_padding(self):
        roster,history=fixture(2)
        baseline=freeze_preopen(roster,history,DATES,RUN,OPEN)
        self.assertEqual(len(baseline.top),2)
        history["000002"].append(Bar(OPEN.date(),300,100e9))
        self.assertEqual(baseline,freeze_preopen(roster,history,DATES,RUN,OPEN))

    def test_freeze_after_open_rejected(self):
        roster,history=fixture(2)
        with self.assertRaises(ValueError):
            freeze_preopen(roster,history,DATES,OPEN,OPEN)

    def test_net_sell_levels(self):
        self.assertEqual(sell_levels(100000,lambda px:100), (103000,105000))
        self.assertEqual(sell_levels(100000,lambda px:100,fee_bps=5,tax_bps=20), (103400,105400))

if __name__ == "__main__":
    unittest.main()
