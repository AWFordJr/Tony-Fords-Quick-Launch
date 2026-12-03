"""Where everything lives: %AppData%\\Tony Ford's AI Team\\Quick Launch."""
import os
import sys

from . import APP_DIRNAME, COMPANY_DIRNAME


def data_dir() -> str:
    override = os.environ.get("QL_DATA_DIR")            # used by tests
    if override:
        base = override
    elif sys.platform == "win32":
        base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming"),
                            COMPANY_DIRNAME, APP_DIRNAME)
    else:                                               # dev boxes only
        base = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                            COMPANY_DIRNAME, APP_DIRNAME)
    os.makedirs(base, exist_ok=True)
    return base


def file_in_data(name: str) -> str:
    return os.path.join(data_dir(), name)


def backups_dir() -> str:
    p = os.path.join(data_dir(), "backups")
    os.makedirs(p, exist_ok=True)
    return p


def resource_path(rel: str) -> str:
    """Path to a bundled file (works from source and from the PyInstaller exe)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)
