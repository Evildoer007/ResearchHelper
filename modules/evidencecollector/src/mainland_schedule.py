"""Published SSE and SZSE schedules for the domestic securities market."""

from datetime import timedelta

from .contracts import timepoint


POLICY = 'mainland_securities_schedule_version'
VERSION = 1

# SSE announcements 2024 no.38 and 2025 no.45, and the matching SZSE notices.
# Ordinary weekends are closed even when they are statutory makeup workdays.
_SCHEDULES = {
    1: {
        2025: ('2024-12-23', (('01-01', '01-01'), ('01-28', '02-04'), ('04-04', '04-06'),
                              ('05-01', '05-05'), ('05-31', '06-02'), ('10-01', '10-08'))),
        2026: ('2025-12-22', (('01-01', '01-03'), ('02-15', '02-23'), ('04-04', '04-06'),
                              ('05-01', '05-05'), ('06-19', '06-21'), ('09-25', '09-27'),
                              ('10-01', '10-07'))),
    },
}
_NOTICES = {
    'SH': {
        2025: 'https://www.sse.com.cn/disclosure/announcement/general/c/c_20241223_10767108.shtml',
        2026: 'https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml',
    },
    'SZ': {
        2025: 'https://www.szse.cn/disclosure/notice/t20241223_611283.html',
        2026: 'https://investor.szse.cn/disclosure/notice/general/t20251222_618087.html',
    },
}


def possible_session_day(task, day):
    """Exclude published closures. A possible day still needs an actual trade."""
    version = task.get(POLICY)
    if type(version) is not int or version not in _SCHEDULES:
        return True
    if day.weekday() >= 5:
        return False
    notice = _SCHEDULES[version].get(day.year)
    if notice is None:
        return True
    published, closures = notice
    if timepoint(task['cutoff']) < timepoint(published):
        return True
    key = day.isoformat()[5:]
    return not any(first <= key <= last for first, last in closures)


def latest_possible_session(task, first, last):
    """Find the latest possible session inside the original observation window."""
    day = last
    while day >= first and not possible_session_day(task, day):
        day -= timedelta(days=1)
    return day if day >= first else None


def scheduled_sessions(task, first, last):
    """Return scheduled cash-market sessions only if the publication covers the window."""
    version = task.get(POLICY)
    schedules = _SCHEDULES.get(version, {}) if type(version) is int else {}
    cutoff = timepoint(task['cutoff'])
    if any(year not in schedules or timepoint(schedules[year][0]) > cutoff
           for year in range(first.year, last.year+1)):
        return None
    return tuple(day for offset in range((last-first).days+1)
                 if possible_session_day(task, day := first+timedelta(days=offset)))


def schedule_notices(code, first, last):
    """Locate the notices covering an already verified pair of sessions."""
    exchange = code.rsplit('.', 1)[-1]
    first_year, last_year = int(first[:4]), int(last[:4])
    if exchange not in _NOTICES or not 0 <= last_year - first_year <= 1:
        return []
    urls = _NOTICES[exchange]
    label = '上交所' if exchange == 'SH' else '深交所'
    return [dict(title=f'{year}年{label}休市安排', url=urls[year])
            for year in range(first_year, last_year+1) if year in urls]
