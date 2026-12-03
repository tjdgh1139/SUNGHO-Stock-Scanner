from datetime import date, datetime, timedelta, timezone
import unittest
from atlas_preopen_radar import load_krx_day, check_paper_sale

class Response:
    def __init__(self,row):
        self.row=row
    def raise_for_status(self):
        pass
    def json(self):
        return {"OutBlock_1":[self.row]}

class AdapterTest(unittest.TestCase):
    def test_fetches_both_markets_with_exact_date(self):
        calls=[]
        def get(url,*,headers,params,timeout):
            calls.append(url)
            self.assertEqual(headers["AUTH_KEY"],"placeholder")
            self.assertEqual(params,{"basDd":"20261201"})
            kospi=url.endswith("/stk_bydd_trd")
            return Response(dict(ISU_CD="298040" if kospi else "247540",
                                 BAS_DD="20261201",MKT_NM="KOSPI" if kospi else "KOSDAQ",
                                 TDD_CLSPRC="1000",ACC_TRDVAL="8000"))
        rows=load_krx_day(date(2026,12,1),"placeholder",get)
        self.assertEqual(set(rows),{"298040","247540"})
        self.assertEqual(len(calls),2)

    def test_wrong_date_rejected(self):
        with self.assertRaises(ValueError):
            load_krx_day(date(2026,12,1),"placeholder",lambda *a,**kw:
                Response(dict(ISU_CD="298040",BAS_DD="20261130",MKT_NM="KOSPI")))

    def test_sell_window(self):
        t=datetime(2026,12,2,tzinfo=timezone.utc)
        later=t+timedelta(minutes=10)
        self.assertEqual(check_paper_sale(t,100,105,97,[(t,110),(later,106)],later),
                         ("목표가 도달",later))
        self.assertEqual(check_paper_sale(t,100,105,97,[(t,110),(later,96)],later),
                         ("손절가 도달",later))
        self.assertEqual(check_paper_sale(t,100,105,97,[(t,110)],later),("시세 부족",None))
