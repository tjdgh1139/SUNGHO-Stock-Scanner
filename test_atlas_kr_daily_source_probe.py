import json
import unittest

from atlas_kr_daily_source_probe import EXPECTED, PATH, TRADE_DATE, observed_close, probe


def body(price=1110000, day=TRADE_DATE):
    return {"rt_cd": "0", "output2": [{"stck_bsop_date": day, "stck_clpr": str(price)}]}


class Reply:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class DailyProbeTests(unittest.TestCase):
    def test_uses_krx_raw_and_matches_both(self):
        seen = []

        def get(url, *, headers, params, timeout, allow_redirects):
            self.assertTrue(url.endswith(PATH))
            self.assertEqual(headers["tr_id"], "FHKST03010100")
            self.assertEqual(params["FID_ORG_ADJ_PRC"], "1")
            self.assertEqual(params["FID_COND_MRKT_DIV_CODE"], "J")
            self.assertEqual(params["FID_PERIOD_DIV_CODE"], "D")
            self.assertEqual(params["FID_INPUT_DATE_1"], params["FID_INPUT_DATE_2"])
            self.assertEqual(params["FID_INPUT_DATE_2"], TRADE_DATE)
            self.assertFalse(allow_redirects)
            code = params["FID_INPUT_ISCD"]
            seen.append(code)
            return Reply(body(EXPECTED[code]))

        evidence = probe(key="secret_key", secret="secret_value", get=get,
                         authenticate=lambda *_: "secret_token")
        self.assertEqual(seen, list(EXPECTED))
        self.assertEqual(evidence["status"], "matched")
        self.assertNotIn("secret_", json.dumps(evidence))

    def test_incorrect_close_rejected_without_retry(self):
        calls = []

        def get(*args, **kwargs):
            calls.append(1)
            return Reply(body(1111000))

        result = probe(key="k", secret="s", get=get, authenticate=lambda *_: "t")
        self.assertEqual(result["status"], "not_verified")
        self.assertEqual(len(calls), 2)

    def test_missing_key_makes_no_calls(self):
        def no_calls(*args, **kwargs):
            self.fail("Unexpected network call")

        self.assertEqual(probe(key="", secret="s", get=no_calls, authenticate=no_calls)["status"],
                         "no_credentials")

    def test_invalid_date_duplicate_and_invalid_price(self):
        self.assertIsNone(observed_close(body(day="20261126")))
        self.assertIsNone(observed_close(body("NaN")))
        payload = body()
        payload["output2"] *= 2
        self.assertIsNone(observed_close(payload))
        self.assertIsNone(observed_close({"rt_cd": "1", "output2": body()["output2"]}))


if __name__ == "__main__":
    unittest.main()
