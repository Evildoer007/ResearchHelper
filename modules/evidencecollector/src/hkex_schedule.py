"""Publication-dated HKEX securities market hours and scheduled closures."""

from datetime import date, datetime, time, timedelta, timezone

from .contracts import timepoint


POLICY = 'hkex_securities_schedule_version'
VERSION = 1
HONG_KONG_TIME = timezone(timedelta(hours=8))
REGULAR_CLOSE = time(16, 10)
HALF_DAY_CLOSE = time(12, 10)

# SEHK circulars CT/063/24, CT/075/25 and CT/077/26, securities market only.
# Keep each retained edition reproducible when adding another policy version.
_SCHEDULES = {
    1: {
        2025: ('2024-05-17',
               frozenset(('01-01', '01-29', '01-30', '01-31', '04-04', '04-18', '04-21',
                          '05-01', '05-05', '07-01', '10-01', '10-07', '10-29', '12-25', '12-26')),
               frozenset(('01-28', '12-24', '12-31'))),
        2026: ('2025-06-02',
               frozenset(('01-01', '02-17', '02-18', '02-19', '04-03', '04-06', '04-07',
                          '05-01', '05-25', '06-19', '07-01', '10-01', '10-19', '12-25')),
               frozenset(('02-16', '12-24', '12-31'))),
        2027: ('2026-06-01',
               frozenset(('01-01', '02-08', '02-09', '03-26', '03-29', '04-05', '05-13',
                          '06-09', '07-01', '09-16', '10-01', '10-08', '12-27')),
               frozenset(('02-05', '12-24', '12-31')))
    }
}
_NOTICE_ROOT = ('https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/'
                'Participant-and-Members-Circulars/SEHK/')
_NOTICES = {
    2025: '2024/cc_SEHK_CT_063_2024.pdf',
    2026: '2025/cc_SEHK_CT_075_2025.pdf',
    2027: '2026/cc_SEHK_CT_077_2026.pdf',
}


def enabled(task):
    version = task.get(POLICY)
    return type(version) is int and version in _SCHEDULES


def session_close(task, day):
    """Return the auction end for an eligible day, or None on a scheduled closure."""
    if not isinstance(day, date):
        day = date.fromisoformat(day)
    close = REGULAR_CLOSE
    if enabled(task):
        if day.weekday() >= 5:
            return None
        rules = _SCHEDULES[task[POLICY]].get(day.year)
        if rules:
            released, holidays, half_days = rules
            if timepoint(released) <= timepoint(task['cutoff']):
                key = day.isoformat()[5:]
                if key in holidays:
                    return None
                if key in half_days:
                    close = HALF_DAY_CLOSE
    return datetime.combine(day, close, HONG_KONG_TIME)


def latest_completed_day(task, *, delay_minutes=0):
    """Move past known closures and any still-open auction; the quote proves trading."""
    cutoff = timepoint(task['cutoff']).astimezone(HONG_KONG_TIME)
    day = cutoff.date()
    delay = timedelta(minutes=delay_minutes)
    while True:
        close = session_close(task, day)
        if close is not None and close + delay <= cutoff:
            return day
        day -= timedelta(days=1)


def scheduled_sessions(task, first, last):
    """Use a published annual schedule only where that edition covers the full window."""
    if not enabled(task):
        return None
    schedules = _SCHEDULES[task[POLICY]]
    cutoff = timepoint(task['cutoff'])
    for year in range(first.year, last.year+1):
        if year not in schedules or timepoint(schedules[year][0]) > cutoff:
            return None
    days = (first + timedelta(days=offset) for offset in range((last-first).days+1))
    return tuple(day for day in days if (close := session_close(task, day)) is not None and close <= cutoff)


def schedule_notices(first, last):
    first_year, last_year = int(first[:4]), int(last[:4])
    if not 0 <= last_year - first_year <= 1:
        return []
    return [dict(title=f'{year}年港交所证券市场休市安排', url=_NOTICE_ROOT+_NOTICES[year])
            for year in range(first_year, last_year+1) if year in _NOTICES]
