#!/bin/bash
# Removes everything install.sh created. Packages installed by the package
# manager are kept (other software may use them).
if [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1; then exec sudo bash "$0" "$@"; fi
PREFIX="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
export PYTHONPATH="$PREFIX/server"
python3 -m screenbridge.ingame off >/dev/null 2>&1  # RetroArch's command port back as it was, rule removed
python3 -m screenbridge.ctl stop >/dev/null 2>&1
python3 -m screenbridge.ctl autostart off 2>/dev/null
python3 -m screenbridge.cover remove 2>/dev/null
if [ -f "$PREFIX/.installed-files" ]; then
  while read -r f; do
    grep -q "ScreenBridge — menu entry" "$f" 2>/dev/null && rm -f "$f" && echo "removed $f"
  done < "$PREFIX/.installed-files"
fi
printf "Delete %s (including your settings)? [s/N] " "$PREFIX"
read -r a
case "$a" in y|Y|s|S) rm -rf "$PREFIX" && echo "removed $PREFIX" ;; *) echo "kept $PREFIX" ;; esac
rm -f /tmp/screenbridge.pid /tmp/screenbridge.log
rm -rf "${HOME:-/root}/.cache/screenbridge"  # games list and covers of Jogos multiplayer (rebuilt by the menu)
