"""Tiny HTTPS helper on the standard library (no extra packages)."""
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request


class Offline(Exception):
    """Couldn't reach the internet / Google. Nothing is lost; it will try again later."""


class HttpError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {str(body)[:300]}")
        self.status = status
        self.body = body


def _ctx():
    try:
        import certifi  # bundled if available
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def request(method, url, params=None, json_body=None, data=None, headers=None, timeout=30, raw=False):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
    headers = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
            body = r.read()
            if raw:
                return body
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        try:
            b = json.loads(e.read() or b"{}")
        except ValueError:
            b = {}
        raise HttpError(e.code, b)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise Offline(str(e))
