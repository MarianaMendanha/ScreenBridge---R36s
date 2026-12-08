#!/bin/sh
# Removes everything install.sh created. Packages installed via pacman are kept
# (other software may use libjpeg-turbo); remove them yourself if you want.
PREFIX="${1:-/storage/screenbridge}"
sh "$PREFIX/scripts/stop.sh" 2>/dev/null
if [ -f /etc/systemd/system/screenbridge.service ]; then
  systemctl disable --now screenbridge 2>/dev/null
  rm -f /etc/systemd/system/screenbridge.service
  systemctl daemon-reload
  echo "removed systemd service"
fi
if grep -q "ScreenBridge installer" /storage/roms/ports/ScreenBridge.sh 2>/dev/null; then
  rm -f /storage/roms/ports/ScreenBridge.sh && echo "removed Ports entry"
fi
printf "Delete %s (including your config)? [y/N] " "$PREFIX"
read -r a
case "$a" in y|Y|s|S) rm -rf "$PREFIX" && echo "removed $PREFIX" ;; *) echo "kept $PREFIX" ;; esac
rm -f /tmp/screenbridge.pid /tmp/screenbridge.log
