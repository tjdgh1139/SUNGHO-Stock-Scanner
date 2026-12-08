from datetime import datetime, timedelta, date, timezone
import unittest
from atlas_market_radar import (universe, sweep, radar, rebound_context, quote_params,
                               parse_batch, confirm_early, first_followthrough, early_rows_for_display, Quote)

T = datetime(2026, 12, 2, 1, tzinfo=timezone.utc)

def listing(n):
    return universe([dict(Code=f"{i:06d}",Name=str(i),Market="KOSPI" if i%2 else "KOSDAQ") for i in range(1,n+1)])

def row(code,price=200,pct=2,amount=4e9,high=200):
    return dict(inter_shrn_iscd=code, inter2_prpr=price, prdy_ctrt=pct,
                acml_tr_pbmn=amount,acml_vol=100,inter2_hgpr=high)

def payload(codes,**kw):
    return {"rt_cd":"0","output":[row(c,**kw) for c in codes]}

class RadarTest(unittest.TestCase):
    def test_full_both_markets_and_last_symbol(self):
        u=listing(2625)
        batches=[]
        def fetch(codes):
            batches.extend(codes)
            self.assertLessEqual(len(codes),30)
            return payload(codes)
        s=sweep(u,fetch,lambda:T,lambda t:True)
        self.assertTrue(s.complete)
        self.assertEqual(list(u),batches)
        self.assertEqual(len(radar(s)),2625)
        self.assertIn("002625",{c[2] for c in radar(s)})

    def test_partial_never_ranks(self):
        u=listing(32)
        s=sweep(u,lambda codes:payload(codes[1:]),lambda:T,lambda t:True)
        self.assertFalse(s.complete)
        self.assertEqual(set(s.reasons),{"000001","000031"})
        self.assertEqual(radar(s),[])

    def test_timeout_and_market_close(self):
        times=iter([T,T,T+timedelta(seconds=91),T+timedelta(seconds=91),T+timedelta(seconds=91)])
        s=sweep(listing(33),payload,lambda:next(times),lambda t:True)
        self.assertFalse(s.complete)
        self.assertEqual(len(s.reasons),33)

    def test_nonlisted_or_duplicate_row_does_not_fill_missing(self):
        data={"rt_cd":"0","output":[row("000001"),row("000001"),row("999999")]}
        q, reasons=parse_batch(data,["000001","000002"],T)
        self.assertEqual(q,{})
        self.assertEqual(reasons,{"000001":"응답 불량","000002":"시세 미수신"})

    def test_venue_and_alphanumeric_code(self):
        p=quote_params(["298040","0008J0"])
        self.assertEqual(p["FID_COND_MRKT_DIV_CODE_2"],"J")
        self.assertEqual(p["FID_INPUT_ISCD_2"],"0008J0")
        with self.assertRaises(ValueError):
            quote_params(["000001"]*31)

    def test_first_sweep_not_early_and_recheck(self):
        u=listing(2)
        old=sweep(u,payload,lambda:T,lambda t:True)
        self.assertIsNone(confirm_early(radar(old)[0],old.seen["000001"],T))
        newtime=T+timedelta(seconds=35)
        new=sweep(u,lambda codes:payload(codes,price=201,amount=4.2e9,high=201),lambda:newtime,lambda t:True)
        c=radar(new,old)[0]
        self.assertEqual(c[3],"급등 전조 관찰")
        self.assertIsNone(confirm_early(c,c[4],newtime))
        self.assertEqual(confirm_early(c,c[4],newtime,exchange_trade_at=newtime),(newtime,201))
        for offset in (-13, 1, -86400):
            with self.subTest(exchange_time_offset=offset):
                self.assertIsNone(confirm_early(c,c[4],newtime,
                    exchange_trade_at=newtime+timedelta(seconds=offset)))
        self.assertIsNone(confirm_early(c,c[4],newtime,
            exchange_trade_at=newtime.replace(tzinfo=None)))
        explosive=Quote(c[2],216,8,4.9e9,110,216,newtime)
        self.assertIsNone(confirm_early(c,explosive,newtime,exchange_trade_at=newtime))
        self.assertIsNone(confirm_early(c,c[4],newtime+timedelta(seconds=13),exchange_trade_at=newtime))

    def test_display_expires_by_trade_time_not_worker_confirmation(self):
        row = {"전조 확인 KST": "10:00:10", "전조 기준가": 200, "_krx_trade_at": T,
               "장중 분류": "급등 전조 관찰"}
        early, other = early_rows_for_display([row], T+timedelta(seconds=12))
        self.assertEqual(len(early), 1)
        self.assertNotIn("_krx_trade_at", early[0])
        self.assertEqual(other, [])
        early, other = early_rows_for_display([row], T+timedelta(seconds=12, microseconds=1))
        self.assertEqual(early, [])
        self.assertIsNone(other[0]["전조 기준가"])
        self.assertIsNone(other[0]["전조 확인 KST"])
        self.assertEqual(row["전조 기준가"], 200)

    def test_display_fails_closed_on_missing_future_or_unzoned_trade_time(self):
        for trade_at in (None, T+timedelta(seconds=1), T.replace(tzinfo=None)):
            with self.subTest(trade_at=trade_at):
                row = {"전조 확인 KST": "10:00:00", "전조 기준가": 200, "_krx_trade_at": trade_at}
                early, other = early_rows_for_display([row], T)
                self.assertFalse(early)
                self.assertIsNone(other[0]["전조 확인 KST"])

    def test_cross_day_never_early(self):
        u=listing(2)
        old=sweep(u,payload,lambda:T,lambda t:True)
        new=sweep(u,lambda codes:payload(codes,price=201,amount=4.2e9,high=201),
                  lambda:T+timedelta(days=1),lambda t:True)
        self.assertNotIn("급등 전조 관찰",{item[3] for item in radar(new,old)})

    def test_post_move_never_early(self):
        u=listing(2)
        s=sweep(u,lambda codes:payload(codes,pct=8),lambda:T,lambda t:True)
        self.assertEqual(radar(s)[0][3],"이미 강하게 상승")
        self.assertIsNone(confirm_early(radar(s)[0],s.seen["000001"],T))

    def test_hyosung_pullback_from_asof_bars_only(self):
        daily=[(date(2026,11,d),2480000 if d==30 else px) for d,px in (
            (18,1680000),(19,1796000),(20,1679000),(23,1639000),
            (24,1763000),(25,1608000),(26,1613000),(27,1724000),(30,0))]
        quote=Quote("298040",1781000,3.306,4e9,1000,1790000,T)
        self.assertEqual(rebound_context(daily,quote,date(2026,11,30),date(2026,11,27)),
                         "눌림 뒤 재상승 · 이전 고점 아래")
        self.assertEqual(rebound_context(daily,quote,date(2026,11,30),date(2026,11,28)),
                         "일봉 최신성 미확인")

    def test_evaluation_does_not_count_pre_signal_price_or_truncated_followup(self):
        self.assertEqual(first_followthrough(T,100,[(T,110),(T+timedelta(minutes=4),104)]),("적중",240))
        self.assertEqual(first_followthrough(T,100,[(T,110),(T+timedelta(minutes=4),101)]),("미확인",None))
        self.assertEqual(first_followthrough(T,100,[(T+timedelta(minutes=31),104)]),("미달",None))

if __name__ == "__main__":
    unittest.main()
