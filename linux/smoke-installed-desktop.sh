#!/bin/sh
# Run installed native desktop acceptance under a disposable HOME.
# Usage: sh linux/smoke-installed-desktop.sh /absolute/path/screenshot.png
set -eu
[ "$#" -eq 1 ] || { echo "Usage: $0 /absolute/path/screenshot.png" >&2; exit 2; }
case "$1" in
    /*) screenshot=$1 ;;
    *) echo 'An absolute screenshot path is required.' >&2; exit 2 ;;
esac
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM
unset PYTHONPATH PYTHONHOME
export HOME="$scratch/home" XDG_CONFIG_HOME="$scratch/config"
export XDG_CACHE_HOME="$scratch/cache" XDG_DATA_HOME="$scratch/data"
export XDG_RUNTIME_DIR="$scratch/runtime" QT_QPA_PLATFORM=offscreen
mkdir -p "$HOME" "$XDG_RUNTIME_DIR" "$scratch/project"
chmod 700 "$XDG_RUNTIME_DIR"
prefix="$HOME/.local"
venv="$prefix/share/wengold-venv"
installed="$prefix/share/wengold"
launcher="$prefix/bin/wengold"
shortcut="$prefix/share/applications/wengold.desktop"

printf 'module rocky_smoke(input logic clk); endmodule\n' > "$scratch/project/rocky_smoke.sv"
sh "$source_dir/install-desktop.sh" --prefix "$prefix"
test -x "$launcher"
test -x "$venv/bin/python"
test -f "$shortcut"
grep -q -- 'desktop --native' "$shortcut"
cd "$scratch"
"$launcher" --version
"$launcher" doctor > doctor.log
cat doctor.log
grep -Eq 'pyslang[[:space:]]+installed' doctor.log
PYTHONPATH="$installed" "$venv/bin/python" - "$installed" <<'PY'
import sys
from pathlib import Path
import wengold
from PyQt6.QtWidgets import QApplication
assert Path(wengold.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
assert QApplication is not None
PY
PYTHONPATH="$installed" timeout 60s "$venv/bin/python" -m wengold.native \
    "$scratch/project" --screenshot "$screenshot"
"$venv/bin/python" - "$screenshot" <<'PY'
import sys
from PyQt6.QtGui import QImage
image = QImage(sys.argv[1])
assert not image.isNull(), "installed app did not render a readable screenshot"
assert image.width() >= 320 and image.height() >= 240, image.size()
print(f"Installed native Qt window rendered: {image.width()}x{image.height()}")
PY
sh "$source_dir/uninstall.sh" --prefix "$prefix"
test ! -e "$launcher"
test ! -e "$shortcut"
test ! -e "$venv"
test ! -e "$installed"
