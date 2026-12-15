"""Fail-closed official-style exchange session check for scheduled KRX preopen.

Uses the maintained XKRX exchange calendar, including market holidays.
A missing calendar never means the market is open.
"""
from datetime import date


def krx_session(day,*,calendar=None):
    if not isinstance(day,date):
        return False
    try:
        if calendar is None:
            import exchange_calendars
            calendar=exchange_calendars.get_calendar("XKRX")
        return bool(calendar.is_session(day.isoformat()))
    except (ImportError,ValueError,TypeError,KeyError,OverflowError):
        return False


def previous_krx_session(day, *, calendar=None):
    """Return the last actual XKRX session, or None if the calendar cannot verify it."""
    if not isinstance(day, date):
        return None
    try:
        if calendar is None:
            import exchange_calendars
            calendar = exchange_calendars.get_calendar("XKRX")
        if not calendar.is_session(day.isoformat()):
            return None
        label = calendar.previous_session(day.isoformat())
        prior = label.date() if hasattr(label, "date") else label
        return prior if isinstance(prior, date) and prior < day else None
    except (ImportError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
        return None
