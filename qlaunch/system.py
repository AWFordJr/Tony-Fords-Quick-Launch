"""Windows bits: open things, start with Windows, clipboard-free helpers. All optional and local."""
import os
import shlex
import subprocess
import sys
import webbrowser

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "TonyFordsQuickLaunch"


def open_item(kind, target, args=""):
    """Open a saved menu item. Raises with a friendly message if it can't."""
    target = (target or "").strip().strip('"')
    if kind == "link":
        if not target:
            raise ValueError("This link is empty.")
        if "://" not in target and not target.startswith("mailto:"):
            target = "https://" + target
        webbrowser.open(target)
        return
    if kind in ("folder", "file", "program"):
        if not os.path.exists(target):
            raise FileNotFoundError(f"I can't find:\n{target}\n\nIt may have been moved or deleted.")
        if kind == "program" and args.strip():
            argv = [target] + (shlex.split(args, posix=False) if sys.platform == "win32" else shlex.split(args))
            subprocess.Popen(argv, cwd=os.path.dirname(target) or None, close_fds=True)
            return
        if sys.platform == "win32":
            os.startfile(target)            # noqa: the normal Windows "double-click" open
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
        return
    raise ValueError(f"Can't open a {kind} item directly.")


def exe_path():
    if getattr(sys, "frozen", False):
        return sys.executable
    return None


def startup_enabled():
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_startup(on: bool):
    """Adds/removes the app from 'start when I sign in to Windows' (current user only)."""
    if sys.platform != "win32":
        raise OSError("Only on Windows.")
    import winreg
    exe = exe_path()
    if on and not exe:
        raise OSError("Start with Windows works from the .exe version.")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, f'"{exe}" --minimized')
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass
