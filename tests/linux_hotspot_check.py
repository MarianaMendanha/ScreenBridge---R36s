"""Checks the "Rede do console" NetworkManager commands against a real NetworkManager.

Needs Linux with NetworkManager + D-Bus running (a container is enough: there is
no Wi-Fi radio, so the network cannot come up, but nmcli still validates and
stores the AP connection exactly as ArkOS would). Run as root:

    docker run --rm -v "$PWD:/src" python:3.12-slim bash -c '
      apt-get update -qq && apt-get install -y -qq network-manager dbus >/dev/null &&
      mkdir -p /run/dbus && dbus-daemon --system --fork && (NetworkManager --no-daemon &) && sleep 3 &&
      python3 /src/tests/linux_hotspot_check.py'

What it proves: the `nmcli connection add` line is accepted and stores AP mode,
WPA2 password and 10.66.0.1/24; a failed `up` (no radio here) is reported and
the connection is deleted again, leaving NetworkManager as it was.
"""

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.net import hotspot  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""))


def nm(*args):
    r = subprocess.run(["nmcli", *args], capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def main():
    root = tempfile.mkdtemp()
    dev = os.path.join(root, "sys/devices/usb/net/wlan0")
    os.makedirs(os.path.join(dev, "wireless"))
    for f, v in (("type", "1"), ("carrier", "1"), ("uevent", "INTERFACE=wlan0"), ("address", "aa:bb:cc:dd:3f:2a")):
        with open(os.path.join(dev, f), "w") as fh:
            fh.write(v + "\n")
    os.makedirs(os.path.join(root, "sys/class/net"))
    os.symlink(dev, os.path.join(root, "sys/class/net/wlan0"))

    stored = {}

    def run(cmd, **kw):
        r = subprocess.run(cmd, **kw)
        if cmd[:3] == ["nmcli", "connection", "add"]:
            rc, out = nm("-g", "802-11-wireless.mode,802-11-wireless.ssid,802-11-wireless-security.key-mgmt,"
                               "ipv4.method,ipv4.addresses,connection.autoconnect,802-11-wireless.band",
                         "connection", "show", hotspot.NM_NAME)
            stored["props"] = out.splitlines() if rc == 0 else out
            rc, out = nm("-s", "-g", "802-11-wireless-security.psk", "connection", "show", hotspot.NM_NAME)
            stored["psk"] = out
        return r

    rc, before = nm("-t", "-f", "NAME", "connection", "show")
    check("NetworkManager answers", rc == 0, before)
    h = hotspot.Hotspot("ScreenBridge-3F2A", "kq7mzr4d", run=run, spawn=lambda c: stored.setdefault("spawn", c),
                        root=root, which=lambda n: "/usr/bin/" + n if n == "nmcli" else None,
                        sleep=lambda s: None, ipv4=lambda n: None)
    info = h.support()
    check("backend is NetworkManager", info["backend"] == "nm", str(info))
    ok, msg = h.start()
    props = stored.get("props")
    check("nmcli accepted the AP connection", isinstance(props, list), str(props))
    if isinstance(props, list):
        check("AP mode, name, WPA2, manual 10.66.0.1/24, no autoconnect, 2.4 GHz",
              props == ["ap", "ScreenBridge-3F2A", "wpa-psk", "manual", "10.66.0.1/24", "no", "bg"], str(props))
        check("password stored", stored.get("psk") == "kq7mzr4d", stored.get("psk", ""))
    check("no radio here: start reports the failure", not ok and "não aceitou" in msg, msg[:160])
    rc, after = nm("-t", "-f", "NAME", "connection", "show")
    check("connection deleted again", hotspot.NM_NAME not in after, after)
    check("asked NetworkManager to reconnect", stored.get("spawn", [None])[0] == "nmcli", str(stored.get("spawn")))
    print(f"{sum(results)}/{len(results)} PASS")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
