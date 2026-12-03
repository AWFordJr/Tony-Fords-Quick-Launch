"""Turns plain words like "remind me Friday 3pm to call mom" into a reminder, with no internet.
The AI helper can do fancier sentences, but this one works offline for the common ones.
The result is always shown to the person to confirm before anything is saved."""
import re
from datetime import datetime, timedelta

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SHORT = {d[:3]: i for i, d in enumerate(DAYS)}
SHORT.update({"tues": 1, "thur": 3, "thurs": 3, "weds": 2})
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                          "august", "september", "october", "november", "december"])}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9

TIME_RE = r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"


def _hm(h, m, ap):
    h, m = int(h), int(m or 0)
    ap = (ap or "").replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or m > 59:
        raise ValueError
    return h, m


def parse(text: str, now: datetime = None):
    """Returns {"title", "due" ("YYYY-MM-DD HH:MM"), "repeat"} or None if no time was found."""
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    s = " " + text.strip().rstrip(".!") + " "
    low = s.lower()
    repeat = "none"
    day = None
    hm = None
    used = []

    def take(span):
        used.append(span)

    m = re.search(r"\bevery\s+(day|weekday|weekdays|week|month|morning|night)\b|\b(daily|weekly|monthly)\b", low)
    if m:
        w = m.group(1) or m.group(2)
        repeat = {"day": "daily", "daily": "daily", "morning": "daily", "night": "daily", "weekday": "weekdays",
                  "weekdays": "weekdays", "week": "weekly", "weekly": "weekly", "month": "monthly",
                  "monthly": "monthly"}[w]
        take(m.span())
        if w == "morning":
            hm = (8, 0)
        if w == "night":
            hm = (21, 0)
    m = re.search(r"\bin\s+(\d+|an?|one)\s+(minute|min|hour|hr|day|week)s?\b", low)
    if m:
        n = 1 if m.group(1) in ("a", "an", "one") else int(m.group(1))
        unit = m.group(2)
        delta = {"minute": timedelta(minutes=n), "min": timedelta(minutes=n), "hour": timedelta(hours=n),
                 "hr": timedelta(hours=n), "day": timedelta(days=n), "week": timedelta(weeks=n)}[unit]
        d = now + delta
        day, hm = d.date(), (d.hour, d.minute)
        take(m.span())
    if day is None:
        m = re.search(r"\b(today|tonight|tomorrow|tmrw)\b", low)
        if m:
            w = m.group(1)
            day = (now + timedelta(days=1)).date() if w in ("tomorrow", "tmrw") else now.date()
            if w == "tonight" and hm is None:
                hm = (20, 0)
            take(m.span())
    if day is None:
        m = re.search(r"\b(?:on\s+|next\s+|this\s+)?(" + "|".join(DAYS + sorted(SHORT, key=len, reverse=True)) + r")\b", low)
        if m:
            w = m.group(1)
            idx = DAYS.index(w) if w in DAYS else SHORT[w]
            ahead = (idx - now.weekday()) % 7
            if "next " in m.group(0) and ahead == 0:
                ahead = 7
            day = (now + timedelta(days=ahead)).date()
            take(m.span())
    if day is None:
        m = re.search(r"\b(?:on\s+)?(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b", low)
        if m:
            mo, dd = MONTHS[m.group(1)], int(m.group(2))
            try:
                d = datetime(now.year, mo, dd)
                if d.date() < now.date():
                    d = datetime(now.year + 1, mo, dd)
                day = d.date()
                take(m.span())
            except ValueError:
                pass
    if day is None:
        m = re.search(r"\b(?:on\s+)?(\d{4})-(\d{2})-(\d{2})\b|\b(?:on\s+)?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", low)
        if m:
            try:
                if m.group(1):
                    day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
                else:
                    y = int(m.group(6)) if m.group(6) else now.year
                    y = y + 2000 if y < 100 else y
                    day = datetime(y, int(m.group(4)), int(m.group(5))).date()
                take(m.span())
            except ValueError:
                pass
    if True:                     # an explicit time always wins over 'every morning'
        m = re.search(r"\b(?:at\s+)(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?=\W)|\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)(?=\W)|\b(?:at\s+)?(\d{1,2}):(\d{2})\b|\b(?:at\s+)?(noon|midnight)\b", low)
        if m:
            try:
                if m.group(1):
                    h = int(m.group(1))
                    ap = m.group(3)
                    if not ap and 1 <= h <= 6:    # "at 3" most likely means 3 pm
                        ap = "pm"
                    hm = _hm(h, m.group(2), ap)
                elif m.group(4):
                    hm = _hm(m.group(4), m.group(5), m.group(6))
                elif m.group(7):
                    hm = _hm(m.group(7), m.group(8), None)
                else:
                    hm = (12, 0) if m.group(9) == "noon" else (0, 0)
                take(m.span())
            except ValueError:
                pass
    if day is None and hm is None:
        return None
    if hm is None:
        hm = (9, 0)
    if day is None:
        day = now.date()
        if (hm[0], hm[1]) <= (now.hour, now.minute):
            day = (now + timedelta(days=1)).date()
    due = datetime(day.year, day.month, day.day, hm[0], hm[1])
    # title = what's left
    chars = list(s)
    for a, b in used:
        for i in range(a, b):
            chars[i] = " "
    rest = re.sub(r"\s+", " ", "".join(chars)).strip()
    rest = re.sub(r"^(please\s+)?(remind\s+me|reminder|remember)\s*(to|that|about)?\s*", "", rest, flags=re.I)
    rest = re.sub(r"^(to|about)\s+", "", rest, flags=re.I)
    rest = re.sub(r"\s+(to|on|at|about)$", "", rest, flags=re.I).strip(" ,.-")
    title = rest[:1].upper() + rest[1:] if rest else "Reminder"
    return {"title": title, "due": due.strftime("%Y-%m-%d %H:%M"), "repeat": repeat}
