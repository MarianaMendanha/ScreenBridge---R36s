#!/bin/sh
# Stop ScreenBridge (started by start.sh or by the systemd service).
PIDFILE=/tmp/screenbridge.pid
if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet screenbridge 2>/dev/null; then
  systemctl stop screenbridge && echo "ScreenBridge service stopped."
fi
if [ -f "$PIDFILE" ]; then
  PID="$(cat "$PIDFILE")"
  if kill "$PID" 2>/dev/null; then
    # SIGTERM lets the server destroy its virtual input devices cleanly.
    for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$PID" 2>/dev/null || break; sleep 0.2; done
    echo "ScreenBridge stopped."
  fi
  rm -f "$PIDFILE"
fi
