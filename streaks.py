"""Streak calculation for Fajr Streak.

Rules
-----
* A "Fajr day" is a calendar date in the user's local timezone.
* Every successful daily Fajr attendance increases the streak by one.
* If a day is missed (no submission and the daily deadline has passed),
  the current streak resets to zero.
* The longest streak is the longest run of consecutive attended days.
"""

from datetime import date, timedelta


def compute_streaks(attendance_dates, today, today_missed=False):
    """Compute (current_streak, longest_streak).

    Parameters
    ----------
    attendance_dates : iterable of date or ISO "YYYY-MM-DD" strings
    today : datetime.date  -- the user's local Fajr date
    today_missed : bool    -- True if today's deadline has already passed
                              without a submission
    """
    days = set()
    for d in attendance_dates:
        if isinstance(d, date):
            days.add(d)
        else:
            try:
                days.add(date.fromisoformat(str(d)[:10]))
            except ValueError:
                continue

    # ---- Longest streak: longest consecutive run anywhere in history ----
    longest = 0
    run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if (prev is not None and d - prev == timedelta(days=1)) else 1
        prev = d
        if run > longest:
            longest = run

    # ---- Current streak ----
    if today in days:
        # Today completed: count back from today.
        streak = 1
        d = today - timedelta(days=1)
        while d in days:
            streak += 1
            d -= timedelta(days=1)
    elif today_missed:
        # Today is over and not completed: the streak is broken.
        streak = 0
    elif (today - timedelta(days=1)) in days:
        # Yesterday completed, today still open: streak is still alive.
        streak = 1
        d = today - timedelta(days=2)
        while d in days:
            streak += 1
            d -= timedelta(days=1)
    else:
        streak = 0

    return streak, longest


def compute_missed_dates(
    attendance_dates,
    today,
    today_missed=False,
    joined_local_dt=None,
    deadline_time=None,
    lookback_days=30,
):
    """Return sorted ISO date strings (newest first) where Fajr was missed.

    Only considers dates within the lookback window on or after the user's
    join date; on the join date itself, only counts it if the user joined
    before that day's Fajr deadline.
    """
    attended = set()
    for d in attendance_dates:
        if isinstance(d, date):
            attended.add(d)
        else:
            try:
                attended.add(date.fromisoformat(str(d)[:10]))
            except ValueError:
                continue

    start_date = today - timedelta(days=max(0, lookback_days - 1))
    if joined_local_dt is not None:
        join_date = joined_local_dt.date()
        if deadline_time is not None and joined_local_dt.time() >= deadline_time:
            join_date = join_date + timedelta(days=1)
        if join_date > start_date:
            start_date = join_date
    else:
        # Without a known join timestamp, never backfill phantom missed days before today.
        start_date = today

    end_date = today if today_missed else (today - timedelta(days=1))
    if end_date < start_date:
        return []

    missed = []
    cur = end_date
    while cur >= start_date:
        if cur not in attended:
            missed.append(cur.isoformat())
        cur -= timedelta(days=1)
    return missed
