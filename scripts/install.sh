#!/bin/bash
# ScreenBridge installer — one script for Arch R, ROCKNIX, AmberELEC, dArkOS,
# ArkOS and generic Linux handhelds. The OS is detected automatically
# (server/screenbridge/platforms.py); see docs/COMPATIBILITY.md.
#
# Non-destructive by design:
#   * installs into one folder (/storage/screenbridge or /opt/screenbridge)
#   * never edits existing system files; everything it creates is listed and
#     removed by uninstall.sh
#   * keeps everything in your config/ folder on updates (settings, PIN, friends, identity)
#   * installs packages only after asking (or with --deps)
#
# Usage: bash install.sh [--yes] [--deps|--no-deps] [--menu|--no-menu]
#                        [--service|--no-service] [--prefix DIR] [--quiet]
set -e

YES=0; DEPS=ask; MENU=ask; SERVICE=ask; PREFIX=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) YES=1 ;;
    --deps) DEPS=yes ;; --no-deps) DEPS=no ;;
    --menu|--ports) MENU=yes ;; --no-menu|--no-ports) MENU=no ;;
    --service) SERVICE=yes ;; --no-service) SERVICE=no ;;
    --prefix) shift; PREFIX="$1" ;;
    --quiet) ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac
  shift
done

if [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1; then
  exec sudo -E bash "$0" "$@"
fi

ask() { # ask "question" default(y/n)
  if [ "$YES" = 1 ]; then [ "$2" = y ]; return; fi
  printf "%s [%s] " "$1" "$( [ "$2" = y ] && echo S/n || echo s/N )"
  read -r a || a=""
  [ -z "$a" ] && a="$2"
  case "$a" in y|Y|s|S|yes|sim) return 0 ;; *) return 1 ;; esac
}

SRC="$(cd "$(dirname "$0")/.." && pwd)"
echo "== ScreenBridge $(cat "$SRC/VERSION" 2>/dev/null) installer"
[ "$(uname -s)" = Linux ] || { echo "Run this on the console (Linux)."; exit 1; }
command -v python3 >/dev/null || { echo "python3 not found - this firmware is not supported yet."; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' || { echo "python3 >= 3.7 required"; exit 1; }

plat() { PYTHONPATH="$SRC/server" python3 -m screenbridge.platforms "$1"; }
OS_NAME="$(plat name)"
[ -n "$PREFIX" ] || PREFIX="$(plat prefix)"
echo "-> system: $OS_NAME   install folder: $PREFIX"

# 1. files ---------------------------------------------------------------------
if [ "$SRC" != "$PREFIX" ]; then
  mkdir -p "$PREFIX"
  # Everything in config/ is yours and stays: settings, the PIN and paired devices, friends
  # and nickname (friends.json), this console's identity on the friends server (cloud.json,
  # cloud.install_id), the in-game invites rule (ingame.json), Jogos multiplayer choices...
  # Only the shipped defaults (*.default) come from the new version.
  KEEP="$(mktemp -d /tmp/screenbridge-keep.XXXXXX)"
  if [ -d "$PREFIX/config" ]; then
    cp -pR "$PREFIX/config/." "$KEEP/"
    rm -f "$KEEP"/*.default
  fi
  for d in server client config scripts docs tests README.md GUIA.md LICENSE VERSION; do
    [ -e "$SRC/$d" ] || continue
    rm -rf "${PREFIX:?}/$d"
    cp -r "$SRC/$d" "$PREFIX/"
  done
  find "$PREFIX" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
  for p in "$KEEP"/* "$KEEP"/.[!.]*; do
    [ -e "$p" ] || continue
    rm -rf "$PREFIX/config/$(basename "$p")"
    mv "$p" "$PREFIX/config/"
    echo "-> kept your config/$(basename "$p")"
  done
  rm -rf "$KEEP"
fi
[ -f "$PREFIX/config/screenbridge.conf" ] || cp "$PREFIX/config/screenbridge.conf.default" "$PREFIX/config/screenbridge.conf"
chmod +x "$PREFIX"/scripts/*.sh 2>/dev/null || true
P() { PYTHONPATH="$PREFIX/server" python3 -m "$@"; }

# 2. JPEG encoder (a copy for aarch64 ships with ScreenBridge) -------------------
if PYTHONPATH="$PREFIX/server" python3 -c "from screenbridge.streaming.encoder import create_encoder as c; c()" 2>/dev/null; then
  echo "-> JPEG encoder: ok"
else
  echo "-> no JPEG encoder for this CPU ($(uname -m))."
  if [ "$DEPS" != no ] && { [ "$DEPS" = yes ] || ask "Install libjpeg-turbo with the package manager?" y; }; then
    if command -v pacman >/dev/null; then pacman -S --needed --noconfirm libjpeg-turbo
    elif command -v apt-get >/dev/null; then apt-get install -y libturbojpeg0 || apt-get install -y libturbojpeg
    else echo "   no package manager: install libturbojpeg manually"; fi
  fi
fi

# 3. uinput (remote touch / mouse). Loading a module is not persistent. --------
[ -e /dev/uinput ] || { modprobe uinput 2>/dev/null && echo "-> loaded uinput module" || echo "-> /dev/uinput unavailable: remote touch disabled (mirroring still works)"; }

# 4. menu entries -----------------------------------------------------------------
LAUNCHER="$PREFIX/scripts/ScreenBridge.sh"
install_entry() { # dir
  local dst="$1/ScreenBridge.sh"
  # do not replace the launcher of a package the user copied there (it is identical anyway)
  if [ -f "$dst" ] && ! grep -q "ScreenBridge — menu entry" "$dst"; then
    echo "   $dst exists and is not ours - skipped"; return
  fi
  cp "$LAUNCHER" "$dst.tmp" && mv -f "$dst.tmp" "$dst"   # atomic: safe even if it is running
  chmod +x "$dst" 2>/dev/null || true
  echo "$dst" >> "$PREFIX/.installed-files"
  echo "-> menu entry: $dst"
}
if [ "$MENU" != no ] && { [ "$MENU" = yes ] || ask "Add ScreenBridge to the Ports/Tools menu?" y; }; then
  : > "$PREFIX/.installed-files"
  for d in $(plat ports); do install_entry "$d"; done
  T="$(plat tools)"; [ -n "$T" ] && install_entry "$T"
  P screenbridge.cover 2>/dev/null | sed 's/^/-> cover: /' || true
fi

# 5. optional autostart -------------------------------------------------------------
if [ "$SERVICE" != no ] && { [ "$SERVICE" = yes ] || ask "Start ScreenBridge automatically when the console boots?" n; }; then
  P screenbridge.ctl autostart on
fi

echo
echo "Installed in $PREFIX"
echo "Open:  Ports (or Tools) > ScreenBridge     - menu with QR code"
echo "Shell: python3 -m screenbridge.ctl status   (cd $PREFIX/server first)"
for u in $(P screenbridge.ctl status 2>/dev/null | python3 -c "import json,sys; print(' '.join(json.load(sys.stdin)['urls']))" 2>/dev/null); do
  echo "PC/iPad: $u"
done
