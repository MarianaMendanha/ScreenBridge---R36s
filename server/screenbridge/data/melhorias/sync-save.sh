#!/bin/bash
# ScreenBridge: one save for two copies of a game (Pocket Native 0.6.5 and 0.7.5).
# sync-save.sh A B: the folder whose newest file is newer is copied over the other,
# after the other is kept as <folder>.anterior (the previous copy of that).
a="$1"; b="$2"
newest() { [ -d "$1" ] && find "$1" -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1 | cut -d. -f1; }
ta=$(newest "$a"); tb=$(newest "$b")
[ -z "$ta" ] && [ -z "$tb" ] && exit 0
if [ "${ta:-0}" -gt "${tb:-0}" ]; then src="$a"; dst="$b"; elif [ "${tb:-0}" -gt "${ta:-0}" ]; then src="$b"; dst="$a"; else exit 0; fi
mkdir -p "$(dirname "$dst")"
if [ -d "$dst" ]; then rm -rf "$dst.anterior"; cp -a "$dst" "$dst.anterior"; fi
rm -rf "$dst.novo" && cp -a "$src" "$dst.novo" && rm -rf "$dst" && mv "$dst.novo" "$dst"
echo "save: $src -> $dst"
