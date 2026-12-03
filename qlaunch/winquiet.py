"""Make sure no console window ever flashes when we start helper programs (ffmpeg) on Windows."""
import subprocess
import sys

_done = False


def install():
    global _done
    if _done or sys.platform != "win32":
        return
    _done = True
    CREATE_NO_WINDOW = 0x08000000
    orig = subprocess.Popen.__init__

    def patched(self, *a, **kw):
        kw["creationflags"] = kw.get("creationflags", 0) | CREATE_NO_WINDOW
        if kw.get("startupinfo") is None:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            kw["startupinfo"] = si
        orig(self, *a, **kw)

    subprocess.Popen.__init__ = patched
