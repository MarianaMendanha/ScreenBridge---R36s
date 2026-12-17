#!/bin/bash
# ScreenBridge — menu entry for Ports / Tools.
#
# Opens the ScreenBridge menu on the console screen. If a "ScreenBridge" folder
# sits next to this file (the downloadable package), it installs or updates
# ScreenBridge from it first — so beginners only copy files to the SD card.
HERE="$(cd "$(dirname "$0")" && pwd)"

# ArkOS/dArkOS run menu scripts as user "ark" (passwordless sudo).
if [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1; then
  exec sudo -E bash "$0" "$@"
fi

say() { printf '%s\n' "$*"; [ -w /dev/tty1 ] && printf '%s\n' "$*" >/dev/tty1 2>/dev/null; }

find_app() {
  for d in /storage/screenbridge /opt/screenbridge "$HOME/screenbridge"; do
    if [ -f "$d/server/screenbridge/__init__.py" ]; then echo "$d"; return; fi
  done
}

APP="$(find_app)"
BUNDLE="$HERE/ScreenBridge"
if [ -f "$BUNDLE/VERSION" ] && { [ -z "$APP" ] || [ "$(cat "$BUNDLE/VERSION")" != "$(cat "$APP/VERSION" 2>/dev/null)" ]; }; then
  say "ScreenBridge: instalando versão $(cat "$BUNDLE/VERSION")..."
  if bash "$BUNDLE/scripts/install.sh" --yes --no-service --menu >/tmp/screenbridge-install.log 2>&1; then
    APP="$(find_app)"
    # The package was copied into $APP; remove it so the frontend does not list
    # its scripts as games. Only our own package folder (has VERSION + install.sh).
    if [ -n "$APP" ] && [ "$BUNDLE" != "$APP" ] && [ -f "$BUNDLE/scripts/install.sh" ]; then
      rm -rf "$BUNDLE"
    fi
  else
    APP="$(find_app)"
  fi
fi

if [ -z "$APP" ]; then
  say "ScreenBridge não está instalado. Veja /tmp/screenbridge-install.log"
  sleep 6
  exit 1
fi

cd "$APP/server" || exit 1
export PYTHONPATH="$APP/server"
# One game only: opening this port closes whatever emulator or menu was left on the screen.
python3 -c 'from screenbridge.library import close_other_games; close_other_games()'
python3 -m screenbridge.console_ui --start >>/tmp/screenbridge-menu.log 2>&1 || {
  say "O menu não abriu (veja /tmp/screenbridge-menu.log). Iniciando só a transmissão..."
  python3 -m screenbridge.ctl start
  sleep 4
}
