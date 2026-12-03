"""Reminder scheduling. Pure functions on plain datetimes, so it's easy to test.

Times are local wall-clock times stored as "YYYY-MM-DD HH:MM".
"""
import calendar
import re
from datetime import datetime, timedelta

FMT = "%Y-%m-%d %H:%M"
REPEAT_LABELS = {"none": "Once", "daily": "Every day", "weekdays": "Weekdays (Mon-Fri)",
                 "weekly": "Every week", "monthly": "Every month"}


def parse_dt(s) -> datetime:
    if isinstance(s, datetime):
        return s.replace(second=0, microsecond=0)
    s = str(s).strip()
    for f in (FMT, "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    raise ValueError(f"I couldn't read the date/time '{s}'. Please use YYYY-MM-DD HH:MM.")


def fmt(d: datetime) -> str:
    return d.strftime(FMT)


def normalize_times(times: str):
    """'8am, 20:00 ,1:30 pm' -> ['08:00', '13:30', '20:00']"""
    out = []
    for part in re.split(r"[,;]+", times or ""):
        p = part.strip().lower().replace(" ", "")
        if not p:
            continue
        m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(am|pm)?", p)
        if not m:
            raise ValueError(f"I couldn't read the time '{part.strip()}'. Try 8:00 or 8am.")
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        if h > 23 or mi > 59:
            raise ValueError(f"'{part.strip()}' isn't a real time.")
        out.append(f"{h:02d}:{mi:02d}")
    return sorted(set(out))


def _add_months(d: datetime, n: int, anchor_day: int) -> datetime:
    y, m = d.year, d.month + n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    day = min(anchor_day or d.day, calendar.monthrange(y, m)[1])
    return d.replace(year=y, month=m, day=day)


def step(d: datetime, repeat: str, anchor_day: int = 0) -> datetime:
    if repeat == "daily":
        return d + timedelta(days=1)
    if repeat == "weekdays":
        d = d + timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d
    if repeat == "weekly":
        return d + timedelta(days=7)
    if repeat == "monthly":
        return _add_months(d, 1, anchor_day)
    raise ValueError("no repeat")


def next_occurrence(due, repeat: str, after, anchor_day: int = 0):
    """First time strictly after `after` for a repeating reminder. None for one-time reminders.
    Missed repeats are skipped (no flood of old popups after the PC was off)."""
    due, after = parse_dt(due), parse_dt(after)
    if repeat == "none":
        return None
    if repeat in ("daily", "weekly") and due <= after:      # jump ahead fast
        days = 1 if repeat == "daily" else 7
        k = (after - due) // timedelta(days=days)
        due = due + timedelta(days=days * k)
    n = 0
    while due <= after:
        due = step(due, repeat, anchor_day)
        n += 1
        if n > 100000:
            raise RuntimeError("runaway repeat")
    return due


def effective_time(rem: dict) -> datetime:
    """When it should pop up next: the snooze time if snoozed, else the due time."""
    if rem.get("snoozed_until"):
        return parse_dt(rem["snoozed_until"])
    return parse_dt(rem["due"])


def due_now(reminders, now, grace_minutes: int = 0):
    """Reminders that should pop up now."""
    now = parse_dt(now) + timedelta(minutes=grace_minutes)
    out = []
    for r in reminders:
        if r.get("deleted") or not r.get("enabled"):
            continue
        if effective_time(r) <= now:
            out.append(r)
    return sorted(out, key=effective_time)


def after_fired(rem: dict, now) -> dict:
    """The state changes to save once a reminder is dismissed ('Done').
    One-time reminders switch off; repeating ones move to their next time."""
    now = parse_dt(now)
    nxt = next_occurrence(rem["due"], rem.get("repeat", "none"), now, rem.get("anchor_day", 0))
    if nxt is None:
        return {"enabled": 0, "snoozed_until": "", "last_fired": fmt(now)}
    return {"due": fmt(nxt), "snoozed_until": "", "last_fired": fmt(now)}


def snooze(rem: dict, minutes: int, now) -> dict:
    if minutes <= 0:
        raise ValueError("Snooze must be at least a minute.")
    return {"snoozed_until": fmt(parse_dt(now) + timedelta(minutes=minutes))}


def describe(rem: dict) -> str:
    return f"{rem['due']}  ·  {REPEAT_LABELS.get(rem.get('repeat', 'none'), rem.get('repeat'))}"


def to_rrule(repeat: str):
    return {"daily": "RRULE:FREQ=DAILY", "weekdays": "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
            "weekly": "RRULE:FREQ=WEEKLY", "monthly": "RRULE:FREQ=MONTHLY"}.get(repeat)


def from_rrule(rules) -> str:
    for r in rules or []:
        r = r.upper()
        if "FREQ=DAILY" in r:
            return "daily"
        if "FREQ=WEEKLY" in r and "BYDAY=MO,TU,WE,TH,FR" in r:
            return "weekdays"
        if "FREQ=WEEKLY" in r:
            return "weekly"
        if "FREQ=MONTHLY" in r:
            return "monthly"
    return "none"
