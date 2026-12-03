"""SQLite: the built-in database and the single source of truth.

Everything the person saves lives in quicklaunch.db in the app's AppData folder.
Backups are taken automatically before schema migrations, imports, restores and
large syncs. A backup file is never overwritten: every backup gets a new name.
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid

from .paths import backups_dir, file_in_data

DB_NAME = "quicklaunch.db"
AUTO_BACKUPS_KEPT = 30          # only automatic backups are rolled; manual ones are never touched
ITEM_KINDS = ("link", "program", "folder", "file", "snippet", "note", "reminder")
REPEATS = ("none", "daily", "weekdays", "weekly", "monthly")
MED_TABLES = ("meds", "med_log")   # meds never leave this PC

# Each migration is a list of SQL statements. Index + 1 = schema version.
MIGRATIONS = [
    [
        """CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
        """CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
               position INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT,
               category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
               kind TEXT NOT NULL, title TEXT NOT NULL, target TEXT NOT NULL DEFAULT '',
               args TEXT NOT NULL DEFAULT '', favorite INTEGER NOT NULL DEFAULT 0,
               position INTEGER NOT NULL DEFAULT 0, launches INTEGER NOT NULL DEFAULT 0,
               created REAL NOT NULL, updated REAL NOT NULL)""",
        """CREATE TABLE notes (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
               conflict INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0,
               created REAL NOT NULL, updated REAL NOT NULL)""",
        """CREATE TABLE reminders (id TEXT PRIMARY KEY, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
               due TEXT NOT NULL, repeat TEXT NOT NULL DEFAULT 'none', anchor_day INTEGER NOT NULL DEFAULT 0,
               enabled INTEGER NOT NULL DEFAULT 1, snoozed_until TEXT NOT NULL DEFAULT '',
               last_fired TEXT NOT NULL DEFAULT '', med_id TEXT NOT NULL DEFAULT '',
               deleted INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL)""",
        """CREATE TABLE todos (id TEXT PRIMARY KEY, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
               due_date TEXT NOT NULL DEFAULT '', done INTEGER NOT NULL DEFAULT 0,
               deleted INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL)""",
        """CREATE TABLE meds (id TEXT PRIMARY KEY, name TEXT NOT NULL, dose TEXT NOT NULL DEFAULT '',
               times TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1,
               created REAL NOT NULL, updated REAL NOT NULL)""",
        """CREATE TABLE med_log (id INTEGER PRIMARY KEY AUTOINCREMENT, med_id TEXT NOT NULL,
               at TEXT NOT NULL, action TEXT NOT NULL)""",
        # sync table: one row per synced record per service
        """CREATE TABLE sync_map (kind TEXT NOT NULL, local_id TEXT NOT NULL, remote_id TEXT NOT NULL,
               local_sig TEXT NOT NULL, remote_sig TEXT NOT NULL, synced_at REAL NOT NULL,
               PRIMARY KEY (kind, local_id))""",
        """CREATE TABLE sync_log (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL,
               message TEXT NOT NULL)""",
    ],
]


def now_iso() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def new_id() -> str:
    return uuid.uuid4().hex


def content_hash(*parts) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()[:32]


def unique_path(folder: str, stem: str, ext: str) -> str:
    """Never overwrite: add -2, -3 ... if the name is taken."""
    p = os.path.join(folder, stem + ext)
    n = 2
    while os.path.exists(p):
        p = os.path.join(folder, f"{stem}-{n}{ext}")
        n += 1
    return p


class DB:
    def __init__(self, path: str = None):
        self.path = path or file_in_data(DB_NAME)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.execute("PRAGMA journal_mode = WAL")
        self.migrate()

    # ---------------- schema ----------------
    def version(self) -> int:
        return self.con.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self, migrations=None):
        migrations = MIGRATIONS if migrations is None else migrations
        with self.lock:
            v = self.version()
            if v >= len(migrations):
                return
            if v > 0:                       # existing data: back it up before changing anything
                self.backup(f"before-migration-v{v}-to-v{len(migrations)}")
            for i in range(v, len(migrations)):
                with self.con:
                    for stmt in migrations[i]:
                        self.con.execute(stmt)
                    self.con.execute(f"PRAGMA user_version = {i + 1}")
            if v == 0:
                self._seed()

    def _seed(self):
        for i, name in enumerate(("Favorites sites", "Programs", "Folders and files", "Snippets")):
            self.con.execute("INSERT INTO categories(name, position) VALUES (?,?)", (name, i))
        self.con.commit()

    # ---------------- backups ----------------
    def backup(self, reason: str = "manual", folder: str = None, auto: bool = True) -> str:
        folder = folder or backups_dir()
        t = time.time()
        stem = time.strftime("quicklaunch-%Y%m%d-%H%M%S", time.localtime(t)) + f"{int(t * 1000) % 1000:03d}" + \
            ("-auto-" if auto else "-") + \
            "".join(c if c.isalnum() or c in "-_" else "-" for c in reason)[:40]
        dest = unique_path(folder, stem, ".db")
        with self.lock:
            out = sqlite3.connect(dest)
            try:
                self.con.backup(out)
            finally:
                out.close()
        if auto:
            self._roll_auto_backups(folder)
        return dest

    @staticmethod
    def _roll_auto_backups(folder):
        autos = sorted(f for f in os.listdir(folder) if "-auto-" in f and f.endswith(".db"))
        for f in autos[:-AUTO_BACKUPS_KEPT]:
            try:
                os.remove(os.path.join(folder, f))
            except OSError:
                pass

    def snapshot_without_meds(self, dest: str) -> str:
        """A copy of the database for Drive backup, with meds data removed (meds stay on this PC)."""
        with self.lock:
            out = sqlite3.connect(dest)
            try:
                self.con.backup(out)
                for t in MED_TABLES:
                    out.execute(f"DELETE FROM {t}")
                out.execute("DELETE FROM reminders WHERE med_id != ''")
                out.execute("DELETE FROM settings WHERE key LIKE 'secret.%' OR key LIKE 'google.token%'")
                out.commit()
                out.execute("VACUUM")
            finally:
                out.close()
        return dest

    def restore_from(self, src_path: str) -> str:
        """Replace the data with a backup file. Takes a backup first. Keeps this PC's meds and secrets."""
        with self.lock:
            before = self.backup("before-restore")
            keep_meds = {t: [dict(r) for r in self.con.execute(f"SELECT * FROM {t}")] for t in MED_TABLES}
            keep_med_rem = [dict(r) for r in self.con.execute("SELECT * FROM reminders WHERE med_id != ''")]
            keep_secret = [dict(r) for r in self.con.execute(
                "SELECT * FROM settings WHERE key LIKE 'secret.%' OR key LIKE 'google.token%'")]
            src = sqlite3.connect(src_path)
            try:
                src.backup(self.con)
            finally:
                src.close()
            self.con.row_factory = sqlite3.Row
            self.migrate()
            with self.con:
                for t, rows in keep_meds.items():
                    self.con.execute(f"DELETE FROM {t}")
                    for r in rows:
                        self._insert_row(t, r)
                self.con.execute("DELETE FROM reminders WHERE med_id != ''")
                for r in keep_med_rem:
                    self._insert_row("reminders", r, replace=True)
                for r in keep_secret:
                    self._insert_row("settings", r, replace=True)
            return before

    def _insert_row(self, table, row: dict, replace=False):
        cols = ",".join(row.keys())
        qs = ",".join("?" * len(row))
        verb = "INSERT OR REPLACE" if replace else "INSERT"
        self.con.execute(f"{verb} INTO {table} ({cols}) VALUES ({qs})", tuple(row.values()))

    # ---------------- settings ----------------
    def get(self, key, default=None):
        r = self.con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if r is None:
            return default
        try:
            return json.loads(r["value"])
        except ValueError:
            return default

    def set(self, key, value):
        with self.lock, self.con:
            self.con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)", (key, json.dumps(value)))

    def delete_setting(self, key):
        with self.lock, self.con:
            self.con.execute("DELETE FROM settings WHERE key=?", (key,))

    # ---------------- categories ----------------
    def categories(self):
        return [dict(r) for r in self.con.execute("SELECT * FROM categories ORDER BY position, id")]

    def add_category(self, name):
        with self.lock, self.con:
            pos = self.con.execute("SELECT COALESCE(MAX(position)+1,0) FROM categories").fetchone()[0]
            return self.con.execute("INSERT INTO categories(name, position) VALUES (?,?)", (name.strip(), pos)).lastrowid

    def rename_category(self, cid, name):
        with self.lock, self.con:
            self.con.execute("UPDATE categories SET name=? WHERE id=?", (name.strip(), cid))

    def delete_category(self, cid):
        """Items in it move to 'no category'; nothing else is deleted."""
        with self.lock, self.con:
            self.con.execute("UPDATE items SET category_id=NULL WHERE category_id=?", (cid,))
            self.con.execute("DELETE FROM categories WHERE id=?", (cid,))

    def move_category(self, cid, delta):
        self._move("categories", cid, delta, "1=1", ())

    # ---------------- menu items ----------------
    def items(self, category_id=None, search="", favorites_only=False):
        sql, args = "SELECT * FROM items WHERE 1=1", []
        if category_id is not None:
            sql += " AND category_id IS ?"
            args.append(category_id)
        if favorites_only:
            sql += " AND favorite=1"
        if search:
            sql += " AND (title LIKE ? OR target LIKE ?)"
            args += [f"%{search}%", f"%{search}%"]
        sql += " ORDER BY position, id"
        return [dict(r) for r in self.con.execute(sql, args)]

    def get_item(self, iid):
        r = self.con.execute("SELECT * FROM items WHERE id=?", (iid,)).fetchone()
        return dict(r) if r else None

    def add_item(self, kind, title, target="", category_id=None, args="", favorite=False):
        if kind not in ITEM_KINDS:
            raise ValueError(f"unknown kind {kind}")
        if not title.strip():
            raise ValueError("A name is needed.")
        t = time.time()
        with self.lock, self.con:
            pos = self.con.execute("SELECT COALESCE(MAX(position)+1,0) FROM items WHERE category_id IS ?",
                                   (category_id,)).fetchone()[0]
            return self.con.execute(
                "INSERT INTO items(category_id, kind, title, target, args, favorite, position, created, updated) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (category_id, kind, title.strip(), target, args, int(bool(favorite)), pos, t, t)).lastrowid

    def update_item(self, iid, **fields):
        allowed = {"category_id", "kind", "title", "target", "args", "favorite"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"can't change {bad}")
        if "kind" in fields and fields["kind"] not in ITEM_KINDS:
            raise ValueError("unknown kind")
        if "favorite" in fields:
            fields["favorite"] = int(bool(fields["favorite"]))
        fields["updated"] = time.time()
        cols = ",".join(f"{k}=?" for k in fields)
        with self.lock, self.con:
            self.con.execute(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), iid))

    def delete_item(self, iid):
        with self.lock, self.con:
            self.con.execute("DELETE FROM items WHERE id=?", (iid,))

    def toggle_favorite(self, iid):
        with self.lock, self.con:
            self.con.execute("UPDATE items SET favorite = 1 - favorite, updated=? WHERE id=?", (time.time(), iid))

    def count_launch(self, iid):
        with self.lock, self.con:
            self.con.execute("UPDATE items SET launches = launches + 1 WHERE id=?", (iid,))

    def move_item(self, iid, delta):
        it = self.get_item(iid)
        if it:
            self._move("items", iid, delta, "category_id IS ?", (it["category_id"],))

    def _move(self, table, rid, delta, where, wargs):
        with self.lock, self.con:
            ids = [r[0] for r in self.con.execute(f"SELECT id FROM {table} WHERE {where} ORDER BY position, id", wargs)]
            if rid not in ids:
                return
            i = ids.index(rid)
            j = max(0, min(len(ids) - 1, i + delta))
            ids.insert(j, ids.pop(i))
            for pos, x in enumerate(ids):
                self.con.execute(f"UPDATE {table} SET position=? WHERE id=?", (pos, x))

    # ---------------- notes ----------------
    def notes(self, include_deleted=False, search=""):
        sql = "SELECT * FROM notes WHERE 1=1"
        args = []
        if not include_deleted:
            sql += " AND deleted=0"
        if search:
            sql += " AND (title LIKE ? OR body LIKE ?)"
            args += [f"%{search}%", f"%{search}%"]
        return [dict(r) for r in self.con.execute(sql + " ORDER BY updated DESC", args)]

    def get_note(self, nid):
        r = self.con.execute("SELECT * FROM notes WHERE id=?", (nid,)).fetchone()
        return dict(r) if r else None

    def save_note(self, title, body, nid=None, updated=None, conflict=False):
        t = updated or time.time()
        with self.lock, self.con:
            if nid and self.get_note(nid):
                self.con.execute("UPDATE notes SET title=?, body=?, deleted=0, updated=? WHERE id=?", (title, body, t, nid))
            else:
                nid = nid or new_id()
                self.con.execute("INSERT INTO notes(id,title,body,conflict,created,updated) VALUES (?,?,?,?,?,?)",
                                 (nid, title, body, int(conflict), t, t))
        return nid

    def delete_note(self, nid):
        """Soft delete: the note goes to the app's trash (and to Drive's trash if synced)."""
        with self.lock, self.con:
            self.con.execute("UPDATE notes SET deleted=1, updated=? WHERE id=?", (time.time(), nid))

    def restore_note(self, nid):
        with self.lock, self.con:
            self.con.execute("UPDATE notes SET deleted=0, updated=? WHERE id=?", (time.time(), nid))

    # ---------------- reminders ----------------
    def reminders(self, include_deleted=False, include_meds=True):
        sql = "SELECT * FROM reminders WHERE 1=1"
        if not include_deleted:
            sql += " AND deleted=0"
        if not include_meds:
            sql += " AND med_id=''"
        return [dict(r) for r in self.con.execute(sql + " ORDER BY due")]

    def get_reminder(self, rid):
        r = self.con.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone()
        return dict(r) if r else None

    def save_reminder(self, title, due, repeat="none", notes="", rid=None, enabled=True, med_id="",
                      updated=None, anchor_day=None):
        from .reminders import parse_dt
        if repeat not in REPEATS:
            raise ValueError("unknown repeat")
        if not title.strip():
            raise ValueError("A reminder needs a title.")
        d = parse_dt(due)                       # validates
        anchor = anchor_day if anchor_day is not None else d.day
        t = updated or time.time()
        due_s = d.strftime("%Y-%m-%d %H:%M")
        with self.lock, self.con:
            if rid and self.get_reminder(rid):
                self.con.execute("UPDATE reminders SET title=?, notes=?, due=?, repeat=?, anchor_day=?, enabled=?,"
                                 " snoozed_until='', deleted=0, updated=? WHERE id=?",
                                 (title.strip(), notes, due_s, repeat, anchor, int(enabled), t, rid))
            else:
                rid = rid or new_id()
                self.con.execute("INSERT INTO reminders(id,title,notes,due,repeat,anchor_day,enabled,med_id,created,updated)"
                                 " VALUES (?,?,?,?,?,?,?,?,?,?)",
                                 (rid, title.strip(), notes, due_s, repeat, anchor, int(enabled), med_id, t, t))
        return rid

    def update_reminder_state(self, rid, **fields):
        """Firing / snoozing state. Changing 'due' or 'enabled' counts as an edit for sync."""
        allowed = {"due", "enabled", "snoozed_until", "last_fired"}
        if set(fields) - allowed:
            raise ValueError("bad field")
        if "due" in fields or "enabled" in fields:
            fields["updated"] = time.time()
        cols = ",".join(f"{k}=?" for k in fields)
        with self.lock, self.con:
            self.con.execute(f"UPDATE reminders SET {cols} WHERE id=?", (*fields.values(), rid))

    def delete_reminder(self, rid):
        with self.lock, self.con:
            self.con.execute("UPDATE reminders SET deleted=1, updated=? WHERE id=?", (time.time(), rid))

    # ---------------- to-dos ----------------
    def todos(self, include_deleted=False):
        sql = "SELECT * FROM todos" + ("" if include_deleted else " WHERE deleted=0")
        return [dict(r) for r in self.con.execute(sql + " ORDER BY done, due_date='', due_date, created")]

    def get_todo(self, tid):
        r = self.con.execute("SELECT * FROM todos WHERE id=?", (tid,)).fetchone()
        return dict(r) if r else None

    def save_todo(self, title, notes="", due_date="", done=False, tid=None, updated=None):
        if not title.strip():
            raise ValueError("A to-do needs a title.")
        t = updated or time.time()
        with self.lock, self.con:
            if tid and self.get_todo(tid):
                self.con.execute("UPDATE todos SET title=?, notes=?, due_date=?, done=?, deleted=0, updated=? WHERE id=?",
                                 (title.strip(), notes, due_date, int(done), t, tid))
            else:
                tid = tid or new_id()
                self.con.execute("INSERT INTO todos(id,title,notes,due_date,done,created,updated) VALUES (?,?,?,?,?,?,?)",
                                 (tid, title.strip(), notes, due_date, int(done), t, t))
        return tid

    def set_todo_done(self, tid, done):
        with self.lock, self.con:
            self.con.execute("UPDATE todos SET done=?, updated=? WHERE id=?", (int(done), time.time(), tid))

    def delete_todo(self, tid):
        with self.lock, self.con:
            self.con.execute("UPDATE todos SET deleted=1, updated=? WHERE id=?", (time.time(), tid))

    # ---------------- meds (local only, never synced) ----------------
    def meds(self):
        return [dict(r) for r in self.con.execute("SELECT * FROM meds ORDER BY active DESC, name")]

    def get_med(self, mid):
        r = self.con.execute("SELECT * FROM meds WHERE id=?", (mid,)).fetchone()
        return dict(r) if r else None

    def save_med(self, name, dose="", times="", notes="", active=True, mid=None, start_date=None):
        """Saves a med and keeps one daily reminder per time ("08:00, 20:00")."""
        from .reminders import normalize_times
        if not name.strip():
            raise ValueError("A med needs a name.")
        tlist = normalize_times(times)
        t = time.time()
        with self.lock, self.con:
            if mid and self.get_med(mid):
                self.con.execute("UPDATE meds SET name=?, dose=?, times=?, notes=?, active=?, updated=? WHERE id=?",
                                 (name.strip(), dose, ",".join(tlist), notes, int(active), t, mid))
            else:
                mid = mid or new_id()
                self.con.execute("INSERT INTO meds(id,name,dose,times,notes,active,created,updated) VALUES (?,?,?,?,?,?,?,?)",
                                 (mid, name.strip(), dose, ",".join(tlist), notes, int(active), t, t))
            self.con.execute("DELETE FROM reminders WHERE med_id=?", (mid,))
        day = start_date or time.strftime("%Y-%m-%d")
        label = name.strip() + (f" ({dose})" if dose else "")
        for hm in tlist:
            self.save_reminder("Meds: " + label, f"{day} {hm}", "daily", med_id=mid, enabled=active)
        return mid

    def delete_med(self, mid):
        with self.lock, self.con:
            self.con.execute("DELETE FROM reminders WHERE med_id=?", (mid,))
            self.con.execute("DELETE FROM meds WHERE id=?", (mid,))

    def log_med(self, mid, action):
        with self.lock, self.con:
            self.con.execute("INSERT INTO med_log(med_id, at, action) VALUES (?,?,?)", (mid, now_iso(), action))

    def med_log(self, limit=200):
        return [dict(r) for r in self.con.execute(
            "SELECT l.*, COALESCE(m.name,'(removed)') AS name FROM med_log l LEFT JOIN meds m ON m.id=l.med_id "
            "ORDER BY l.id DESC LIMIT ?", (limit,))]

    # ---------------- sync table ----------------
    def sync_map(self, kind):
        return {r["local_id"]: dict(r) for r in self.con.execute("SELECT * FROM sync_map WHERE kind=?", (kind,))}

    def set_sync(self, kind, local_id, remote_id, local_sig, remote_sig):
        with self.lock, self.con:
            self.con.execute("INSERT OR REPLACE INTO sync_map VALUES (?,?,?,?,?,?)",
                             (kind, local_id, remote_id, local_sig, remote_sig, time.time()))

    def drop_sync(self, kind, local_id):
        with self.lock, self.con:
            self.con.execute("DELETE FROM sync_map WHERE kind=? AND local_id=?", (kind, local_id))

    def clear_sync(self, kind):
        with self.lock, self.con:
            self.con.execute("DELETE FROM sync_map WHERE kind=?", (kind,))

    def log_sync(self, kind, message):
        with self.lock, self.con:
            self.con.execute("INSERT INTO sync_log(at, kind, message) VALUES (?,?,?)", (now_iso(), kind, message))
            self.con.execute("DELETE FROM sync_log WHERE id NOT IN (SELECT id FROM sync_log ORDER BY id DESC LIMIT 500)")

    def sync_log(self, limit=100):
        return [dict(r) for r in self.con.execute("SELECT * FROM sync_log ORDER BY id DESC LIMIT ?", (limit,))]

    # ---------------- JSON import / export ----------------
    EXPORT_TABLES = ("categories", "items", "notes", "reminders", "todos", "meds", "med_log")

    def export_json(self, path, include_meds=True):
        data = {"app": "Tony Ford's Quick Launch", "format": 1, "exported": now_iso()}
        for t in self.EXPORT_TABLES:
            if not include_meds and t in MED_TABLES:
                continue
            rows = [dict(r) for r in self.con.execute(f"SELECT * FROM {t}")]
            if t == "reminders" and not include_meds:
                rows = [r for r in rows if not r["med_id"]]
            data[t] = rows
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
        return path

    def import_json(self, path):
        """Merge a backup file in. Same ids are updated, new ones added; nothing is removed.
        A database backup is taken first."""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("app") != "Tony Ford's Quick Launch":
            raise ValueError("This doesn't look like a Quick Launch backup file.")
        self.backup("before-import")
        counts = {}
        with self.lock, self.con:
            cat_map = {}
            existing = {c["name"]: c["id"] for c in self.categories()}
            for c in data.get("categories", []):
                if c["name"] in existing:
                    cat_map[c["id"]] = existing[c["name"]]
                else:
                    pos = self.con.execute("SELECT COALESCE(MAX(position)+1,0) FROM categories").fetchone()[0]
                    cat_map[c["id"]] = self.con.execute("INSERT INTO categories(name,position) VALUES (?,?)",
                                                        (c["name"], pos)).lastrowid
            n = 0
            have = {(i["kind"], i["title"], i["target"]) for i in self.items()}
            for it in data.get("items", []):
                if (it["kind"], it["title"], it["target"]) in have or it["kind"] not in ITEM_KINDS:
                    continue
                self.con.execute("INSERT INTO items(category_id,kind,title,target,args,favorite,position,launches,created,updated)"
                                 " VALUES (?,?,?,?,?,?,?,?,?,?)",
                                 (cat_map.get(it.get("category_id")), it["kind"], it["title"], it.get("target", ""),
                                  it.get("args", ""), it.get("favorite", 0), it.get("position", 0), 0,
                                  it.get("created", time.time()), it.get("updated", time.time())))
                n += 1
            counts["items"] = n
            for t in ("notes", "reminders", "todos", "meds"):
                cols = [r[1] for r in self.con.execute(f"PRAGMA table_info({t})")]
                n = 0
                for row in data.get(t, []):
                    row = {k: v for k, v in row.items() if k in cols}
                    cur = self.con.execute(f"SELECT updated FROM {t} WHERE id=?", (row["id"],)).fetchone()
                    if cur and cur[0] >= row.get("updated", 0):
                        continue                    # what's here is newer: keep it
                    self._insert_row(t, row, replace=True)
                    n += 1
                counts[t] = n
            n = 0
            for row in data.get("med_log", []):
                if not self.con.execute("SELECT 1 FROM med_log WHERE med_id=? AND at=? AND action=?",
                                        (row["med_id"], row["at"], row["action"])).fetchone():
                    self.con.execute("INSERT INTO med_log(med_id,at,action) VALUES (?,?,?)",
                                     (row["med_id"], row["at"], row["action"]))
                    n += 1
            counts["med_log"] = n
        return counts

    def close(self):
        try:
            self.con.close()
        except Exception:
            pass
