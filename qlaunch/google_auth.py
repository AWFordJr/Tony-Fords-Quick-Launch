"""Optional Google sign-in (off by default).

The person uses THEIR OWN Google Cloud project and OAuth client ID ("Desktop app" type), set up with
the plain-words guide in the app. Nothing secret ships with Quick Launch.

Flow: OAuth 2.0 for desktop apps with a loopback redirect (http://127.0.0.1:<port>) and PKCE.
Only the scopes for the features they switch on are requested (incremental), and they can be
removed again by signing out (the token is revoked) or in their Google Account settings.
"""
import base64
import hashlib
import http.server
import json
import secrets
import socket
import threading
import time
import urllib.parse
import webbrowser

from . import net, secretstore

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

# One scope per feature, the narrowest Google offers for it. None of these need billing.
SCOPES = {
    # Make one secondary calendar ("Quick Launch Reminders") and manage events ONLY on calendars this app made.
    "calendar": "https://www.googleapis.com/auth/calendar.app.created",
    # Google Tasks (to-do lists).
    "tasks": "https://www.googleapis.com/auth/tasks",
    # Drive: ONLY files and folders this app creates (notes and backups). It can't see anything else.
    "drive": "https://www.googleapis.com/auth/drive.file",
}
FEATURE_SCOPE = {"calendar": "calendar", "tasks": "tasks", "notes": "drive", "backup": "drive"}

TOKEN_KEY = "google.token"          # settings key; value is DPAPI-protected JSON
CLIENT_KEY = "google.client"        # {"client_id": ..., "client_secret": ...(protected)}


def scopes_for(features):
    return sorted({SCOPES[FEATURE_SCOPE[f]] for f in features if f in FEATURE_SCOPE})


class GoogleAuth:
    def __init__(self, db, http=net.request):
        self.db = db
        self.http = http
        self._access = None
        self._expires = 0
        self._lock = threading.Lock()

    # ----- client id the person pasted -----
    def client(self):
        c = self.db.get(CLIENT_KEY) or {}
        sec = ""
        if c.get("client_secret"):
            try:
                sec = secretstore.unprotect(c["client_secret"])
            except Exception:
                sec = ""
        return c.get("client_id", ""), sec

    def set_client(self, client_id, client_secret=""):
        client_id = client_id.strip()
        if client_id and not client_id.endswith(".apps.googleusercontent.com"):
            raise ValueError("That doesn't look like a Google OAuth client ID. It ends with .apps.googleusercontent.com")
        self.db.set(CLIENT_KEY, {"client_id": client_id,
                                 "client_secret": secretstore.protect(client_secret.strip()) if client_secret.strip() else ""})

    # ----- stored token -----
    def _token(self):
        s = self.db.get(TOKEN_KEY)
        if not s:
            return {}
        try:
            return json.loads(secretstore.unprotect(s))
        except Exception:
            return {}

    def _save_token(self, tok):
        self.db.set(TOKEN_KEY, secretstore.protect(json.dumps(tok)))

    def signed_in(self):
        return bool(self._token().get("refresh_token"))

    def granted_scopes(self):
        return set((self._token().get("scope") or "").split())

    def has_feature(self, feature):
        return SCOPES[FEATURE_SCOPE[feature]] in self.granted_scopes()

    # ----- sign in (opens the browser) -----
    def sign_in(self, features, timeout=300, open_browser=webbrowser.open):
        cid, csec = self.client()
        if not cid:
            raise ValueError("Paste your Google OAuth client ID first (see the setup guide).")
        scopes = sorted(set(scopes_for(features)) | self.granted_scopes())
        verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        result = {}

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get("state", [""])[0] == state:
                    result["code"] = q.get("code", [""])[0]
                    result["error"] = q.get("error", [""])[0]
                msg = ("All set! You can close this tab and go back to Quick Launch." if result.get("code")
                       else "Sign-in didn't finish. You can close this tab and try again in Quick Launch.")
                body = f"<html><body style='font-family:sans-serif;padding:40px'><h2>{msg}</h2></body></html>".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        srv.timeout = 1
        port = srv.server_address[1]
        redirect = f"http://127.0.0.1:{port}"
        url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(scopes),
            "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
            "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"})
        open_browser(url)
        end = time.time() + timeout
        try:
            while time.time() < end and "code" not in result:
                srv.handle_request()
        finally:
            srv.server_close()
        if not result.get("code"):
            raise RuntimeError("Google sign-in was cancelled or timed out." +
                               (f" ({result['error']})" if result.get("error") else ""))
        data = {"code": result["code"], "client_id": cid, "redirect_uri": redirect,
                "grant_type": "authorization_code", "code_verifier": verifier}
        if csec:
            data["client_secret"] = csec
        tok = self.http("POST", TOKEN_URL, data=urllib.parse.urlencode(data).encode(),
                        headers={"Content-Type": "application/x-www-form-urlencoded"})
        old = self._token()
        if not tok.get("refresh_token") and old.get("refresh_token"):
            tok["refresh_token"] = old["refresh_token"]
        self._access, self._expires = tok.get("access_token"), time.time() + int(tok.get("expires_in", 3600)) - 60
        self._save_token({"refresh_token": tok.get("refresh_token", ""), "scope": tok.get("scope", " ".join(scopes))})
        return self.granted_scopes()

    def access_token(self):
        with self._lock:
            if self._access and time.time() < self._expires:
                return self._access
            tok = self._token()
            if not tok.get("refresh_token"):
                raise PermissionError("Not signed in to Google.")
            cid, csec = self.client()
            data = {"client_id": cid, "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}
            if csec:
                data["client_secret"] = csec
            try:
                r = self.http("POST", TOKEN_URL, data=urllib.parse.urlencode(data).encode(),
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
            except net.HttpError as e:
                if e.status in (400, 401):
                    raise PermissionError("Google sign-in expired. Please sign in again.")
                raise
            self._access, self._expires = r["access_token"], time.time() + int(r.get("expires_in", 3600)) - 60
            return self._access

    def sign_out(self):
        tok = self._token()
        if tok.get("refresh_token"):
            try:
                self.http("POST", REVOKE_URL, data=urllib.parse.urlencode({"token": tok["refresh_token"]}).encode(),
                          headers={"Content-Type": "application/x-www-form-urlencoded"})
            except Exception:
                pass            # offline is fine: the local copy is removed anyway
        self.db.delete_setting(TOKEN_KEY)
        self._access, self._expires = None, 0

    def call(self, method, url, **kw):
        """Authorized request; refreshes the token once on 401."""
        for attempt in (0, 1):
            h = dict(kw.pop("headers", {}) or {})
            h["Authorization"] = "Bearer " + self.access_token()
            try:
                return self.http(method, url, headers=h, **kw)
            except net.HttpError as e:
                if e.status == 401 and attempt == 0:
                    self._access = None
                    continue
                raise


def port_free(p):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0
