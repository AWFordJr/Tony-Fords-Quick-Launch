"""Optional AI helper using Google's Gemini API on the FREE tier (off by default).

- The person pastes their OWN free Google AI Studio key. It's stored only on this PC, protected
  with Windows DPAPI. No key ships with the app.
- Only the text the person chooses is sent (a note they ask about, or the line they typed).
  Meds are never sent.
- Answers are suggestions: nothing is saved until the person confirms it.
"""
import json
import re
from datetime import datetime

from . import net, secretstore
from .reminders import REPEAT_LABELS, parse_dt

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Free-tier text models (Google AI Studio "Free of charge" rows). Flash-Lite has the most free requests a day.
FREE_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash"]
DEFAULT_MODEL = FREE_MODELS[0]
KEY_SETTING = "secret.gemini_key"
MAX_CHARS = 20000

WHAT_IS_SENT = (
    "What gets sent to Google: only the text you pick each time you press an AI button (the note you ask me "
    "to summarize or tidy up, or the line you type for a reminder), plus a short instruction telling the AI "
    "what to do. Nothing is sent on its own, in the background, or without you pressing a button. "
    "Your meds, other notes, links, reminders and settings are never sent.\n\n"
    "It goes straight from this PC to Google's Gemini service with YOUR key. It doesn't go to me. "
    "On Google's free tier, Google may keep what you send and use it to improve their products, and people "
    "at Google may read it, so please don't send passwords, health details or anything private. "
    "Google's own terms apply. AI can get things wrong, so check what it gives you before you save it.")


class AIError(Exception):
    pass


class Gemini:
    def __init__(self, db, http=net.request):
        self.db = db
        self.http = http

    # ----- key -----
    def key(self):
        s = self.db.get(KEY_SETTING)
        if not s:
            return ""
        try:
            return secretstore.unprotect(s)
        except Exception:
            return ""

    def set_key(self, key):
        key = (key or "").strip()
        if not key:
            self.db.delete_setting(KEY_SETTING)
            return
        if len(key) < 20 or " " in key:
            raise ValueError("That doesn't look like a Google AI Studio API key.")
        self.db.set(KEY_SETTING, secretstore.protect(key))

    def enabled(self):
        return bool(self.db.get("ai.enabled", False)) and bool(self.key())

    def model(self):
        m = self.db.get("ai.model", DEFAULT_MODEL)
        return m if m in FREE_MODELS else DEFAULT_MODEL

    # ----- call -----
    def _generate(self, prompt, text, json_mode=False):
        if not self.enabled():
            raise AIError("The AI helper is off. Turn it on and add your free key in Settings.")
        text = text or ""
        if not text.strip():
            raise AIError("There's no text to send.")
        if len(text) > MAX_CHARS:
            raise AIError(f"That's too long for the helper (over {MAX_CHARS:,} characters).")
        body = {"contents": [{"role": "user", "parts": [{"text": prompt + "\n\n---\n" + text}]}],
                "generationConfig": {"temperature": 0.3, "maxOutputTokens": 2048}}
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        try:
            r = self.http("POST", API.format(model=self.model()), json_body=body,
                          headers={"x-goog-api-key": self.key()}, timeout=60)
        except net.Offline:
            raise AIError("I couldn't reach Google. Check your internet and try again.")
        except net.HttpError as e:
            if e.status == 429:
                raise AIError("The free daily/minute limit was reached. Try again a bit later.")
            if e.status in (400, 401, 403):
                raise AIError("Google didn't accept the key. Check it in Settings.")
            if e.status == 404:
                raise AIError("That AI model isn't available on your free key. Pick another in Settings.")
            raise AIError(f"Google returned an error ({e.status}).")
        try:
            parts = r["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()
        except (KeyError, IndexError, TypeError):
            raise AIError("The AI didn't send back an answer (it may have been blocked). Try different wording.")

    def summarize(self, text):
        return self._generate("Summarize this note in a few short bullet points, in plain words. "
                              "Reply with only the summary.", text)

    def tidy(self, text):
        return self._generate("Rewrite this note so it is clear and well organized, fixing spelling and grammar. "
                              "Keep the meaning and all the facts. Reply with only the rewritten note.", text)

    def draft(self, text):
        return self._generate("Help me write this. Turn these rough ideas into a short, friendly, clear note. "
                              "Reply with only the note.", text)

    def parse_reminder(self, text, now=None):
        """Plain words -> {"title","due","repeat"}. Always validated here; the app shows it to confirm."""
        now = now or datetime.now()
        prompt = ("Turn the request into one reminder. Today is " + now.strftime("%A %Y-%m-%d %H:%M") +
                  " (local time). Reply ONLY with JSON: {\"title\": short text, \"due\": \"YYYY-MM-DD HH:MM\" "
                  "(24-hour local time, in the future), \"repeat\": one of " + json.dumps(list(REPEAT_LABELS)) +
                  "}. If no time is given use 09:00.")
        out = self._generate(prompt, text, json_mode=True)
        return validate_reminder(out, now)


def validate_reminder(out, now):
    try:
        m = re.search(r"\{.*\}", out, re.S)
        d = json.loads(m.group(0) if m else out)
    except (ValueError, AttributeError):
        raise AIError("The AI's answer wasn't readable. Try saying it another way.")
    title = str(d.get("title") or "").strip()[:200]
    if not title:
        raise AIError("The AI didn't find what to remind you about.")
    try:
        due = parse_dt(str(d.get("due", "")))
    except ValueError:
        raise AIError("The AI didn't give a time I can use.")
    repeat = d.get("repeat") if d.get("repeat") in REPEAT_LABELS else "none"
    return {"title": title, "due": due.strftime("%Y-%m-%d %H:%M"), "repeat": repeat,
            "past": due <= now.replace(second=0, microsecond=0)}
