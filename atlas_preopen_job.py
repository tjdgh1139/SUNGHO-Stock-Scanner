"""Scheduled KR preopen screening. No API secrets or orders required.

Uses historical public OHLCV and publishes only validated EOD WATCH candidates.
A full news/catalyst/foreign-flow ranking is NOT implemented here.
"""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import csv,json,sys,os,tempfile
from atlas_preopen_background import build_snapshot,phase,KST
from atlas_market_calendar import krx_session, CalendarUnavailable

ROOT=Path(__file__).resolve().parent
UNIVERSE=ROOT/"config/atlas_preopen_universe.csv"
OUTPUT=ROOT/"data/atlas_preopen_kr_latest.json"


def record_outcome(outcome):
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as stream:
            stream.write(f"atlas_result={outcome}\n")


def main(now=None, *, clock=None, load_history=None, expected_phase=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    now = now or clock()
    if now.tzinfo is None:
        raise ValueError("Timezone required")
    expected_phase = expected_phase or os.environ.get("ATLAS_EXPECTED_PHASE") or None
    if expected_phase not in (None, "first", "recheck"):
        raise ValueError("Invalid expected phase")
    try:
        session_open = krx_session(now.astimezone(KST).date(), strict=True)
    except CalendarUnavailable:
        print("KRX calendar unavailable; no publication")
        return 6
    if not session_open:
        print("KRX non-session; no publication")
        record_outcome("closed")
        return 0
    current_phase = phase(now)
    if current_phase is None or (expected_phase and current_phase != expected_phase):
        print("MISSED: outside intended KST preopen phase; no publication")
        return 2
    with UNIVERSE.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    universe = [(r["code"], r["name"], r["sector"]) for r in rows]
    start = (now-timedelta(days=95)).strftime("%Y-%m-%d")
    if load_history is None:
        import FinanceDataReader as fdr
        load_history = lambda symbol: fdr.DataReader(symbol, start)
    snapshot = build_snapshot(universe, load_history, now=now)
    def valid_finish(finished):
        return (finished.tzinfo is not None and finished >= now and
                finished.astimezone(KST).strftime("%Y%m%d") == snapshot["session_date"] and
                phase(finished) == snapshot["phase"])
    finished = clock()
    if not valid_finish(finished):
        print("MISSED: preopen window expired during scan; no publication")
        return 3
    if not snapshot["candidates"]:
        print("NO_CANDIDATES: no validated EOD candidates; no publication")
        return 4
    snapshot["generated_at_utc"] = finished.isoformat()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                dir=OUTPUT.parent, prefix=OUTPUT.name+".", suffix=".tmp", delete=False) as f:
            temp_path = Path(f.name)
            json.dump(snapshot, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if not valid_finish(clock()):
            print("MISSED: window expired before replacement; no publication")
            return 3
        temp_path.replace(OUTPUT)
        # This is local receipt only, not remote Git push or workflow completion.
        if not valid_finish(clock()):
            print("MISSED: local receipt crossed deadline; snapshot not certified on time")
            return 3
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()
    print("Published", snapshot["phase"], "session", snapshot["session_date"],
          "validated", snapshot["coverage"]["validated"], "top", len(snapshot["candidates"]))
    record_outcome("built")
    return 0


if __name__ == "__main__":
    sys.exit(main())
