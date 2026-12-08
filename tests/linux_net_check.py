"""Real-network check of the cable mode (Linux + root; run in a privileged container).

A veth pair stands in for the cable: one end (sb0) is the console, the other
(pc0, in its own network namespace) is the PC/iPad. Checks, with the real
kernel, real `ip` commands and a real DHCP client (busybox udhcpc):

* "Cabo de rede" mode waits, then gives the console 10.44.0.1 on a direct cable;
* the PC side gets 10.44.0.10 from the console's DHCP, with no router/DNS;
* the PC reaches the console over the cable (ping + HTTP);
* pulling the cable removes everything the console added.

    docker run --rm --privileged --platform linux/arm64 -v "$PWD":/sb:ro python:3.12-slim \\
      sh -c "apt-get update -qq && apt-get install -y -qq iproute2 busybox >/dev/null && \\
             cd /sb && python3 tests/linux_net_check.py"
"""

import http.server
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.net import links, manager  # noqa: E402


def sh(cmd, check=True):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"{cmd}: {r.stderr.strip()}")
    return r.stdout + r.stderr


def setup():
    sh("ip netns del pc", check=False)
    sh("ip link del sb0", check=False)
    sh("ip netns add pc")
    sh("ip link add sb0 type veth peer name pc0")
    sh("ip link set pc0 netns pc")
    sh("ip link set sb0 up")
    sh("ip netns exec pc ip link set lo up")


def main():
    if os.geteuid() != 0:
        print("SKIP: needs root (privileged container)")
        return 0
    setup()
    # a veth is "virtual": tell the manager to treat sb0 as the USB-Ethernet adapter
    real_interfaces = links.interfaces

    def interfaces(root="/", ipv4=links.ipv4_of):
        out = [i for i in real_interfaces(root, ipv4) if i["name"] == "sb0"]
        for i in out:
            i["kind"] = "ethernet"
        return out
    links.interfaces = interfaces
    manager.DIRECT_AFTER = 1.0

    m = manager.ConnectionManager("wifi")
    m.tick()
    assert sh("ip -4 addr show dev sb0").count("inet ") == 0, "wifi mode must not touch the cable"
    ok, msg = m.set_mode("ethernet")
    assert ok, msg
    sh("ip netns exec pc ip link set pc0 up")  # plug the cable
    deadline = time.time() + 10
    while "sb0" not in m.owned and time.time() < deadline:
        m.tick()
        time.sleep(0.3)
    assert "sb0" in m.owned, "console did not take the direct-cable address"
    assert "inet 10.44.0.1/24" in sh("ip -4 addr show dev sb0")
    print("PASS: Cabo de rede: direct cable detected, console at 10.44.0.1")

    # the PC side asks for an address like Windows/macOS/iPad would
    script = "/tmp/sb_udhcpc.sh"  # udhcpc calls it with what the server offered
    with open(script, "w") as f:
        f.write('#!/bin/sh\n[ "$1" = bound ] && echo "LEASE ip=$ip mask=$subnet router=[$router] dns=[$dns]"\nexit 0\n')
    os.chmod(script, 0o755)
    out = sh(f"ip netns exec pc busybox udhcpc -i pc0 -n -q -f -t 5 -T 1 -s {script} 2>&1", check=False)
    assert "LEASE ip=10.44.0.10 mask=255.255.255.0 router=[] dns=[]" in out, out
    sh("ip netns exec pc ip addr add 10.44.0.10/24 dev pc0")
    m.tick()
    assert m.peers() == ["10.44.0.10"], m.peers()
    st = {o["id"]: o for o in m.status()["options"]}
    assert st["ethernet"]["state"] == "active" and "10.44.0.10" in st["ethernet"]["detail"], st["ethernet"]
    print("PASS: PC got 10.44.0.10 from the console's DHCP (no router, no DNS); status shows it")

    # the PC reaches the console's web server over the cable
    srv = http.server.HTTPServer(("10.44.0.1", 8090), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    assert "0% packet loss" in sh("ip netns exec pc ping -c 2 -W 1 10.44.0.1")
    page = sh("ip netns exec pc busybox wget -q -O - http://10.44.0.1:8090/ 2>&1", check=False)
    srv.shutdown()
    assert "<" in page, page
    print("PASS: PC reaches the console over the cable (ping + HTTP)")

    # unplug: everything added goes away
    sh("ip netns exec pc ip link set pc0 down")
    time.sleep(0.5)
    m.tick()
    assert "sb0" not in m.owned
    assert "10.44.0.1" not in sh("ip -4 addr show dev sb0")
    m.close()
    print("PASS: cable pulled -> address and DHCP removed")
    sh("ip netns del pc", check=False)
    sh("ip link del sb0", check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
