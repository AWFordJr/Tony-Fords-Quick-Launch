#!/usr/bin/env bash
# Cross-builds the Windows .exe on Linux with Wine + Windows Python + PyInstaller (all free).
# Toolchain lives in ../_toolchain/winpy312 (see ../_toolchain/README-toolchain.txt).
#   ./tools/build_exe.sh            -> TonyFords-QuickLaunch-<ver>-DRAFT.exe  (preview)
#   ./tools/build_exe.sh --release  -> refuses while the agreement is still a DRAFT
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
TOOL="$HERE/../_toolchain/winpy312"
export WINEDEBUG=-all WINEPREFIX="${WINEPREFIX:-$HOME/.wine-apps}"
VER=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$HERE/qlaunch/__init__.py")
DRAFT=$(sed -n 's/^AGREEMENT_IS_DRAFT = \(.*\)/\1/p' "$HERE/qlaunch/agreement.py")
NAME="TonyFords-QuickLaunch-$VER"
if [ "${1:-}" = "--release" ]; then
  if [ "$DRAFT" != "False" ]; then echo "REFUSING: agreement is still a DRAFT. Tony must approve the wording first."; exit 2; fi
else
  NAME="$NAME-DRAFT"
fi
OUT="$HERE/release"; WORK="$HERE/../_toolchain/pyi-work-quicklaunch"
mkdir -p "$OUT" "$WORK"
if [ -e "$OUT/$NAME.exe" ]; then            # never overwrite an old build: keep it with a time stamp
  mv "$OUT/$NAME.exe" "$OUT/$NAME.exe.old-$(date +%Y%m%d-%H%M%S)"
  [ -e "$OUT/$NAME.exe.sha256" ] && mv "$OUT/$NAME.exe.sha256" "$OUT/$NAME.exe.sha256.old-$(date +%Y%m%d-%H%M%S)"
fi
cd "$HERE"
wine "$TOOL/python.exe" -m PyInstaller --noconfirm --clean --onefile --noconsole \
  --name "$NAME" --icon "$(winepath -w "$HERE/assets/app.ico")" \
  --distpath "$OUT" --workpath "$WORK" --specpath "$WORK" \
  --add-data "$HERE/assets;assets" --add-data "$HERE/CREDITS.txt;." --add-data "$HERE/LICENSE.txt;." \
  --hidden-import tkinter --hidden-import PIL._tkinter_finder --hidden-import pystray._win32 \
  --hidden-import certifi --collect-data certifi \
  --exclude-module yt_dlp --exclude-module pytest --exclude-module numpy \
  run_app.py
ls -la "$OUT/$NAME.exe"
( cd "$OUT" && sha256sum "$NAME.exe" > "$NAME.exe.sha256" && cat "$NAME.exe.sha256" )
