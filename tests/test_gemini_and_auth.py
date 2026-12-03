"""AI helper (mocked) and Google sign-in plumbing (mocked). No network."""
import json
import threading
import urllib.parse
import urllib.request
from datetime import datetime

import pytest

from qlaunch import gemini, google_auth, secretstore
from tests.fakegoogle import FakeGeminiHTTP


def make(db, reply="", **kw):
    h = FakeGeminiHTTP(reply, **kw)
    g = gemini.Gemini(db, http=h)
    return g, h


def test_ai_off_by_default_sends_nothing(db):
    g, h = make(db, "x")
    assert not g.enabled()
    with pytest.raises(gemini.AIError):
        g.summarize("hello")
    assert h.sent == []


def test_key_is_stored_protected_and_not_in_plain(db):
    g, _ = make(db)
    g.set_key("AIzaSyTESTKEY1234567890abcdef")
    raw = db.get(gemini.KEY_SETTING)
    assert "AIzaSyTESTKEY" not in raw and raw.split(":")[0] in ("dpapi", "plain")
    assert g.key() == "AIzaSyTESTKEY1234567890abcdef"
    with pytest.raises(ValueError):
        g.set_key("short")
    g.set_key("")
    assert g.key() == ""


def test_only_the_chosen_text_is_sent_with_free_model(db):
    db.save_med("Secret med", times="8am", start_date="2026-12-03")
    db.save_note("Other note", "do not send me")
    g, h = make(db, "• point one")
    g.set_key("AIzaSyTESTKEY1234567890abcdef")
    db.set("ai.enabled", True)
    assert g.summarize("my chosen note text") == "• point one"
    (req,) = h.sent
    assert req["headers"]["x-goog-api-key"] == "AIzaSyTESTKEY1234567890abcdef"
    assert gemini.DEFAULT_MODEL in req["url"] and req["url"].startswith("https://generativelanguage.googleapis.com/")
    text = json.dumps(req["body"])
    assert "my chosen note text" in text and "Secret med" not in text and "do not send me" not in text
    db.set("ai.model", "some-paid-model")
    assert g.model() == gemini.DEFAULT_MODEL               # only free-tier models allowed


def test_parse_reminder_validated(db):
    g, h = make(db, '{"title": "Call mom", "due": "2026-12-04 15:00", "repeat": "none"}')
    g.set_key("AIzaSyTESTKEY1234567890abcdef")
    db.set("ai.enabled", True)
    r = g.parse_reminder("remind me Friday 3pm to call mom", now=datetime(2026, 12, 3, 1, 0))
    assert r == {"title": "Call mom", "due": "2026-12-04 15:00", "repeat": "none", "past": False}
    assert h.sent[0]["body"]["generationConfig"]["responseMimeType"] == "application/json"
    h.reply = '{"title": "x", "due": "garbage", "repeat": "hourly"}'
    with pytest.raises(gemini.AIError):
        g.parse_reminder("x")
    h.reply = '```json\n{"title": "Gym", "due": "2026-12-05 07:00", "repeat": "yearly"}\n```'
    assert g.parse_reminder("gym", now=datetime(2026, 12, 3))["repeat"] == "none"


@pytest.mark.parametrize("status,words", [(429, "limit"), (403, "key"), (404, "model")])
def test_ai_errors_are_friendly(db, status, words):
    g, _ = make(db, status=status)
    g.set_key("AIzaSyTESTKEY1234567890abcdef")
    db.set("ai.enabled", True)
    with pytest.raises(gemini.AIError, match=words):
        g.tidy("x")


def test_ai_offline(db):
    g, _ = make(db, offline=True)
    g.set_key("AIzaSyTESTKEY1234567890abcdef")
    db.set("ai.enabled", True)
    with pytest.raises(gemini.AIError, match="internet"):
        g.draft("x")


def test_scopes_are_minimal_per_feature():
    assert google_auth.scopes_for(["calendar"]) == ["https://www.googleapis.com/auth/calendar.app.created"]
    assert google_auth.scopes_for(["notes", "backup"]) == ["https://www.googleapis.com/auth/drive.file"]
    allscopes = set(google_auth.SCOPES.values())
    assert not any(s.endswith("/auth/drive") or s.endswith("/auth/calendar") for s in allscopes)


def test_sign_in_loopback_pkce_and_token_protected(db):
    sent = {}

    def fake_http(method, url, data=None, headers=None, **kw):
        sent["token_req"] = urllib.parse.parse_qs(data.decode())
        return {"access_token": "AT", "refresh_token": "RT-secret", "expires_in": 3600,
                "scope": google_auth.SCOPES["drive"]}

    a = google_auth.GoogleAuth(db, http=fake_http)
    with pytest.raises(ValueError):
        a.set_client("not-a-client-id")
    a.set_client("123-abc.apps.googleusercontent.com", "GOCSPX-x")

    def browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert q["code_challenge_method"] == ["S256"] and q["scope"] == [google_auth.SCOPES["drive"]]
        redirect = q["redirect_uri"][0]
        assert redirect.startswith("http://127.0.0.1:")
        threading.Thread(target=lambda: urllib.request.urlopen(
            redirect + "/?" + urllib.parse.urlencode({"code": "C0DE", "state": q["state"][0]}), timeout=5).read(),
            daemon=True).start()

    scopes = a.sign_in(["notes"], timeout=10, open_browser=browser)
    assert google_auth.SCOPES["drive"] in scopes and a.signed_in() and a.has_feature("backup")
    assert sent["token_req"]["code"] == ["C0DE"] and "code_verifier" in sent["token_req"]
    assert "RT-secret" not in json.dumps(db.get(google_auth.TOKEN_KEY))
    assert a.access_token() == "AT"
    a.sign_out()
    assert not a.signed_in()


def test_secretstore_roundtrip():
    s = secretstore.protect("hello")
    assert secretstore.unprotect(s) == "hello" and "hello" not in s
