"""Keeps the person's own secrets (Google sign-in tokens, their AI Studio key) on this PC only.

On Windows they're encrypted with DPAPI (CryptProtectData), so only this Windows user on this PC
can read them. Nothing secret ships inside the app."""
import base64
import ctypes
import sys


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    from ctypes import wintypes  # noqa: F401
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    inp = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    entropy_b = b"TonyFord-QuickLaunch"
    ebuf = ctypes.create_string_buffer(entropy_b, len(entropy_b))
    ent = _Blob(len(entropy_b), ctypes.cast(ebuf, ctypes.POINTER(ctypes.c_char)))
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, ctypes.byref(ent), None, None, 0x01, ctypes.byref(out))  # UI_FORBIDDEN
    if not ok:
        raise OSError("Windows couldn't protect/unprotect the secret.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(text: str) -> str:
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode()
        except Exception:
            pass
    return "plain:" + base64.b64encode(raw).decode()     # dev boxes only (or if DPAPI fails)


def unprotect(stored: str) -> str:
    if not stored:
        return ""
    kind, _, b = stored.partition(":")
    data = base64.b64decode(b)
    if kind == "dpapi":
        return _dpapi(data, False).decode("utf-8")
    if kind == "plain":
        return data.decode("utf-8")
    raise ValueError("unknown secret format")


def is_protected(stored: str) -> bool:
    return (stored or "").startswith("dpapi:")


def mask(secret: str) -> str:
    return "" if not secret else (secret[:4] + "…" + secret[-4:] if len(secret) > 10 else "••••")
