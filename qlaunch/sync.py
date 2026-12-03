"""Two-way sync between the local SQLite database and the person's own Google account.

SQLite is always the source of truth for the app. Sync only runs for features the person switched on.

How it decides (per record, using the sync_map table of last-synced signatures):
  - changed only here          -> upload
  - changed only in Google     -> download
  - changed in both places     -> newest wins; for notes the losing version is kept as a
                                  conflict copy, both locally and in Drive's "Conflicts" folder
  - deleted here               -> deleted in Google (Drive: moved to trash only, never erased)
  - deleted in Google          -> moved to the app's trash here (unless it was edited here since)
  - offline                    -> nothing is lost: the changes stay waiting and go up next time
Meds and med reminders never sync: they stay on this PC.
"""
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import net
from .db import content_hash
from .reminders import fmt, from_rrule, next_occurrence, parse_dt, to_rrule

LARGE_SYNC = 25      # take a DB backup first when this many records will change locally
NOTES_FOLDER = "Quick Launch Notes"
CONFLICTS_FOLDER = "Conflicts"
BACKUP_FOLDER = "Quick Launch Backups"
CALENDAR_NAME = "Quick Launch Reminders"
TASKLIST_NAME = "Quick Launch"


@dataclass
class Local:
    id: str
    sig: str
    updated: float
    deleted: bool
    data: dict


@dataclass
class Remote:
    rid: str
    sig: str
    updated: float
    local_id: str
    deleted: bool
    data: dict


@dataclass
class Result:
    kind: str
    up: int = 0
    down: int = 0
    deleted_remote: int = 0
    deleted_local: int = 0
    conflicts: int = 0
    backup: str = ""
    offline: bool = False
    error: str = ""
    notes: list = field(default_factory=list)

    def summary(self):
        if self.offline:
            return f"{self.kind}: offline, changes are waiting and will sync later"
        if self.error:
            return f"{self.kind}: {self.error}"
        return (f"{self.kind}: {self.up} up, {self.down} down, {self.deleted_remote + self.deleted_local} removed"
                + (f", {self.conflicts} conflict(s) kept as copies" if self.conflicts else ""))


def rfc3339_to_epoch(s):
    if not s:
        return 0.0
    s = s.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return 0.0


def safe_filename(title):
    t = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title or "")
    t = re.sub(r"\s+", " ", t).strip(" .") or "Untitled"
    return t[:80]


# ------------------------------------------------------------------ engine
def run(adapter, db, now=None):
    """One sync pass for one kind. Returns a Result. Never raises for offline."""
    res = Result(adapter.kind)
    try:
        adapter.prepare()
        remotes = adapter.remote_records()
        maps = db.sync_map(adapter.kind)
        locals_ = adapter.local_records()
        by_local = {r.local_id: r for r in remotes.values() if r.local_id and not r.deleted}
        remote_to_local = {m["remote_id"]: lid for lid, m in maps.items()}

        # big incoming change? back up first
        incoming = sum(1 for r in remotes.values()
                       if not r.deleted and (r.rid not in remote_to_local or
                                             maps[remote_to_local[r.rid]]["remote_sig"] != r.sig))
        if incoming >= LARGE_SYNC:
            res.backup = db.backup(f"before-{adapter.kind}-sync")

        seen = set()
        for L in locals_:
            seen.add(L.id)
            M = maps.get(L.id)
            R = remotes.get(M["remote_id"]) if M else by_local.get(L.id)
            if L.deleted:
                if R and not R.deleted:
                    adapter.push_delete(R)
                    res.deleted_remote += 1
                if M:
                    db.drop_sync(adapter.kind, L.id)
                continue
            if R is None or R.deleted:
                if M and L.sig == M["local_sig"]:
                    adapter.delete_local(L.id)              # gone in Google, untouched here
                    db.drop_sync(adapter.kind, L.id)
                    res.deleted_local += 1
                    continue
                rid, rsig = adapter.push_create(L)
                db.set_sync(adapter.kind, L.id, rid, L.sig, rsig)
                res.up += 1
                continue
            if M and M["remote_id"] == R.rid:
                lc, rc = L.sig != M["local_sig"], R.sig != M["remote_sig"]
            else:
                lc = rc = True                              # linked but never mapped: compare content
            if not lc and not rc:
                continue
            if lc and not rc:
                rsig = adapter.push_update(R, L)
                db.set_sync(adapter.kind, L.id, R.rid, L.sig, rsig)
                res.up += 1
            elif rc and not lc:
                adapter.apply_remote(R, L.id)
                db.set_sync(adapter.kind, L.id, R.rid, adapter.local_sig(L.id), R.sig)
                res.down += 1
            else:
                if adapter.same_content(L, R):
                    db.set_sync(adapter.kind, L.id, R.rid, L.sig, R.sig)
                    continue
                res.conflicts += 1
                if L.updated >= R.updated:                  # newest wins: this PC
                    adapter.on_conflict("remote", L, R)
                    rsig = adapter.push_update(R, L)
                    db.set_sync(adapter.kind, L.id, R.rid, adapter.local_sig(L.id), rsig)
                    res.up += 1
                else:                                       # newest wins: Google
                    adapter.on_conflict("local", L, R)
                    adapter.apply_remote(R, L.id)
                    db.set_sync(adapter.kind, L.id, R.rid, adapter.local_sig(L.id), R.sig)
                    res.down += 1

        for R in remotes.values():
            if R.deleted:
                continue
            lid = remote_to_local.get(R.rid) or (R.local_id if R.local_id in seen else None)
            if lid and lid in seen:
                continue
            if lid and lid in maps:                         # mapped, but the local row is gone for good
                adapter.push_delete(R)
                db.drop_sync(adapter.kind, lid)
                res.deleted_remote += 1
                continue
            new_lid = adapter.apply_remote(R, None)
            db.set_sync(adapter.kind, new_lid, R.rid, adapter.local_sig(new_lid), R.sig)
            res.down += 1
        db.set(f"sync.{adapter.kind}.last", time.strftime("%Y-%m-%d %H:%M:%S"))
        db.log_sync(adapter.kind, res.summary())
    except net.Offline:
        res.offline = True
        db.log_sync(adapter.kind, res.summary())
    except Exception as e:                                  # keep going for the other kinds
        res.error = str(e) or e.__class__.__name__
        db.log_sync(adapter.kind, "error: " + res.error)
    return res


def pending(adapter, db):
    """How many local changes are waiting to go up (the offline queue)."""
    maps = db.sync_map(adapter.kind)
    n = 0
    for L in adapter.local_records():
        M = maps.get(L.id)
        if L.deleted:
            n += 1 if M else 0
        elif not M or M["local_sig"] != L.sig:
            n += 1
    return n


class Adapter:
    kind = "?"

    def prepare(self):
        pass

    def same_content(self, L, R):
        return False

    def on_conflict(self, loser, L, R):
        pass


# ------------------------------------------------------------------ notes <-> Drive
class NotesAdapter(Adapter):
    """One plain-text file per note in "Quick Launch Notes". The file name is the title, the text is the body.
    appProperties carry the note id and a hash. Conflict copies go to "Quick Launch Notes/Conflicts"."""
    kind = "notes"

    def __init__(self, db, drive):
        self.db, self.drive = db, drive
        self.folder = self.conflicts = None

    def prepare(self):
        self.folder = self.drive.ensure_folder(NOTES_FOLDER)
        self.conflicts = self.drive.ensure_folder(CONFLICTS_FOLDER, self.folder)

    @staticmethod
    def sig_of(n):
        return content_hash(n["title"], n["body"])

    def local_records(self):
        return [Local(n["id"], self.sig_of(n), n["updated"], bool(n["deleted"]), n)
                for n in self.db.notes(include_deleted=True) if not n["conflict"]]

    def local_sig(self, lid):
        return self.sig_of(self.db.get_note(lid))

    def remote_records(self):
        out = {}
        for f in self.drive.list_files(self.folder):
            if f.get("mimeType", "text/plain") != "text/plain":
                continue
            props = f.get("appProperties") or {}
            out[f["id"]] = Remote(f["id"], f"{f.get('md5Checksum', '')}|{f['name']}",
                                  rfc3339_to_epoch(f.get("modifiedTime")), props.get("qlNoteId", ""),
                                  bool(f.get("trashed")), f)
        return out

    def _file(self, n):
        return (safe_filename(n["title"]) + ".txt", n["body"].encode("utf-8"),
                {"qlNoteId": n["id"], "qlHash": self.sig_of(n)})

    def push_create(self, L):
        name, data, props = self._file(L.data)
        f = self.drive.create_file(self.folder, name, data, "text/plain", props)
        return f["id"], f"{f.get('md5Checksum', '')}|{f['name']}"

    def push_update(self, R, L):
        n = self.db.get_note(L.id)
        name, data, props = self._file(n)
        f = self.drive.update_file(R.rid, name, data, "text/plain", props)
        return f"{f.get('md5Checksum', '')}|{f['name']}"

    def push_delete(self, R):
        self.drive.trash(R.rid)

    def _remote_note(self, R):
        body = self.drive.download(R.rid).decode("utf-8", errors="replace").replace("\r\n", "\n")
        title = R.data["name"][:-4] if R.data["name"].lower().endswith(".txt") else R.data["name"]
        return title, body

    def apply_remote(self, R, lid):
        title, body = self._remote_note(R)
        return self.db.save_note(title, body, nid=lid or R.local_id or None, updated=R.updated or time.time())

    def delete_local(self, lid):
        self.db.delete_note(lid)

    def same_content(self, L, R):
        title, body = self._remote_note(R)
        return content_hash(title, body) == L.sig

    def on_conflict(self, loser, L, R):
        stamp = time.strftime("%Y-%m-%d %H%M")
        if loser == "local":
            title, body = L.data["title"], L.data["body"]
        else:
            title, body = self._remote_note(R)
        ctitle = f"{title or 'Untitled'} (conflict copy {stamp})"
        self.db.save_note(ctitle, body, conflict=True)
        self.drive.create_file(self.conflicts, safe_filename(ctitle) + ".txt", body.encode("utf-8"), "text/plain",
                               {"qlConflictOf": L.id})


# ------------------------------------------------------------------ reminders <-> Calendar
class RemindersAdapter(Adapter):
    """Reminders <-> events on a separate "Quick Launch Reminders" calendar this app creates.
    (Scope calendar.app.created: the app can't see or touch the person's other calendars.)"""
    kind = "calendar"

    def __init__(self, db, cal, tz_offset_name=None):
        self.db, self.cal = db, cal
        self.cal_id = None
        self.tz = None

    def prepare(self):
        cid = self.db.get("sync.calendar.id")
        info = self.cal.get_calendar(cid) if cid else None
        if not info:
            info = self.cal.create_calendar(CALENDAR_NAME)
            self.db.set("sync.calendar.id", info["id"])
            self.db.clear_sync(self.kind)       # new calendar: everything goes up again
        self.cal_id = info["id"]
        self.tz = info.get("timeZone") or "UTC"

    @staticmethod
    def rule_key(r):
        """What counts as a change. For repeating reminders only the pattern matters, so moving on to
        the next day after a reminder fires isn't treated as an edit."""
        d = parse_dt(r["due"])
        rep = r["repeat"]
        when = {"none": r["due"], "daily": d.strftime("%H:%M"), "weekdays": d.strftime("%H:%M"),
                "weekly": d.strftime("%a %H:%M"), "monthly": f"{r.get('anchor_day') or d.day} {d.strftime('%H:%M')}"}[rep]
        return content_hash(r["title"], r["notes"], rep, when)

    def local_records(self):
        return [Local(r["id"], self.rule_key(r), r["updated"], bool(r["deleted"]), r)
                for r in self.db.reminders(include_deleted=True, include_meds=False)]

    def local_sig(self, lid):
        return self.rule_key(self.db.get_reminder(lid))

    def remote_records(self):
        out = {}
        for e in self.cal.list_events(self.cal_id):
            if e.get("recurringEventId"):
                continue                                    # single changed instances: ignore
            props = ((e.get("extendedProperties") or {}).get("private") or {})
            out[e["id"]] = Remote(e["id"], e.get("etag", ""), rfc3339_to_epoch(e.get("updated")),
                                  props.get("qlId", ""), e.get("status") == "cancelled", e)
        return out

    def _event(self, r):
        d = parse_dt(r["due"])
        ev = {"summary": r["title"], "description": r["notes"],
              "start": {"dateTime": d.strftime("%Y-%m-%dT%H:%M:00"), "timeZone": self.tz},
              "end": {"dateTime": (d + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:00"), "timeZone": self.tz},
              "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 0}]},
              "extendedProperties": {"private": {"qlId": r["id"]}}}
        rule = to_rrule(r["repeat"])
        ev["recurrence"] = [rule] if rule else []
        return ev

    def push_create(self, L):
        e = self.cal.insert_event(self.cal_id, self._event(L.data))
        return e["id"], e.get("etag", "")

    def push_update(self, R, L):
        e = self.cal.patch_event(self.cal_id, R.rid, self._event(self.db.get_reminder(L.id)))
        return e.get("etag", "")

    def push_delete(self, R):
        self.cal.delete_event(self.cal_id, R.rid)

    def apply_remote(self, R, lid):
        e = R.data
        st = e.get("start") or {}
        if st.get("dateTime"):
            d = datetime.fromisoformat(st["dateTime"].replace("Z", "+00:00"))
            if d.tzinfo:
                d = d.astimezone().replace(tzinfo=None)     # to this PC's local time
        else:
            d = datetime.fromisoformat(st.get("date", "2000-01-01")).replace(hour=9)
        d = d.replace(second=0, microsecond=0)
        repeat = from_rrule(e.get("recurrence"))
        now = datetime.now().replace(second=0, microsecond=0)
        due = d
        if repeat != "none" and d <= now:                  # a repeating event: jump to its next time
            due = next_occurrence(d, repeat, now, d.day)
        existing = self.db.get_reminder(lid) if lid else None
        if repeat != "none" or due > now:
            enabled = True
        else:                                               # a past one-time event: don't pop up again
            enabled = bool(existing and existing["enabled"]) and not (existing and existing["last_fired"])
        return self.db.save_reminder(e.get("summary") or "Reminder", fmt(due), repeat, e.get("description") or "",
                                     rid=lid or R.local_id or None, enabled=enabled,
                                     updated=R.updated or time.time(), anchor_day=d.day)

    def delete_local(self, lid):
        self.db.delete_reminder(lid)


# ------------------------------------------------------------------ to-dos <-> Tasks
class TodosAdapter(Adapter):
    kind = "tasks"

    def __init__(self, db, tasks):
        self.db, self.tasks = db, tasks
        self.list_id = None

    def prepare(self):
        known = self.db.get("sync.tasks.list")
        lid = self.tasks.ensure_list(TASKLIST_NAME, known)
        if lid != known:
            self.db.set("sync.tasks.list", lid)
            self.db.clear_sync(self.kind)
        self.list_id = lid

    @staticmethod
    def sig_of(t):
        return content_hash(t["title"], t["notes"], t["due_date"], int(t["done"]))

    def local_records(self):
        return [Local(t["id"], self.sig_of(t), t["updated"], bool(t["deleted"]), t)
                for t in self.db.todos(include_deleted=True)]

    def local_sig(self, lid):
        return self.sig_of(self.db.get_todo(lid))

    def remote_records(self):
        return {t["id"]: Remote(t["id"], t.get("etag", ""), rfc3339_to_epoch(t.get("updated")), "",
                                bool(t.get("deleted")), t)
                for t in self.tasks.list_tasks(self.list_id)}

    @staticmethod
    def _task(t):
        body = {"title": t["title"], "notes": t["notes"], "status": "completed" if t["done"] else "needsAction"}
        body["due"] = f"{t['due_date']}T00:00:00.000Z" if t["due_date"] else None
        if not t["done"]:
            body["completed"] = None
        return body

    def push_create(self, L):
        r = self.tasks.insert(self.list_id, self._task(L.data))
        return r["id"], r.get("etag", "")

    def push_update(self, R, L):
        return self.tasks.patch(self.list_id, R.rid, self._task(self.db.get_todo(L.id))).get("etag", "")

    def push_delete(self, R):
        self.tasks.delete(self.list_id, R.rid)

    def apply_remote(self, R, lid):
        t = R.data
        return self.db.save_todo(t.get("title") or "To-do", t.get("notes") or "", (t.get("due") or "")[:10],
                                 t.get("status") == "completed", tid=lid, updated=R.updated or time.time())

    def delete_local(self, lid):
        self.db.delete_todo(lid)


# ------------------------------------------------------------------ whole-DB backup to Drive
class DriveBackup:
    """Uploads a copy of the database (settings included; meds, secrets and sign-in removed) to
    "Quick Launch Backups" in Drive. Every backup is a new file; old ones are never overwritten."""

    def __init__(self, db, drive):
        self.db, self.drive = db, drive

    def folder(self):
        return self.drive.ensure_folder(BACKUP_FOLDER)

    def upload(self):
        fd, tmp = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(tmp)
        try:
            self.db.snapshot_without_meds(tmp)
            with open(tmp, "rb") as f:
                data = f.read()
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        name = time.strftime("quicklaunch-backup-%Y%m%d-%H%M%S.db")
        existing = {f["name"] for f in self.drive.list_files(self.folder())}
        n = 2
        base = name[:-3]
        while name in existing:
            name = f"{base}-{n}.db"
            n += 1
        f = self.drive.create_file(self.folder(), name, data, "application/x-sqlite3", {"qlBackup": "1"})
        self.db.set("sync.backup.last", time.strftime("%Y-%m-%d %H:%M:%S"))
        return f

    def list(self):
        return sorted(self.drive.list_files(self.folder()), key=lambda f: f["name"], reverse=True)

    def restore(self, file_id):
        data = self.drive.download(file_id)
        if not data.startswith(b"SQLite format 3"):
            raise ValueError("That file isn't a Quick Launch database backup.")
        fd, tmp = tempfile.mkstemp(suffix=".db")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            return self.db.restore_from(tmp)          # local backup taken first; meds on this PC kept
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
