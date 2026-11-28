"""Independent historical watchlist; never a live quote or frozen recheck."""
from datetime import date, datetime, time, timezone
from math import isfinite
from zoneinfo import ZoneInfo

import requests

from atlas_preopen_background import score_history

KST = ZoneInfo("Asia/Seoul")
URL = "https://raw.githubusercontent.com/tjdgh1139/SUNGHO-Stock-Scanner/main/data/atlas_kr_eod_watch.json"
KIND = "KR_HISTORICAL_WATCH"
SOURCE = "FinanceDataReader KRX-only historical EOD · NOT LIVE"
READY_AFTER = time(18)  # Conservative data-availability floor for the prior session.


def _calendar(calendar):
    if calendar is None:
        import exchange_calendars
        return exchange_calendars.get_calendar("XKRX")
    return calendar


def _day(label):
    return label.date() if hasattr(label, "date") else label


def reference_session(session, calendar):
    if not calendar.is_session(session.isoformat()):
        return None
    return _day(calendar.previous_session(session.isoformat()))


def preparation_session(now, *, calendar=None):
    if now.tzinfo is None:
        return None
    cal = _calendar(calendar)
    local = now.astimezone(KST)
    today = local.date()
    if cal.is_session(today.isoformat()):
        if local.time() >= READY_AFTER:
            return _day(cal.next_session(today.isoformat()))
        if local.time() < time(15, 30):
            return today
        return None  # Avoid rollover between close and source-ready time.
    return _day(cal.date_to_session(today.isoformat(), direction="next"))


def _timestamp(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return stamp if stamp.tzinfo is not None else None


def build_watch(universe, load_history, *, now, calendar=None):
    """Build for the correct session without relying on a five-minute cron."""
    cal = _calendar(calendar)
    target = preparation_session(now, calendar=cal)
    if target is None:
        return None
    reference = reference_session(target, cal)
    if reference is None or now.astimezone(KST) < datetime.combine(reference, READY_AFTER, KST):
        return None
    score_time = datetime.combine(target, time(7), KST)
    rows, seen, attempted = [], set(), 0
    for symbol, name, sector in universe:
        if (not isinstance(symbol, str) or len(symbol) != 6 or
                not symbol.isascii() or not symbol.isdigit() or symbol in seen):
            continue
        seen.add(symbol)
        attempted += 1
        try:
            item = score_history(symbol, name, sector, load_history(symbol), now=score_time)
        except Exception:
            continue
        if item and item["last_trading_date"] == reference.isoformat():
            rows.append({**item, "source": SOURCE})
    rows.sort(key=lambda row: (row["score"], row["volume_ratio"], row["symbol"]), reverse=True)
    if not rows:
        return None
    return {"schema_version": 1, "kind": KIND, "session_date": target.isoformat(),
            "reference_date": reference.isoformat(), "generated_at_utc": now.astimezone(timezone.utc).isoformat(),
            "coverage": {"attempted": attempted, "validated": len(rows)}, "candidates": rows[:5]}


def validate_watch(watch, *, now=None, calendar=None, producer=False):
    """Require the exact prior exchange session; never adapt to tracker schema."""
    now = now or datetime.now(timezone.utc)
    try:
        if (now.tzinfo is None or not isinstance(watch, dict) or
                type(watch.get("schema_version")) is not int or watch["schema_version"] != 1 or
                watch.get("kind") != KIND):
            return None
        cal = _calendar(calendar)
        local = now.astimezone(KST)
        target = date.fromisoformat(watch["session_date"])
        if (preparation_session(now, calendar=cal) if producer else local.date()) != target:
            return None
        reference = reference_session(target, cal)
        stamp = _timestamp(watch["generated_at_utc"])
        if (reference is None or watch["reference_date"] != reference.isoformat() or stamp is None or
                not datetime.combine(reference, READY_AFTER, KST) <= stamp <= now or
                stamp.astimezone(KST) >= datetime.combine(target, time(15, 30), KST)):
            return None
        coverage = watch["coverage"]
        attempted, validated = coverage["attempted"], coverage["validated"]
        rows = watch["candidates"]
        if (type(attempted) is not int or type(validated) is not int or not isinstance(rows, list) or
                not 0 < validated <= attempted <= 10000 or not 1 <= len(rows) <= min(5, validated)):
            return None
        seen = set()
        for row in rows:
            symbol, name = row["symbol"], row["name"]
            score, price = row["score"], row["last_close"]
            if (not isinstance(symbol, str) or len(symbol) != 6 or not symbol.isascii() or
                    not symbol.isdigit() or symbol in seen or not isinstance(name, str) or not name.strip()
                    or type(score) not in (int, float) or not isfinite(score) or not 0 <= score <= 100
                    or type(price) not in (int, float) or not isfinite(price) or price <= 0
                    or row["last_trading_date"] != reference.isoformat() or row["source"] != SOURCE
                    or row["status"] != "WATCH · pre-open technical screen"):
                return None
            seen.add(symbol)
        return watch
    except (AttributeError, ImportError, KeyError, TypeError, ValueError, OverflowError):
        return None


def load_watch(*, get=requests.get, now=None):
    try:
        response = get(URL, timeout=5, headers={"Cache-Control": "no-cache"})
        response.raise_for_status()
        return validate_watch(response.json(), now=now)
    except (requests.RequestException, TypeError, ValueError):
        return None
