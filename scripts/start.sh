#!/bin/sh
# Start ScreenBridge in the background (or foreground with -f).
# Usage: start.sh [-f] [extra server args...]
DIR="$(cd "$(dirname "$0")/.." && pwd)"
PIDFILE=/tmp/screenbridge.pid
LOG=/tmp/screenbridge.log

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "ScreenBridge already running (pid $(cat "$PIDFILE"))."
  exit 0
fi

FG=0
[ "$1" = "-f" ] && { FG=1; shift; }

cd "$DIR/server" || exit 1
if [ "$FG" = 1 ]; then
  exec python3 -m screenbridge "$@"
fi
nohup python3 -m screenbridge "$@" >"$LOG" 2>&1 &
echo $! >"$PIDFILE"
sleep 1
if kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "ScreenBridge started (pid $(cat "$PIDFILE")). Log: $LOG"
  grep -m1 "listening" "$LOG" 2>/dev/null
else
  echo "ScreenBridge failed to start:"; tail -n 20 "$LOG"; exit 1
fi
