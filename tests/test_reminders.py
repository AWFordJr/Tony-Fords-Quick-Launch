from datetime import datetime

import pytest

from qlaunch import calc, quickparse
from qlaunch import reminders as R


def dt(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def test_next_occurrence_basic():
    assert R.next_occurrence("2026-12-03 08:00", "none", "2026-12-03 09:00") is None
    assert R.next_occurrence("2026-12-03 08:00", "daily", "2026-12-03 09:00") == dt("2026-12-04 08:00")
    assert R.next_occurrence("2026-12-03 08:00", "daily", "2026-12-03 07:00") == dt("2026-12-03 08:00")
    assert R.next_occurrence("2026-12-03 08:00", "weekly", "2026-12-03 08:00") == dt("2026-12-10 08:00")


def test_missed_repeats_are_skipped_not_flooded():
    # PC was off for 40 days: next one is the next future time, not 40 popups
    assert R.next_occurrence("2026-10-01 08:00", "daily", "2026-11-10 12:00") == dt("2026-11-11 08:00")
    assert R.next_occurrence("2026-01-01 08:00", "weekly", "2026-12-03 09:00") == dt("2026-12-10 08:00")


def test_weekdays_skip_weekend():
    # 2026-12-04 is a Friday
    assert R.next_occurrence("2026-12-04 07:30", "weekdays", "2026-12-04 08:00") == dt("2026-12-07 07:30")


def test_monthly_keeps_the_31st():
    d = R.next_occurrence("2026-01-31 09:00", "monthly", "2026-01-31 10:00", anchor_day=31)
    assert d == dt("2026-02-28 09:00")
    d = R.next_occurrence(d, "monthly", d, anchor_day=31)
    assert d == dt("2026-03-31 09:00")
    assert R.next_occurrence("2026-12-15 09:00", "monthly", "2026-12-20 09:00", 15) == dt("2027-01-15 09:00")


def test_due_now_snooze_and_fire(db):
    rid = db.save_reminder("Call mom", "2026-12-04 15:00", "none")
    rem = db.get_reminder(rid)
    assert R.due_now([rem], "2026-12-04 14:59") == []
    assert [r["id"] for r in R.due_now([rem], "2026-12-04 15:00")] == [rid]
    db.update_reminder_state(rid, **R.snooze(rem, 10, "2026-12-04 15:00"))
    rem = db.get_reminder(rid)
    assert R.due_now([rem], "2026-12-04 15:05") == []
    assert R.due_now([rem], "2026-12-04 15:10") != []
    db.update_reminder_state(rid, **R.after_fired(rem, "2026-12-04 15:10"))
    rem = db.get_reminder(rid)
    assert rem["enabled"] == 0 and rem["snoozed_until"] == "" and R.due_now([rem], "2027-01-01 00:00") == []
    with pytest.raises(ValueError):
        R.snooze(rem, 0, "2026-12-04 15:00")


def test_repeating_fire_moves_to_next(db):
    rid = db.save_reminder("Pills", "2026-12-03 08:00", "daily")
    rem = db.get_reminder(rid)
    db.update_reminder_state(rid, **R.after_fired(rem, "2026-12-03 08:01"))
    rem = db.get_reminder(rid)
    assert rem["due"] == "2026-12-04 08:00" and rem["enabled"] == 1
    db.update_reminder_state(rid, enabled=0)
    assert R.due_now([db.get_reminder(rid)], "2026-12-05 00:00") == []


def test_bad_input_rejected(db):
    with pytest.raises(ValueError):
        db.save_reminder("x", "not a date")
    with pytest.raises(ValueError):
        db.save_reminder("x", "2026-12-04 15:00", "hourly")
    with pytest.raises(ValueError):
        db.save_reminder("  ", "2026-12-04 15:00")


def test_rrule_roundtrip():
    for rep in ("daily", "weekdays", "weekly", "monthly"):
        assert R.from_rrule([R.to_rrule(rep)]) == rep
    assert R.from_rrule(None) == "none"


def test_normalize_times():
    assert R.normalize_times("8am, 20:00 ;1:30 pm, 12am") == ["00:00", "08:00", "13:30", "20:00"]


NOW = datetime(2026, 12, 3, 0, 50)  # a Thursday


@pytest.mark.parametrize("text,title,due,repeat", [
    ("remind me Friday 3pm to call mom", "Call mom", "2026-12-04 15:00", "none"),
    ("pay rent on Jan 1st at 9am", "Pay rent", "2027-01-01 09:00", "none"),
    ("in 20 minutes check the oven", "Check the oven", "2026-12-03 01:10", "none"),
    ("every day at 8am walk the dog", "Walk the dog", "2026-12-03 08:00", "daily"),
    ("tomorrow at noon lunch with Sam", "Lunch with Sam", "2026-12-04 12:00", "none"),
    ("dentist 12/15 2:30pm", "Dentist", "2026-12-15 14:30", "none"),
    ("next thursday water plants", "Water plants", "2026-12-10 09:00", "none"),
])
def test_quickparse(text, title, due, repeat):
    r = quickparse.parse(text, NOW)
    assert (r["title"], r["due"], r["repeat"]) == (title, due, repeat)


def test_quickparse_no_time():
    assert quickparse.parse("hello there", NOW) is None


def test_calculator_is_safe():
    assert calc.evaluate("12*4+3") == 51
    assert calc.evaluate("2^10") == 1024
    assert calc.evaluate("sqrt(16) + 1.5") == 5.5
    assert calc.evaluate("15%") == 0.15
    for bad in ("__import__('os')", "open('x')", "1/0", "9**99999", "a+b"):
        with pytest.raises(ValueError):
            calc.evaluate(bad)
