"""Sync logic against a fake Google backend (no network)."""
import time

import pytest

from qlaunch import gapi, sync
from qlaunch.sync import CONFLICTS_FOLDER, NOTES_FOLDER, DriveBackup, NotesAdapter, RemindersAdapter, TodosAdapter
from tests.fakegoogle import FakeGoogle


@pytest.fixture
def g():
    return FakeGoogle()


def notes_adapter(db, g):
    return NotesAdapter(db, gapi.DriveAPI(g))


def remote_notes(g):
    return {f["appProperties"].get("qlNoteId"): f for f in g.drive_files_in(NOTES_FOLDER)}


# ---------------- notes <-> Drive ----------------
def test_notes_upload_creates_folder_files_and_sync_rows(db, g):
    n1 = db.save_note("Groceries", "milk\neggs")
    n2 = db.save_note("Ideas: big/small?", "x")
    r = sync.run(notes_adapter(db, g), db)
    assert (r.up, r.down, r.error) == (2, 0, "")
    files = remote_notes(g)
    assert set(files) == {n1, n2}
    assert files[n1]["name"] == "Groceries.txt" and files[n1]["_content"] == b"milk\neggs"
    assert files[n2]["name"] == "Ideas big small.txt"            # safe file name
    assert files[n1]["appProperties"]["qlHash"]
    assert set(db.sync_map("notes")) == {n1, n2}
    # nothing changed -> nothing happens
    r = sync.run(notes_adapter(db, g), db)
    assert (r.up, r.down, r.conflicts) == (0, 0, 0)


def test_notes_only_uses_app_folders(db, g):
    db.save_note("a", "b")
    sync.run(notes_adapter(db, g), db)
    folders = [f for f in g.files.values() if f["mimeType"] == gapi.FOLDER]
    assert sorted(f["name"] for f in folders) == sorted([NOTES_FOLDER, CONFLICTS_FOLDER])


def test_local_edit_uploads_remote_edit_downloads(db, g):
    n = db.save_note("Todo", "one")
    sync.run(notes_adapter(db, g), db)
    db.save_note("Todo", "one two", nid=n)
    r = sync.run(notes_adapter(db, g), db)
    assert r.up == 1 and remote_notes(g)[n]["_content"] == b"one two"
    g.drive_edit(remote_notes(g)[n]["id"], "edited on my laptop", name="Todo renamed.txt")
    r = sync.run(notes_adapter(db, g), db)
    assert r.down == 1
    assert db.get_note(n)["body"] == "edited on my laptop" and db.get_note(n)["title"] == "Todo renamed"


def test_new_note_from_other_pc_arrives(db, g):
    other = type(db)(db.path + ".other.db")
    nid = other.save_note("From PC 2", "hello")
    sync.run(notes_adapter(other, g), other)
    r = sync.run(notes_adapter(db, g), db)
    assert r.down == 1 and db.get_note(nid)["body"] == "hello"
    other.close()


def test_conflict_newest_wins_and_loser_kept_as_copy(db, g):
    n = db.save_note("Plan", "v1")
    sync.run(notes_adapter(db, g), db)
    fid = remote_notes(g)[n]["id"]
    db.save_note("Plan", "edited here (older)", nid=n, updated=time.time() - 100)
    g.drive_edit(fid, "edited in Drive (newer)", ahead=50)
    r = sync.run(notes_adapter(db, g), db)
    assert r.conflicts == 1
    assert db.get_note(n)["body"] == "edited in Drive (newer)"          # newest wins
    copies = [x for x in db.notes() if x["conflict"]]
    assert len(copies) == 1 and copies[0]["body"] == "edited here (older)"
    assert "conflict copy" in copies[0]["title"]
    drive_copies = g.drive_files_in(CONFLICTS_FOLDER)
    assert [f["_content"] for f in drive_copies] == [b"edited here (older)"]
    # conflict copies themselves are not synced into the main folder
    r = sync.run(notes_adapter(db, g), db)
    assert (r.up, r.down) == (0, 0) and len(remote_notes(g)) == 1


def test_conflict_local_newer_wins(db, g):
    n = db.save_note("Plan", "v1")
    sync.run(notes_adapter(db, g), db)
    fid = remote_notes(g)[n]["id"]
    g.drive_edit(fid, "drive edit (older)", ahead=1)
    db.save_note("Plan", "local edit (newer)", nid=n, updated=time.time() + 10000)
    r = sync.run(notes_adapter(db, g), db)
    assert r.conflicts == 1
    assert remote_notes(g)[n]["_content"] == b"local edit (newer)"
    assert [x["body"] for x in db.notes() if x["conflict"]] == ["drive edit (older)"]
    assert [f["_content"] for f in g.drive_files_in(CONFLICTS_FOLDER)] == [b"drive edit (older)"]


def test_same_edit_both_sides_is_not_a_conflict(db, g):
    n = db.save_note("A", "1")
    sync.run(notes_adapter(db, g), db)
    db.save_note("A", "same", nid=n)
    g.drive_edit(remote_notes(g)[n]["id"], "same", name="A.txt")
    r = sync.run(notes_adapter(db, g), db)
    assert r.conflicts == 0 and not [x for x in db.notes() if x["conflict"]]


def test_local_delete_goes_to_drive_trash_only(db, g):
    n = db.save_note("Bye", "x")
    sync.run(notes_adapter(db, g), db)
    fid = remote_notes(g)[n]["id"]
    db.delete_note(n)
    r = sync.run(notes_adapter(db, g), db)
    assert r.deleted_remote == 1
    assert fid in g.files and g.files[fid]["trashed"] is True          # trashed, not erased
    assert not any(m == "DELETE" for m, u in g.calls if "drive" in u)


def test_remote_delete_moves_local_to_trash(db, g):
    n = db.save_note("Gone", "x")
    sync.run(notes_adapter(db, g), db)
    g.files[remote_notes(g)[n]["id"]]["trashed"] = True
    r = sync.run(notes_adapter(db, g), db)
    assert r.deleted_local == 1
    assert db.get_note(n)["deleted"] == 1                               # still recoverable locally


def test_remote_delete_but_local_edit_reuploads(db, g):
    n = db.save_note("Keep", "x")
    sync.run(notes_adapter(db, g), db)
    g.files[remote_notes(g)[n]["id"]]["trashed"] = True
    db.save_note("Keep", "edited", nid=n)
    r = sync.run(notes_adapter(db, g), db)
    assert r.up == 1 and db.get_note(n)["deleted"] == 0 and remote_notes(g)[n]["_content"] == b"edited"


def test_offline_queue_keeps_changes(db, g):
    a = notes_adapter(db, g)
    db.save_note("One", "1")
    db.save_note("Two", "2")
    g.offline = True
    r = sync.run(a, db)
    assert r.offline and "waiting" in r.summary()
    assert sync.pending(a, db) == 2
    g.offline = False
    r = sync.run(a, db)
    assert r.up == 2 and sync.pending(a, db) == 0


def test_large_incoming_sync_takes_backup(db, g, monkeypatch):
    monkeypatch.setattr(sync, "LARGE_SYNC", 3)
    other = type(db)(db.path + ".o.db")
    for i in range(4):
        other.save_note(f"n{i}", "x")
    sync.run(notes_adapter(other, g), other)
    r = sync.run(notes_adapter(db, g), db)
    assert r.down == 4 and r.backup and "before-notes-sync" in r.backup
    other.close()


# ---------------- reminders <-> Calendar ----------------
def cal_events(g):
    (cid,) = g.calendars
    return cid, g.events[cid]


def test_reminders_push_to_own_calendar_and_skip_meds(db, g):
    rid = db.save_reminder("Call mom", "2026-12-04 15:00", "none", notes="her cell")
    db.save_reminder("Gym", "2026-12-03 18:00", "weekly")
    db.save_med("Vitamin", times="8am", start_date="2026-12-03")
    r = sync.run(RemindersAdapter(db, gapi.CalendarAPI(g)), db)
    assert r.up == 2 and r.error == ""
    cid, evs = cal_events(g)
    assert g.calendars[cid]["summary"] == sync.CALENDAR_NAME
    titles = sorted(e["summary"] for e in evs.values())
    assert titles == ["Call mom", "Gym"]                        # meds never leave the PC
    ev = next(e for e in evs.values() if e["summary"] == "Gym")
    assert ev["recurrence"] == ["RRULE:FREQ=WEEKLY"] and ev["start"]["timeZone"] == "America/New_York"
    call = next(e for e in evs.values() if e["summary"] == "Call mom")
    assert call["extendedProperties"]["private"]["qlId"] == rid and call["start"]["dateTime"] == "2026-12-04T15:00:00"


def test_firing_a_repeating_reminder_does_not_resync(db, g):
    from qlaunch import reminders as R
    rid = db.save_reminder("Pills", "2026-12-03 08:00", "daily")
    a = RemindersAdapter(db, gapi.CalendarAPI(g))
    sync.run(a, db)
    db.update_reminder_state(rid, **R.after_fired(db.get_reminder(rid), "2026-12-03 08:01"))
    r = sync.run(a, db)
    assert (r.up, r.down) == (0, 0)


def test_calendar_edit_and_new_event_come_down(db, g):
    rid = db.save_reminder("Dentist", "2030-01-10 09:00")
    a = RemindersAdapter(db, gapi.CalendarAPI(g))
    sync.run(a, db)
    cid, evs = cal_events(g)
    eid = next(iter(evs))
    g.cal_edit(cid, eid, summary="Dentist (moved)", start={"dateTime": "2030-01-11T10:30:00-05:00"})
    evs["manual"] = {"id": "manual", "status": "confirmed", "summary": "Made in Google",
                     "start": {"dateTime": "2030-02-01T12:00:00-05:00"}, "etag": '"m"', "updated": "2030-01-01T00:00:00Z"}
    r = sync.run(a, db)
    assert r.down == 2
    got = db.get_reminder(rid)
    assert got["title"] == "Dentist (moved)"
    assert got["due"].endswith(":30")                           # converted to this PC's local time
    assert any(x["title"] == "Made in Google" for x in db.reminders())


def test_calendar_deletes_both_ways(db, g):
    r1 = db.save_reminder("A", "2030-01-10 09:00")
    r2 = db.save_reminder("B", "2030-01-11 09:00")
    a = RemindersAdapter(db, gapi.CalendarAPI(g))
    sync.run(a, db)
    cid, evs = cal_events(g)
    db.delete_reminder(r1)
    e2 = next(e for e in evs.values() if e["summary"] == "B")
    e2["status"] = "cancelled"
    e2["etag"] = '"x"'
    r = sync.run(a, db)
    assert r.deleted_remote == 1 and r.deleted_local == 1
    assert next(e for e in evs.values() if e["summary"] == "A")["status"] == "cancelled"
    assert db.get_reminder(r2)["deleted"] == 1


def test_calendar_recreated_if_user_deleted_it(db, g):
    db.save_reminder("A", "2030-01-10 09:00")
    a = RemindersAdapter(db, gapi.CalendarAPI(g))
    sync.run(a, db)
    g.calendars.clear()
    r = sync.run(RemindersAdapter(db, gapi.CalendarAPI(g)), db)
    assert r.up == 1 and len(g.calendars) == 1


# ---------------- to-dos <-> Tasks ----------------
def test_tasks_two_way(db, g):
    t1 = db.save_todo("Buy milk", due_date="2026-12-05")
    t2 = db.save_todo("Old thing")
    a = TodosAdapter(db, gapi.TasksAPI(g))
    r = sync.run(a, db)
    assert r.up == 2
    (lid,) = g.lists
    assert g.lists[lid]["title"] == sync.TASKLIST_NAME
    tasks = {t["title"]: t for t in g.tasks[lid].values()}
    assert tasks["Buy milk"]["due"] == "2026-12-05T00:00:00.000Z"
    g.task_edit(lid, tasks["Buy milk"]["id"], status="completed")
    db.delete_todo(t2)
    g.tasks[lid]["new"] = {"id": "new", "title": "From phone", "status": "needsAction", "etag": "n",
                           "updated": "2030-01-01T00:00:00Z"}
    r = sync.run(a, db)
    assert r.down == 2 and r.deleted_remote == 1
    assert db.get_todo(t1)["done"] == 1
    assert g.tasks[lid][tasks["Old thing"]["id"]]["deleted"] is True
    assert any(t["title"] == "From phone" for t in db.todos())


# ---------------- whole DB backup ----------------
def test_drive_backup_never_overwrites_and_restores_without_meds(db, g):
    db.save_note("Backed up", "x")
    db.save_med("Private med", times="8am", start_date="2026-12-03")
    b = DriveBackup(db, gapi.DriveAPI(g))
    f1 = b.upload()
    f2 = b.upload()
    assert f1["id"] != f2["id"] and f1["name"] != f2["name"]
    import sqlite3, tempfile, os
    p = os.path.join(tempfile.mkdtemp(), "x.db")
    open(p, "wb").write(g.files[f1["id"]]["_content"])
    con = sqlite3.connect(p)
    assert con.execute("SELECT COUNT(*) FROM meds").fetchone()[0] == 0
    con.close()
    db.save_note("After backup", "y")
    b.restore(f1["id"])
    assert {n["title"] for n in db.notes()} == {"Backed up"}
    assert [m["name"] for m in db.meds()] == ["Private med"]     # this PC's meds are kept
