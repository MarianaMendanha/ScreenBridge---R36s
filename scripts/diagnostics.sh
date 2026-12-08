#!/bin/sh
# Read-only diagnostics. Changes nothing. Paste the output when reporting issues.
DIR="$(cd "$(dirname "$0")/.." && pwd)"
echo "== system"
uname -a
[ -f /etc/os-release ] && grep -E '^(NAME|VERSION|PRETTY_NAME)=' /etc/os-release
echo "cpu: $(grep -c ^processor /proc/cpuinfo 2>/dev/null) cores, governor: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null)"
free -m 2>/dev/null | head -2
echo
echo "== devices"
ls -l /dev/dri/ /dev/fb* /dev/uinput 2>&1
echo
echo "== libraries"
for l in libturbojpeg.so.0 libjpeg.so.8; do
  if ls /usr/lib/$l /usr/lib/*/$l >/dev/null 2>&1; then echo "[ok] $l"; else echo "[--] $l"; fi
done
python3 -c "import PIL; print('[ok] Pillow', PIL.__version__)" 2>/dev/null || echo "[--] Pillow (optional)"
echo
echo "== network"
ip -4 -o addr show 2>/dev/null | awk '{print $2, $4}'
echo
echo "== screenbridge probe"
cd "$DIR/server" && python3 -m screenbridge --diagnose
