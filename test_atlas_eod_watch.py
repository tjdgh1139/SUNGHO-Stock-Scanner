from datetime import datetime
from copy import deepcopy

import pandas as pd
import pytest

from atlas_eod_watch import KST, build_watch, load_watch, preparation_session, validate_watch
from atlas_eod_watch_job import krx_daily_history, publish_watch
from atlas_preopen_published import validate_snapshot


def at(day, hour, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=KST)


def data(day="2026-11-27"):
    return pd.DataFrame({"Close": [100000]*30, "High": [101000]*30,
                         "Low": [99000]*30, "Volume": [100000]*30},
                        index=pd.bdate_range(end=day, periods=30))


UNIVERSE = [("000660", "SK하이닉스", "반도체"), ("009150", "삼성전기", "부품")]


def test_friday_weekend_or_monday_catchup_prepares_monday_without_the_recheck_window():
    for now in (at(27, 18), at(28, 10), at(29, 21), at(30, 5, 17), at(30, 12, 54)):
        assert preparation_session(now).isoformat() == "2026-11-30"
        watch = build_watch(UNIVERSE, lambda _: data(), now=now)
        assert watch["reference_date"] == "2026-11-27"
        assert validate_watch(watch, now=now, producer=True) == watch
        assert validate_watch(watch, now=at(30, 14)) == watch
        assert validate_snapshot(watch, now=at(30, 14)) is None


def test_friday_unsettled_close_and_stale_thursday_refuse_monday():
    assert preparation_session(at(27, 16)) is None
    assert build_watch(UNIVERSE, lambda _: data("2026-11-26"), now=at(28, 7)) is None
    assert build_watch(UNIVERSE, lambda _: data("2026-11-30"), now=at(29, 7)) is None


def test_calendar_holiday_and_source_must_match_previous_actual_session():
    sunday = datetime(2026, 12, 27, 17, tzinfo=KST)
    assert build_watch(UNIVERSE, lambda _: data("2026-12-24"), now=sunday)["reference_date"] == "2026-12-24"
    assert build_watch(UNIVERSE, lambda _: data("2026-12-25"), now=sunday) is None


def test_monday_panel_refuses_premature_weekend_and_later_dates():
    watch = build_watch(UNIVERSE, lambda _: data(), now=at(29, 12))
    assert validate_watch(watch, now=at(29, 14)) is None
    assert validate_watch(watch, now=datetime(2026, 12, 1, 8, tzinfo=KST)) is None


@pytest.mark.parametrize("key,value",[("status","BUY"),("source","KIS live"),
                                      ("source","FinanceDataReader historical EOD · NOT LIVE"),
                                      ("last_trading_date","2026-11-26"),("score",True),
                                      ("last_close",float("nan")),("symbol","０００６６０")])
def test_unsafe_rows_are_refused(key, value):
    watch = build_watch(UNIVERSE, lambda _: data(), now=at(29, 12))
    watch["candidates"][0][key] = value
    assert validate_watch(watch, now=at(30, 8)) is None


def test_no_valid_watch_preserves_existing_file(tmp_path):
    source, output = tmp_path/"universe.csv", tmp_path/"watch.json"
    source.write_text("code,name,sector\n000660,SK,Chip\n", encoding="utf-8")
    output.write_text("existing", encoding="utf-8")
    assert publish_watch(input_path=source, output_path=output,
                         load_history=lambda _: data("2026-11-26"), clock=lambda: at(29, 12)) == 1
    assert output.read_text() == "existing"
    assert publish_watch(input_path=source, output_path=output,
                         load_history=lambda _: data(), clock=lambda: at(29, 12)) == 0
    assert not output.with_suffix(".tmp").exists()


def test_read_adapter_and_timestamp_errors():
    watch = build_watch(UNIVERSE, lambda _: data(), now=at(29, 12))

    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return watch

    assert load_watch(get=lambda *args, **kwargs: Response(), now=at(30, 8)) == watch
    for stamp in (at(27, 17), at(30, 9), at(30, 16)):
        bad = deepcopy(watch)
        bad["generated_at_utc"] = stamp.isoformat()
        assert validate_watch(bad, now=at(30, 8)) is None


def test_job_refuses_provider_fallback_when_explicit_krx_route_errors():
    requests_seen = []
    def provider(symbol, start):
        requests_seen.append((symbol, start))
        raise RuntimeError("KRX venue source unavailable")
    with pytest.raises(RuntimeError, match="KRX venue"):
        krx_daily_history(provider, "000660", "2026-09-01")
    assert requests_seen == [("KRX:000660", "2026-09-01")]
