"""Streak calculation for Fajr Streak.

Rules
-----
* A "Fajr day" is a calendar date in the user's local timezone.
* Every successful daily Fajr attendance increases the streak by one.
* Missing 1 day keeps the current streak on hold (it does not break).
* Missing 2 continuous days (two consecutive missed Fajr deadlines) resets the
  current streak to zero.
* The longest streak is the longest run of attended days without a 2-day miss.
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

    sorted_days = sorted(days)

    # ---- Longest streak: run breaks only after 2+ continuous missed days (gap >= 3 days) ----
    longest = 0
    run = 0
    prev = None
    for d in sorted_days:
        run = run + 1 if (prev is not None and (d - prev).days <= 2) else 1
        prev = d
        if run > longest:
            longest = run

    # ---- Current streak ----
    eligible = [d for d in sorted_days if d <= today]
    if not eligible:
        return 0, longest

    last_day = eligible[-1]
    gap_to_today = (today - last_day).days
    # Streak holds for 1 missed day; breaks only after 2 continuous missed days:
    # - gap == 0: today completed (alive)
    # - gap == 1: yesterday completed -> alive (even if today missed, that's only 1 missed day)
    # - gap == 2: yesterday missed -> alive ONLY while today is not missed yet
    # - gap >= 3: at least 2 continuous missed days -> broken
    if gap_to_today >= 3 or (gap_to_today == 2 and today_missed):
        return 0, longest

    streak = 1
    idx = len(eligible) - 1
    while idx > 0 and (eligible[idx] - eligible[idx - 1]).days <= 2:
        streak += 1
        idx -= 1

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
