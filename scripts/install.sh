#!/bin/sh
# ScreenBridge installer for the R36S (Arch-R; should also work on ArkOS/ROCKNIX-like systems).
#
# Non-destructive by design:
#   * installs only into /storage/screenbridge (user data partition)
#   * never edits existing system files; every file it creates is listed by
#     uninstall.sh and removed there
#   * installs packages only after asking (or with --deps)
#
# Usage: sh install.sh [--yes] [--deps] [--no-deps] [--ports] [--no-ports] [--service] [--no-service] [--prefix DIR]
set -e

PREFIX=/storage/screenbridge
[ -d /storage ] || PREFIX="$HOME/screenbridge"
PORTS_DIR=/storage/roms/ports
UNIT=/etc/systemd/system/screenbridge.service
YES=0; DEPS=ask; PORTS=ask; SERVICE=ask

while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) YES=1 ;;
    --deps) DEPS=yes ;; --no-deps) DEPS=no ;;
    --ports) PORTS=yes ;; --no-ports) PORTS=no ;;
    --service) SERVICE=yes ;; --no-service) SERVICE=no ;;
    --prefix) shift; PREFIX="$1" ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac
  shift
done

ask() { # ask "question" default(y/n) -> returns 0 for yes
  if [ "$YES" = 1 ]; then [ "$2" = y ]; return; fi
  printf "%s [%s] " "$1" "$( [ "$2" = y ] && echo Y/n || echo y/N )"
  read -r a || a=""
  [ -z "$a" ] && a="$2"
  case "$a" in y|Y|s|S|yes|sim) return 0 ;; *) return 1 ;; esac
}

SRC="$(cd "$(dirname "$0")/.." && pwd)"
echo "== ScreenBridge installer"
[ "$(uname -s)" = Linux ] || { echo "This installer runs on the console (Linux)."; exit 1; }
command -v python3 >/dev/null || { echo "python3 not found. On Arch-R: pacman -S python"; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { echo "python3 >= 3.8 required"; exit 1; }
[ "$(id -u)" = 0 ] || echo "WARNING: not root. DRM capture and uinput need root (Arch-R's default user is root)."

# 1. files
if [ "$SRC" != "$PREFIX" ]; then
  echo "-> copying to $PREFIX"
  mkdir -p "$PREFIX"
  if [ -f "$PREFIX/config/screenbridge.conf" ]; then
    cp "$PREFIX/config/screenbridge.conf" /tmp/screenbridge.conf.keep
  fi
  for d in server client config scripts docs tests README.md LICENSE; do
    rm -rf "${PREFIX:?}/$d"
    cp -r "$SRC/$d" "$PREFIX/"
  done
  if [ -f /tmp/screenbridge.conf.keep ]; then
    mv /tmp/screenbridge.conf.keep "$PREFIX/config/screenbridge.conf"
    echo "   kept your existing config/screenbridge.conf"
  fi
fi
chmod +x "$PREFIX"/scripts/*.sh

# 2. JPEG encoder
have_tj() { python3 - <<'EOF'
import sys
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
try:
    import ctypes, ctypes.util
    ctypes.CDLL(ctypes.util.find_library("turbojpeg") or "libturbojpeg.so.0")
except OSError:
    try:
        import PIL  # noqa
    except ImportError:
        sys.exit(1)
EOF
}
if have_tj; then
  echo "-> JPEG encoder: ok"
else
  echo "-> No JPEG encoder found (need libturbojpeg or python Pillow)."
  if command -v pacman >/dev/null; then
    if [ "$DEPS" = yes ] || { [ "$DEPS" = ask ] && ask "Install libjpeg-turbo with pacman now?" y; }; then
      pacman -S --needed --noconfirm libjpeg-turbo
    fi
  else
    echo "   Install libjpeg-turbo (libturbojpeg.so.0) or python3-pillow with your package manager."
  fi
fi

# 3. uinput module (for remote touch/mouse). Loading a module is not persistent.
if [ ! -e /dev/uinput ]; then
  modprobe uinput 2>/dev/null && echo "-> loaded uinput module" || echo "-> /dev/uinput unavailable: remote input disabled (streaming still works)"
fi

# 4. Ports entry (start/stop from the console menu)
if [ -d "$PORTS_DIR" ] && { [ "$PORTS" = yes ] || { [ "$PORTS" = ask ] && ask "Add 'ScreenBridge' to the Ports menu (start/stop toggle)?" y; }; }; then
  cat >"$PORTS_DIR/ScreenBridge.sh" <<EOF
#!/bin/sh
# Added by ScreenBridge installer. Toggles the ScreenBridge server.
if [ -f /tmp/screenbridge.pid ] && kill -0 "\$(cat /tmp/screenbridge.pid)" 2>/dev/null; then
  sh "$PREFIX/scripts/stop.sh"
else
  setsid sh "$PREFIX/scripts/start.sh" </dev/null >/dev/null 2>&1 &
  sleep 2
fi
EOF
  chmod +x "$PORTS_DIR/ScreenBridge.sh"
  echo "-> Ports entry: $PORTS_DIR/ScreenBridge.sh (refresh the game list to see it)"
fi

# 5. Optional autostart service
if command -v systemctl >/dev/null && { [ "$SERVICE" = yes ] || { [ "$SERVICE" = ask ] && ask "Start ScreenBridge automatically at boot (systemd)?" n; }; }; then
  cat >"$UNIT" <<EOF
# Added by ScreenBridge installer (remove with scripts/uninstall.sh)
[Unit]
Description=ScreenBridge screen mirroring server
After=network.target

[Service]
Type=simple
WorkingDirectory=$PREFIX/server
ExecStart=/usr/bin/env python3 -m screenbridge
Restart=on-failure
RestartSec=3
Nice=10

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now screenbridge
  echo "-> service enabled: systemctl status screenbridge"
fi

IP="$(ip -4 -o addr show 2>/dev/null | awk '!/ lo /{split($4,a,"/"); print a[1]; exit}')"
echo
echo "Installed in $PREFIX"
echo "Start:        sh $PREFIX/scripts/start.sh      (or Ports > ScreenBridge)"
echo "Diagnostics:  sh $PREFIX/scripts/diagnostics.sh"
echo "Open on PC/iPad: http://${IP:-<console-ip>}:8090/"
