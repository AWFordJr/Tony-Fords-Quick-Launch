import json
import os
import sqlite3
import time

import pytest

from qlaunch import db as dbmod
from qlaunch.paths import backups_dir


def test_fresh_db_has_schema_and_starter_categories(db):
    assert db.version() == len(dbmod.MIGRATIONS)
    assert [c["name"] for c in db.categories()][:2] == ["Favorites sites", "Programs"]
    assert os.path.basename(db.path) == "quicklaunch.db"


def test_items_crud_reorder_search_favorites(db):
    cat = db.add_category("Work")
    a = db.add_item("link", "Forum", "example.com", cat)
    b = db.add_item("folder", "Docs", r"C:\Docs", cat)
    c = db.add_item("snippet", "Address", "123 Main St", cat)
    assert [i["id"] for i in db.items(cat)] == [a, b, c]
    db.move_item(c, -2)
    assert [i["id"] for i in db.items(cat)] == [c, a, b]
    db.toggle_favorite(b)
    assert [i["id"] for i in db.items(favorites_only=True)] == [b]
    assert [i["title"] for i in db.items(search="main")] == ["Address"]
    db.update_item(a, title="My Forum")
    assert db.get_item(a)["title"] == "My Forum"
    db.delete_item(a)
    assert db.get_item(a) is None
    with pytest.raises(ValueError):
        db.add_item("virus", "x")
    with pytest.raises(ValueError):
        db.add_item("link", "   ")


def test_delete_category_keeps_items(db):
    cat = db.add_category("Temp")
    i = db.add_item("link", "Keep me", "x.com", cat)
    db.delete_category(cat)
    assert db.get_item(i)["category_id"] is None


def test_notes_soft_delete_and_restore(db):
    n = db.save_note("Shopping", "milk\neggs")
    db.delete_note(n)
    assert db.notes() == []
    assert db.notes(include_deleted=True)[0]["deleted"] == 1
    db.restore_note(n)
    assert db.notes()[0]["title"] == "Shopping"


def test_med_creates_daily_reminders_and_stays_out_of_snapshot(db, tmp_path):
    m = db.save_med("Vitamin D", "1 pill", "8am, 20:00", start_date="2026-12-03")
    rems = [r for r in db.reminders() if r["med_id"] == m]
    assert sorted(r["due"] for r in rems) == ["2026-12-03 08:00", "2026-12-03 20:00"]
    assert all(r["repeat"] == "daily" for r in rems)
    db.save_med("Vitamin D", "1 pill", "9am", mid=m, start_date="2026-12-03")
    assert [r["due"] for r in db.reminders() if r["med_id"] == m] == ["2026-12-03 09:00"]
    db.log_med(m, "taken")
    db.set("secret.gemini_key", "plain:abc")
    snap = db.snapshot_without_meds(str(tmp_path / "snap.db"))
    con = sqlite3.connect(snap)
    assert con.execute("SELECT COUNT(*) FROM meds").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM med_log").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM reminders WHERE med_id!=''").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'secret.%'").fetchone()[0] == 0
    con.close()
    with pytest.raises(ValueError):
        db.save_med("X", times="25:00")


def test_backups_never_overwrite_and_roll_only_auto(db, monkeypatch):
    monkeypatch.setattr(dbmod, "AUTO_BACKUPS_KEPT", 3)
    manual = db.backup("manual", auto=False)
    paths = [db.backup("x") for _ in range(6)]
    assert len(set(paths)) == 6                      # same second -> -2, -3 ... never overwritten
    left = os.listdir(backups_dir())
    assert os.path.basename(manual) in left           # manual backups are never rolled away
    assert len([f for f in left if "-auto-" in f]) == 3


def test_migration_backs_up_existing_data_first(db):
    db.save_note("Before", "data")
    extra = dbmod.MIGRATIONS + [["ALTER TABLE notes ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0"]]
    db.migrate(extra)
    assert db.version() == len(extra)
    bk = [f for f in os.listdir(backups_dir()) if "before-migration" in f]
    assert len(bk) == 1
    con = sqlite3.connect(os.path.join(backups_dir(), bk[0]))
    assert con.execute("SELECT title FROM notes").fetchone()[0] == "Before"
    con.close()


def test_export_import_roundtrip_merges_and_backs_up(db, tmp_path):
    cat = db.add_category("Games")
    db.add_item("link", "Site", "a.com", cat, favorite=True)
    n = db.save_note("N1", "body")
    db.save_reminder("Call", "2026-12-04 15:00")
    db.save_todo("Buy milk")
    db.save_med("Med", times="8am", start_date="2026-12-03")
    p = db.export_json(str(tmp_path / "export.json"))
    data = json.load(open(p, encoding="utf-8"))
    assert data["app"] == "Tony Ford's Quick Launch" and len(data["meds"]) == 1
    no_meds = json.load(open(db.export_json(str(tmp_path / "e2.json"), include_meds=False), encoding="utf-8"))
    assert "meds" not in no_meds and all(not r["med_id"] for r in no_meds["reminders"])

    from qlaunch.db import DB
    other = DB(str(tmp_path / "other.db"))
    counts = other.import_json(p)
    assert counts["items"] == 1 and counts["notes"] == 1 and counts["todos"] == 1 and counts["meds"] == 1
    assert other.get_note(n)["body"] == "body"
    assert any(c["name"] == "Games" for c in other.categories())
    # importing twice doesn't duplicate, and newer local edits win
    other.save_note("N1", "edited later", nid=n, updated=time.time() + 100)
    counts = other.import_json(p)
    assert counts["items"] == 0 and other.get_note(n)["body"] == "edited later"
    other.close()
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    with pytest.raises(ValueError):
        db.import_json(str(bad))


def test_restore_keeps_this_pcs_meds(db, tmp_path):
    db.save_note("Old", "x")
    snap = db.snapshot_without_meds(str(tmp_path / "s.db"))
    db.save_note("New", "y")
    db.save_med("Keep", times="8am", start_date="2026-12-03")
    db.restore_from(snap)
    titles = {n["title"] for n in db.notes()}
    assert titles == {"Old"}
    assert [m["name"] for m in db.meds()] == ["Keep"]
    assert any(r["med_id"] for r in db.reminders())
    assert any("before-restore" in f for f in os.listdir(backups_dir()))
