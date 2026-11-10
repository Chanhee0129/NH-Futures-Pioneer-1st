"""Bounded, offline KRX day-session calendar for daily-close freshness.

2026 public holidays: KASI/KASA 2026 almanac; exchange-only May 1 and
December 31: KRX 2026 holiday notice. Sources and review date are explicit.
This is not a real-time trading-status feed. Unknown years fail closed; new
temporary closures require a reviewed calendar update, never weekday fallback.
"""
from datetime import date, timedelta

CALENDAR_VERSION = "krx-day-2026-reviewed-20261110"
SOURCES = (
    "https://www.kasi.re.kr/kor/post/newsMaterial/32031",
    "https://astro.kasi.re.kr/life/post/calendarData?search_year=2026",
    "https://strn.krx.co.kr/corebbs5/BHPSTRN0401/list",  # 2026 July 17 closure, notice 133
    "https://kind.krx.co.kr/external/dst/notice/11637/"
    "%5B%ED%95%9C%EA%B5%AD%EA%B1%B0%EB%9E%98%EC%86%8C%5D%202026%EB%85%84%20"
    "%EC%98%AC%EB%B9%BC%EB%AF%B8%EA%B3%B5%EC%8B%9C%20%EC%95%88%EB%82%B4.pdf",
)
_CLOSED = frozenset(date.fromisoformat("2026-" + day) for day in (
    "01-01", "02-16", "02-17", "02-18", "03-01", "03-02", "05-01",
    "05-05", "05-24", "05-25", "06-03", "06-06", "07-17", "08-15", "08-17",
    "09-24", "09-25", "09-26", "10-03", "10-05", "10-09", "12-25", "12-31",
))


class StaleDailyData(ValueError):
    """Structurally valid calibration lacks the last completed session."""


def is_session(day: date) -> bool:
    if day.year != 2026:
        raise ValueError("unverified_session_calendar: only reviewed 2026 dates are supported")
    return day.weekday() < 5 and day not in _CLOSED


def previous_completed_session(session: date) -> date:
    if not is_session(session):
        raise ValueError("not_a_trading_session: daily beta cannot be prepared on a closed day")
    day = session - timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return day


def require_latest_close(last: date, session: date) -> dict:
    expected = previous_completed_session(session)
    if last != expected:
        raise StaleDailyData(
            f"missing_latest_completed_session: expected={expected.isoformat()}, actual={last.isoformat()}")
    return {"latest_completed_session": expected.isoformat(),
            "latest_close_freshness_verified": True, "calendar_version": CALENDAR_VERSION}
