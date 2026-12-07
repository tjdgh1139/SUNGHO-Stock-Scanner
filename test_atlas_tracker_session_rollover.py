from contextlib import nullcontext
from datetime import datetime, timezone
import importlib
from types import SimpleNamespace
import sys

import pytest


AFTER_OPEN = datetime(2026, 12, 7, 0, 0, 20, tzinfo=timezone.utc)


def frozen(session, name, timestamp="2026-12-06T22:55:00+00:00", market="KR"):
    return {
        "market": market, "session_date": session, "frozen_at_utc": timestamp,
        "candidates": [{"symbol": "298040", "name": name, "score": 80,
                        "entry_low": None, "entry_high": None, "stop": None, "target": None}],
    }


@pytest.fixture
def run_panel(monkeypatch):
    def run(state, automatic, now=AFTER_OPEN):
        rendered, messages, quote_calls = [], [], []
        st = SimpleNamespace(
            session_state=state, cache_data=lambda **opts: lambda f: f,
            fragment=lambda **opts: lambda f: f, expander=lambda *args, **opts: nullcontext(),
            markdown=lambda *_: None, caption=lambda *_: None, write=lambda *_: None,
            warning=lambda *_: None, info=messages.append,
            dataframe=lambda frame, **opts: rendered.extend(frame["종목"]),
        )
        monkeypatch.setitem(sys.modules, "streamlit", st)
        sys.modules.pop("atlas_preopen_tracker_panel", None)
        try:
            panel = importlib.import_module("atlas_preopen_tracker_panel")
            monkeypatch.setattr(panel, "load_published", lambda: automatic)
            monkeypatch.setattr(panel, "datetime", type("Clock", (datetime,), {
                "now": classmethod(lambda cls, tz=None: now.astimezone(tz))
            }))
            tape = SimpleNamespace(snapshots=lambda: ({}, False, None))
            panel.render_preopen_tracker(
                lambda code, **opts: quote_calls.append(code), lambda *_: None,
                {}, lambda: tape, lambda: False, lambda: False, lambda *_: None,
            )
            return rendered, messages, quote_calls
        finally:
            sys.modules.pop("atlas_preopen_tracker_panel", None)
    return run


def test_clean_tab_only_displays_empty_state(run_panel):
    shown, info, calls = run_panel({}, None)
    assert shown == calls == []
    assert len(info) == 2


def test_reused_tab_does_not_render_old_track_or_minute_rows(run_panel):
    state = {
        "atlas_frozen_KR": frozen("20261204", "old", "2026-12-03T22:55:00+00:00"),
        "atlas_preopen_source_KR": "automatic",
        "atlas_minute_KR_20261204": {1: {"rows": [{"name": "old minute", "price": 100,
            "entry_low": None, "entry_high": None, "stop": None, "target": None,
            "status": "WAIT", "quote_age": 1}]}},
    }
    shown, info, calls = run_panel(state, None)
    assert shown == calls == []
    assert len(info) == 2
    assert "atlas_minute_KR_20261204" in state


def test_reused_tab_hides_prior_candidate_even_without_cached_rows(run_panel):
    state = {"atlas_frozen_KR": frozen("20261204", "old")}
    shown, _, calls = run_panel(state, None)
    assert shown == calls == []


def test_valid_snapshot_restores_panel(run_panel):
    state = {"atlas_frozen_KR": frozen("20261204", "old")}
    shown, _, _ = run_panel(state, frozen("20261207", "new automatic"))
    assert set(shown) == {"new automatic"}
    assert state["atlas_preopen_source_KR"] == "automatic"


@pytest.mark.parametrize("automatic_date", ["20261207", "20261204"])
def test_manual_same_session_beats_automatic_even_at_cache_rollover(run_panel, automatic_date):
    state = {"atlas_frozen_KR": frozen("20261207", "manual"),
             "atlas_preopen_source_KR": "manual"}
    shown, _, _ = run_panel(state, frozen(automatic_date, "cached automatic"))
    assert set(shown) == {"manual"}
    assert state["atlas_preopen_source_KR"] == "manual"


def test_us_uses_new_york_session_date_not_utc_date(run_panel):
    state = {"atlas_frozen_US": frozen("20261206", "US manual", market="US")}
    shown, _, _ = run_panel(state, None)
    assert shown == ["US manual"]
