"""Prepare a separately labeled, no-order KRX historical watchlist."""
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from atlas_eod_watch import build_watch, validate_watch

ROOT = Path(__file__).resolve().parent


def publish_watch(*, input_path, output_path, load_history, clock):
    with input_path.open(encoding="utf-8", newline="") as file:
        universe = [(r["code"], r["name"], r["sector"]) for r in csv.DictReader(file)]
    snapshot = build_watch(universe, load_history, now=clock())
    finish = clock()
    if snapshot is not None:
        snapshot["generated_at_utc"] = finish.isoformat()
    if validate_watch(snapshot, now=finish, producer=True) is None:
        print("No valid previous-session EOD watch; old file was not touched")
        return 1
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output_path)
    print("Historical WATCH only:", snapshot["session_date"], snapshot["reference_date"], snapshot["coverage"])
    return 0


def krx_daily_history(reader, symbol, start):
    # The unprefixed FinanceDataReader route is Naver, not venue-verified KRX.
    # Do not retry it when the exchange route fails.
    return reader("KRX:" + symbol, start)


def main():
    import FinanceDataReader as fdr
    clock = lambda: datetime.now(timezone.utc)
    start = (clock() - timedelta(days=95)).date().isoformat()
    return publish_watch(input_path=ROOT / "config/atlas_preopen_universe.csv",
                         output_path=ROOT / "data/atlas_kr_eod_watch.json",
                         load_history=lambda symbol: krx_daily_history(fdr.DataReader, symbol, start),
                         clock=clock)


if __name__ == "__main__":
    raise SystemExit(main())
