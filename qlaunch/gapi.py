"""Thin wrappers over the free Google REST APIs we use: Drive v3, Calendar v3, Tasks v1.
`call` is GoogleAuth.call (or a fake in tests)."""
import json
import uuid

from . import net

DRIVE = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"
CAL = "https://www.googleapis.com/calendar/v3"
TASKS = "https://tasks.googleapis.com/tasks/v1"
FOLDER = "application/vnd.google-apps.folder"
FILE_FIELDS = "id,name,mimeType,md5Checksum,modifiedTime,appProperties,trashed,parents,size"


def _q(s):
    return s.replace("\\", "\\\\").replace("'", "\\'")


class DriveAPI:
    def __init__(self, call):
        self.call = call

    def find_folder(self, name, parent=None):
        q = f"mimeType='{FOLDER}' and name='{_q(name)}' and trashed=false"
        if parent:
            q += f" and '{parent}' in parents"
        r = self.call("GET", DRIVE + "/files", params={"q": q, "fields": "files(id,name)", "spaces": "drive"})
        f = r.get("files") or []
        return f[0]["id"] if f else None

    def ensure_folder(self, name, parent=None):
        fid = self.find_folder(name, parent)
        if fid:
            return fid
        body = {"name": name, "mimeType": FOLDER}
        if parent:
            body["parents"] = [parent]
        return self.call("POST", DRIVE + "/files", params={"fields": "id"}, json_body=body)["id"]

    def list_files(self, folder_id):
        out, token = [], None
        while True:
            p = {"q": f"'{folder_id}' in parents and trashed=false and mimeType!='{FOLDER}'",
                 "fields": f"nextPageToken,files({FILE_FIELDS})", "pageSize": 1000, "spaces": "drive"}
            if token:
                p["pageToken"] = token
            r = self.call("GET", DRIVE + "/files", params=p)
            out += r.get("files", [])
            token = r.get("nextPageToken")
            if not token:
                return out

    @staticmethod
    def _multipart(meta, content: bytes, mime):
        b = "ql" + uuid.uuid4().hex
        body = (f"--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
                f"--{b}\r\nContent-Type: {mime}\r\n\r\n").encode() + content + f"\r\n--{b}--".encode()
        return body, {"Content-Type": f"multipart/related; boundary={b}"}

    def create_file(self, folder_id, name, content: bytes, mime="text/plain", app_properties=None):
        meta = {"name": name, "parents": [folder_id], "mimeType": mime}
        if app_properties:
            meta["appProperties"] = app_properties
        data, h = self._multipart(meta, content, mime)
        return self.call("POST", UPLOAD + "/files", params={"uploadType": "multipart", "fields": FILE_FIELDS},
                         data=data, headers=h)

    def update_file(self, file_id, name, content: bytes, mime="text/plain", app_properties=None):
        meta = {"name": name}
        if app_properties:
            meta["appProperties"] = app_properties
        data, h = self._multipart(meta, content, mime)
        return self.call("PATCH", UPLOAD + "/files/" + file_id,
                         params={"uploadType": "multipart", "fields": FILE_FIELDS}, data=data, headers=h)

    def download(self, file_id) -> bytes:
        return self.call("GET", DRIVE + "/files/" + file_id, params={"alt": "media"}, raw=True)

    def trash(self, file_id):
        """Deletes go to Drive's trash only (recoverable for 30 days). Never a permanent delete."""
        return self.call("PATCH", DRIVE + "/files/" + file_id, params={"fields": "id,trashed"},
                         json_body={"trashed": True})


class CalendarAPI:
    def __init__(self, call):
        self.call = call

    def create_calendar(self, name):
        return self.call("POST", CAL + "/calendars", json_body={
            "summary": name, "description": "Reminders from Tony Ford's Quick Launch"})

    def get_calendar(self, cal_id):
        try:
            return self.call("GET", CAL + "/calendars/" + cal_id)
        except net.HttpError as e:
            if e.status in (403, 404, 410):
                return None
            raise

    def list_events(self, cal_id):
        out, token = [], None
        while True:
            p = {"showDeleted": "true", "maxResults": 2500, "singleEvents": "false"}
            if token:
                p["pageToken"] = token
            r = self.call("GET", f"{CAL}/calendars/{cal_id}/events", params=p)
            out += r.get("items", [])
            token = r.get("nextPageToken")
            if not token:
                return out

    def insert_event(self, cal_id, ev):
        return self.call("POST", f"{CAL}/calendars/{cal_id}/events", json_body=ev)

    def patch_event(self, cal_id, eid, ev):
        return self.call("PATCH", f"{CAL}/calendars/{cal_id}/events/{eid}", json_body=ev)

    def delete_event(self, cal_id, eid):
        try:
            self.call("DELETE", f"{CAL}/calendars/{cal_id}/events/{eid}")
        except net.HttpError as e:
            if e.status not in (404, 410):
                raise


class TasksAPI:
    def __init__(self, call):
        self.call = call

    def ensure_list(self, name, known_id=None):
        lists = self.call("GET", TASKS + "/users/@me/lists", params={"maxResults": 100}).get("items", [])
        for l in lists:
            if known_id and l["id"] == known_id:
                return l["id"]
        for l in lists:
            if l.get("title") == name:
                return l["id"]
        return self.call("POST", TASKS + "/users/@me/lists", json_body={"title": name})["id"]

    def list_tasks(self, list_id):
        out, token = [], None
        while True:
            p = {"showDeleted": "true", "showHidden": "true", "showCompleted": "true", "maxResults": 100}
            if token:
                p["pageToken"] = token
            r = self.call("GET", f"{TASKS}/lists/{list_id}/tasks", params=p)
            out += r.get("items", [])
            token = r.get("nextPageToken")
            if not token:
                return out

    def insert(self, list_id, t):
        return self.call("POST", f"{TASKS}/lists/{list_id}/tasks", json_body=t)

    def patch(self, list_id, tid, t):
        return self.call("PATCH", f"{TASKS}/lists/{list_id}/tasks/{tid}", json_body=t)

    def delete(self, list_id, tid):
        try:
            self.call("DELETE", f"{TASKS}/lists/{list_id}/tasks/{tid}")
        except net.HttpError as e:
            if e.status not in (404, 410):
                raise
