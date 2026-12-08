#!/bin/sh
# ScreenBridge desktop launcher for macOS / Linux.
cd "$(dirname "$0")" && exec python3 screenbridge_desktop.py "$@"
