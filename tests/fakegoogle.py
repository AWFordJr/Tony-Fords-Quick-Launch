"""A fake Google backend for tests. It speaks the same REST calls gapi.py makes
(Drive v3, Calendar v3, Tasks v1) and keeps everything in memory. No network."""
import copy
import hashlib
import itertools
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import unquote

from qlaunch import gapi, net

_ids = itertools.count(1)


def nid(prefix):
    return f"{prefix}{next(_ids)}"


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


class FakeGoogle:
    def __init__(self):
        self.files = {}        # id -> meta (+ "_content")
        self.calendars = {}    # id -> {"id","summary","timeZone"}
        self.events = {}       # cal_id -> {eid: event}
        self.lists = {}        # id -> {"id","title"}
        self.tasks = {}        # list_id -> {tid: task}
        self.offline = False
        self.calls = []
        self.clock = time.time()

    def tick(self, s=1.0):
        self.clock = max(self.clock, time.time()) + s
        return self.clock

    # ---------------- entry point (same signature as GoogleAuth.call) ----------------
    def __call__(self, method, url, params=None, json_body=None, data=None, headers=None, raw=False, **_):
        if self.offline:
            raise net.Offline("fake offline")
        params = params or {}
        self.calls.append((method, url))
        path = url
        for base in (gapi.UPLOAD, gapi.DRIVE, gapi.CAL, gapi.TASKS):
            if url.startswith(base):
                return getattr(self, "_" + {gapi.UPLOAD: "upload", gapi.DRIVE: "drive", gapi.CAL: "cal",
                                            gapi.TASKS: "tasks"}[base])(method, url[len(base):], params,
                                                                        json_body, data, headers or {}, raw)
        raise AssertionError("unexpected url " + path)

    # ---------------- Drive ----------------
    def _pub(self, f):
        return {k: copy.deepcopy(v) for k, v in f.items() if not k.startswith("_")}

    def _drive(self, method, path, params, body, data, headers, raw):
        if path == "/files" and method == "GET":
            q = params["q"]
            out = []
            for f in self.files.values():
                if "trashed=false" in q and f["trashed"]:
                    continue
                m = re.search(r"'([^']+)' in parents", q)
                if m and m.group(1) not in f["parents"]:
                    continue
                if f"mimeType='{gapi.FOLDER}'" in q and f["mimeType"] != gapi.FOLDER:
                    continue
                if f"mimeType!='{gapi.FOLDER}'" in q and f["mimeType"] == gapi.FOLDER:
                    continue
                m = re.search(r"name='((?:[^'\\]|\\.)*)'", q)
                if m and f["name"] != m.group(1).replace("\\'", "'"):
                    continue
                out.append(self._pub(f))
            return {"files": out}
        if path == "/files" and method == "POST":
            fid = nid("f")
            self.files[fid] = {"id": fid, "name": body["name"], "mimeType": body["mimeType"],
                               "parents": body.get("parents", ["root"]), "trashed": False,
                               "modifiedTime": iso(self.tick()), "appProperties": {}}
            return {"id": fid}
        m = re.fullmatch(r"/files/([^/]+)", path)
        if m:
            f = self.files.get(m.group(1))
            if not f:
                raise net.HttpError(404, {})
            if method == "GET" and params.get("alt") == "media":
                return f["_content"]
            if method == "PATCH":
                f.update(body)
                f["modifiedTime"] = iso(self.tick())
                return self._pub(f)
        raise AssertionError((method, path))

    @staticmethod
    def _parse_multipart(data, headers):
        b = headers["Content-Type"].split("boundary=")[1].encode()
        parts = data.split(b"--" + b)
        meta = json.loads(parts[1].split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0])
        content = parts[2].split(b"\r\n\r\n", 1)[1]
        content = content[:-2] if content.endswith(b"\r\n") else content
        return meta, content

    def _upload(self, method, path, params, body, data, headers, raw):
        meta, content = self._parse_multipart(data, headers)
        if method == "POST" and path == "/files":
            fid = nid("f")
            f = {"id": fid, "name": meta["name"], "mimeType": meta.get("mimeType", "text/plain"),
                 "parents": meta.get("parents", ["root"]), "trashed": False,
                 "appProperties": meta.get("appProperties", {})}
            self.files[fid] = f
        else:
            fid = path.split("/")[-1]
            f = self.files[fid]
            f["name"] = meta.get("name", f["name"])
            if "appProperties" in meta:
                f["appProperties"] = meta["appProperties"]
        f["_content"] = content
        f["md5Checksum"] = hashlib.md5(content).hexdigest()
        f["size"] = str(len(content))
        f["modifiedTime"] = iso(self.tick())
        return self._pub(f)

    # test helpers (simulate edits made in Google, e.g. on another PC)
    def drive_edit(self, fid, content: str, name=None, ahead=5.0):
        f = self.files[fid]
        f["_content"] = content.encode()
        f["md5Checksum"] = hashlib.md5(f["_content"]).hexdigest()
        if name:
            f["name"] = name
        f["modifiedTime"] = iso(self.tick(ahead))

    def drive_files_in(self, folder_name, parent=None):
        fids = [i for i, f in self.files.items() if f["name"] == folder_name and f["mimeType"] == gapi.FOLDER
                and (parent is None or parent in f["parents"])]
        if not fids:
            return []
        return [f for f in self.files.values() if fids[0] in f["parents"] and f["mimeType"] != gapi.FOLDER]

    # ---------------- Calendar ----------------
    def _cal(self, method, path, params, body, data, headers, raw):
        if path == "/calendars" and method == "POST":
            cid = nid("cal") + "@group.calendar.google.com"
            self.calendars[cid] = {"id": cid, "summary": body["summary"], "timeZone": "America/New_York"}
            self.events[cid] = {}
            return dict(self.calendars[cid])
        m = re.fullmatch(r"/calendars/([^/]+)", path)
        if m and method == "GET":
            if m.group(1) not in self.calendars:
                raise net.HttpError(404, {})
            return dict(self.calendars[m.group(1)])
        m = re.fullmatch(r"/calendars/([^/]+)/events(?:/([^/]+))?", path)
        if m:
            cid, eid = m.group(1), m.group(2)
            evs = self.events[cid]
            if method == "GET" and not eid:
                return {"items": [copy.deepcopy(e) for e in evs.values()]}
            if method == "POST":
                eid = nid("ev")
                e = dict(body, id=eid, status="confirmed")
                self._stamp(e)
                evs[eid] = e
                return copy.deepcopy(e)
            if method == "PATCH":
                e = evs[eid]
                e.update(body)
                self._stamp(e)
                return copy.deepcopy(e)
            if method == "DELETE":
                if eid not in evs or evs[eid]["status"] == "cancelled":
                    raise net.HttpError(410, {})
                evs[eid]["status"] = "cancelled"
                self._stamp(evs[eid])
                return {}
        raise AssertionError((method, path))

    def _stamp(self, obj, ahead=0.0):
        obj["updated"] = iso(self.tick(ahead or 1.0))
        obj["etag"] = '"' + nid("e") + '"'

    def cal_edit(self, cal_id, eid, ahead=5.0, **fields):
        e = self.events[cal_id][eid]
        e.update(fields)
        self._stamp(e, ahead)

    # ---------------- Tasks ----------------
    def _tasks(self, method, path, params, body, data, headers, raw):
        if path == "/users/@me/lists":
            if method == "GET":
                return {"items": list(self.lists.values())}
            lid = nid("tl")
            self.lists[lid] = {"id": lid, "title": body["title"]}
            self.tasks[lid] = {}
            return dict(self.lists[lid])
        m = re.fullmatch(r"/lists/([^/]+)/tasks(?:/([^/]+))?", path)
        if m:
            lid, tid = m.group(1), m.group(2)
            ts = self.tasks[lid]
            if method == "GET":
                return {"items": [copy.deepcopy(t) for t in ts.values()]}
            if method == "POST":
                tid = nid("t")
                t = {k: v for k, v in body.items() if v is not None}
                t["id"] = tid
                self._stamp(t)
                ts[tid] = t
                return copy.deepcopy(t)
            if method == "PATCH":
                t = ts[tid]
                for k, v in body.items():
                    if v is None:
                        t.pop(k, None)
                    else:
                        t[k] = v
                self._stamp(t)
                return copy.deepcopy(t)
            if method == "DELETE":
                ts[tid]["deleted"] = True
                self._stamp(ts[tid])
                return {}
        raise AssertionError((method, path))

    def task_edit(self, lid, tid, ahead=5.0, **fields):
        t = self.tasks[lid][tid]
        t.update(fields)
        self._stamp(t, ahead)


class FakeGeminiHTTP:
    """Mock of the Gemini generateContent endpoint."""

    def __init__(self, reply="", status=None, offline=False):
        self.reply, self.status, self.offline = reply, status, offline
        self.sent = []

    def __call__(self, method, url, json_body=None, headers=None, **kw):
        self.sent.append({"url": url, "body": json_body, "headers": headers})
        if self.offline:
            raise net.Offline("x")
        if self.status:
            raise net.HttpError(self.status, {})
        return {"candidates": [{"content": {"parts": [{"text": self.reply}]}}]}
