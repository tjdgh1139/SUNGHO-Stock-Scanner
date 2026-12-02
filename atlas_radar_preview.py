"""Staging-only CLI for the same pre-open engine. No orders or alerts."""
import argparse
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path

from atlas_market_radar import KST, universe
from atlas_preopen_radar import Bar, freeze_preopen, load_krx_day


def make_report(roster_rows, days, load_day, as_of, opening, *, clock=None):
    roster = universe(roster_rows)
    history = {}
    # Fetch once per completed date, not once for every ticker.
    for day in days[-10:]:
        for code, bar in load_day(day).items():
            if code in roster:
                history.setdefault(code, []).append(bar)
    snapshot = freeze_preopen(roster,history,days,clock() if clock else as_of,opening)
    return {
        "session_kst":snapshot.session.isoformat(),
        "frozen_at_kst":snapshot.generated.astimezone(KST).isoformat(),
        "opening_kst":snapshot.cutoff.astimezone(KST).isoformat(),
        "expected":snapshot.expected,"observed":snapshot.observed,"eligible":snapshot.eligible,
        "missing":snapshot.missing,"exclusions":snapshot.exclusions,
        "top":[{"rank":rank,"code":code,"name":name,"score":score,"prior_close":close,
                "state":"장전 관찰 후보 · 진입가 미확정"}
               for rank,(score,code,name,close) in enumerate(snapshot.top,1)],
    }


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("roster",type=Path,help="JSON: as_of_session, source, records (Code, Name, Market)")
    p.add_argument("--fixture",type=Path,help="Offline fixture. Never send or publish the example rankings.")
    arg=p.parse_args()
    roster_file=json.loads(arg.roster.read_text(encoding="utf-8"))
    rows=roster_file["records"]
    if arg.fixture:
        fixture=json.loads(arg.fixture.read_text(encoding="utf-8"))
        as_of=datetime.fromisoformat(fixture["as_of"])
        opening=datetime.fromisoformat(fixture["opening"])
        days=[date.fromisoformat(x) for x in fixture["days"]]
        def load_day(day):
            return {c:Bar(day,r["close"],r["turnover"]) for c,r in fixture["bars"][day.isoformat()].items()}
        source="OFFLINE FIXTURE"
    else:
        import exchange_calendars as xc
        import requests
        key=os.environ.get("KRX_OPEN_API_KEY")
        if not key:
            p.error("No authorized KRX daily API key in this staging runtime")
        cal=xc.get_calendar("XKRX")
        as_of=datetime.now(timezone.utc)
        day=as_of.astimezone(KST).date().isoformat()
        if not cal.is_session(day):
            p.error("KRX is closed today")
        opening=cal.session_open(day).to_pydatetime()
        if as_of>=opening:
            p.error("Opening already passed; retrospective calls cannot publish a pre-open watchlist")
        previous=cal.previous_session(day)
        days=[x.date() for x in cal.sessions_window(previous,-10)]
        def load_day(s):
            return load_krx_day(s,key,requests.get)
        source="KRX AUTHORIZED DAILY ADAPTER (staging, verify roster provenance independently)"
    session=opening.astimezone(KST).date().isoformat()
    if roster_file.get("as_of_session")!=session or not roster_file.get("source"):
        p.error("Roster session/provenance missing or does not match the intended session")
    report=make_report(rows,days,load_day,as_of,opening,
                       clock=None if arg.fixture else lambda:datetime.now(timezone.utc))
    print(json.dumps({"source":source,**report},ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
