"""Fixed, read-only KIS source check; prints only public quote evidence.

Run on authorized staging with its existing KIS_APP_KEY / KIS_APP_SECRET.
Exit 0 means both dated raw closes match a published regular-session reference.
It does not establish volume semantics, adjusted-history quality, or readiness.
"""
import json
import os
import re
from datetime import datetime, timezone

from atlas_kis_readonly import BASE_URL, token_request

TRADE_DATE = "20261127"
EXPECTED = {"000660": 1110000, "009150": 821000}
PATH = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
TR_ID = "FHKST03010100"
REFERENCE = (
    "https://www.samsungpop.com/common.do?"
    "cmd=down&contentType=application%2Fpdf&"
    "fileName=4010%2F2026112716475809K_02_02.pdf&inlineYn=Y&saveKey=research.pdf"
)


def observed_close(body):
    if not isinstance(body, dict) or body.get("rt_cd") != "0":
        return None
    rows = body.get("output2")
    if not isinstance(rows, list):
        return None
    dated = [row for row in rows if isinstance(row, dict) and row.get("stck_bsop_date") == TRADE_DATE]
    if len(dated) != 1:
        return None
    price = str(dated[0].get("stck_clpr", ""))
    if not re.fullmatch(r"[0-9]{1,12}", price):
        return None
    return int(price) or None


def probe(*, key, secret, get, authenticate=token_request):
    evidence = {
        "source": "KIS", "market_request": "J", "frequency": "D",
        "basis": "unadjusted", "trade_date": TRADE_DATE, "tr_id": TR_ID,
        "reference": REFERENCE, "rows": [], "status": "no_credentials",
    }
    if not key or not secret:
        return evidence
    try:
        token = authenticate(key, secret)
    except Exception:
        # Never emit an exception body or request headers.
        evidence["status"] = "authentication_failed"
        return evidence
    for code, expected in EXPECTED.items():
        got = None
        try:
            response = get(
                BASE_URL + PATH,
                headers={"authorization": "Bearer " + token, "appkey": key,
                         "appsecret": secret, "tr_id": TR_ID, "custtype": "P"},
                params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code,
                        "FID_INPUT_DATE_1": TRADE_DATE, "FID_INPUT_DATE_2": TRADE_DATE,
                        "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "1"},
                timeout=8, allow_redirects=False,
            )
            if response.status_code == 200:
                got = observed_close(response.json())
        except Exception:
            pass  # One read per symbol, no retry or ambiguous-market fallback.
        evidence["rows"].append({
            "code": code, "reference_close_krw": expected, "observed_close_krw": got,
            "match": got == expected, "receipt_utc": datetime.now(timezone.utc).isoformat(),
        })
    evidence["status"] = "matched" if all(row["match"] for row in evidence["rows"]) else "not_verified"
    return evidence


def main():
    import requests

    result = probe(key=os.getenv("KIS_APP_KEY"), secret=os.getenv("KIS_APP_SECRET"), get=requests.get)
    print(json.dumps(result))
    return 0 if result["status"] == "matched" else 2


if __name__ == "__main__":
    raise SystemExit(main())
