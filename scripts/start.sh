#!/bin/bash
# Start the ScreenBridge server.   start.sh      -> background (survives logout)
#                                  start.sh -f   -> foreground with log (debug)
DIR="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$DIR/server"
cd "$DIR/server" || exit 1
if [ "$1" = "-f" ]; then shift; exec python3 -m screenbridge "$@"; fi
python3 -m screenbridge.ctl start
python3 -m screenbridge.ctl status | grep -E '"(running|urls)"' -A1 | grep -v -- --
