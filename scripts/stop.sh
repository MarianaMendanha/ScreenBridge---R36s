#!/bin/bash
# Stop the ScreenBridge server (also stops the autostart service until next boot).
DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHONPATH="$DIR/server" python3 -m screenbridge.ctl stop
