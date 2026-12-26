"""The 3DS local wireless of Pocket Native between friends who only meet through the friends
server (no Tailscale, no shared network): each friend gets a local stand-in address
(127.0.0.N, listed in wireless_peers by pnpeers), and what Pocket Native sends there goes
through the hub's session socket to the friend's console, which hands it to its own Pocket
Native. Each console runs the game itself; only the wireless packets travel.

    python3 -m screenbridge.pnrelay FRIEND_ID:127.0.0.N [...]

Linux: an OUTPUT DNAT rule (tagged "screenbridge-pn") sends 127.0.0.N:24880 to this process
on 127.0.0.1:24890+; its answers go back to Pocket Native through the same conntrack entry,
so they arrive from 127.0.0.N:24880. The rules go away when the game closes.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time

PN_PORT = 24880
FIRST_LOCAL = 24890
TAG = "screenbridge-pn"
LOG = "/tmp/pnrelay.log"


def stand_in(i: int) -> str:
    return f"127.0.0.{10 + i}"


def _log(msg: str) -> None:
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def nat(add: bool, addr: str, port: int) -> None:
    rule = ["-t", "nat", "OUTPUT", "-d", addr, "-p", "udp", "--dport", str(PN_PORT),
            "-m", "comment", "--comment", TAG, "-j", "DNAT", "--to-destination", f"127.0.0.1:{port}"]
    if add:
        nat(False, addr, port)          # never twice
        subprocess.run(["iptables", "-t", "nat", "-A"] + rule[2:], stderr=subprocess.DEVNULL)
    else:
        while subprocess.run(["iptables", "-t", "nat", "-D"] + rule[2:], stderr=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL).returncode == 0:
            pass


def pack(data: bytes) -> str:
    return json.dumps({"t": "pn", "d": base64.b64encode(data).decode()})


def unpack(text: str):
    try:
        m = json.loads(text)
    except ValueError:
        return None
    if not isinstance(m, dict):
        return None
    if m.get("t") == "pn":
        try:
            return base64.b64decode(m.get("d") or "")
        except ValueError:
            return None
    return m


class Link:
    """One friend: the UDP side here and the hub socket, reconnected while the game runs."""

    def __init__(self, cloud, fid: str, addr: str, port: int):
        self.cloud, self.fid, self.addr, self.port = cloud, fid, addr, port
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", port))
        self.udp.settimeout(1.0)
        self.ws = None
        self.stop = False
        self.sent = self.got = 0
        self.rtt = []

    def connect(self):
        r = self.cloud.call("POST", "/v1/link", {"to": self.fid})
        self.ws = self.cloud.socket(r["session"])
        _log(f"{self.fid}: ligado (sessão {r['session'][:10]}…)")

    def udp_to_hub(self):
        last_ping = 0.0
        while not self.stop:
            if time.monotonic() - last_ping > 10 and self.ws:
                last_ping = time.monotonic()
                try:
                    self.ws.send_text(json.dumps({"t": "pnping", "at": time.monotonic()}))
                except OSError:
                    pass
            try:
                data, src = self.udp.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if src[0] != "127.0.0.1" or not self.ws or len(data) > 3000:
                continue
            try:
                self.ws.send_text(pack(data))
                self.sent += 1
            except OSError:
                self.ws = None

    def hub_to_udp(self):
        while not self.stop:
            ws = self.ws
            if ws is None:
                try:
                    self.connect()
                except Exception as e:  # noqa: BLE001 - try again
                    _log(f"{self.fid}: sem ligação ({e})")
                    time.sleep(5)
                continue
            text = ws.recv_text()
            if text is None:
                self.ws = None
                time.sleep(1)
                continue
            m = unpack(text)
            if isinstance(m, bytes):
                try:
                    self.udp.sendto(m, ("127.0.0.1", PN_PORT))
                    self.got += 1
                except OSError:
                    pass
            elif isinstance(m, dict) and m.get("t") == "pnping":
                try:
                    ws.send_text(json.dumps({"t": "pnpong", "at": m.get("at")}))
                except OSError:
                    pass
            elif isinstance(m, dict) and m.get("t") == "pnpong":
                try:
                    self.rtt.append(round((time.monotonic() - float(m.get("at"))) * 1000))
                    _log(f"{self.fid}: ida e volta {self.rtt[-1]} ms (enviados {self.sent}, recebidos {self.got})")
                except (TypeError, ValueError):
                    pass

    def close(self):
        self.stop = True
        try:
            self.udp.close()
        except OSError:
            pass
        if self.ws:
            self.ws.close()


def game_running() -> bool:
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/comm", encoding="utf-8") as f:
                    if f.read().strip() == "pocket-native":
                        return True
            except OSError:
                pass
    return False


def run(pairs) -> int:
    from . import config as config_mod
    from .cloud import Cloud
    url = config_mod.hub_url(config_mod.load())
    if not url:
        _log("sem servidor de amigos")
        return 1
    cloud = Cloud(url, config_mod.PROJECT_ROOT / "config" / "cloud.json")
    links = []
    for i, (fid, addr) in enumerate(pairs):
        port = FIRST_LOCAL + i
        try:
            lk = Link(cloud, fid, addr, port)
        except OSError as e:
            _log(f"{fid}: porta {port} ocupada ({e})")
            continue
        nat(True, addr, port)
        links.append(lk)
        threading.Thread(target=lk.udp_to_hub, daemon=True).start()
        threading.Thread(target=lk.hub_to_udp, daemon=True).start()
    t0, gone = time.monotonic(), 0.0
    try:
        while time.monotonic() - t0 < 6 * 3600:
            time.sleep(2)
            if game_running():
                gone = 0.0
            elif time.monotonic() - t0 > 60:
                gone += 2
                if gone >= 10:
                    break
    finally:
        for lk in links:
            nat(False, lk.addr, lk.port)
            lk.close()
        _log("fim")
    return 0


def start(pairs) -> None:
    """From pnpeers, just before the game: one relay in the background (an old one stops)."""
    if not pairs:
        return
    stop_old()
    args = [sys.executable, "-m", "screenbridge.pnrelay"] + [f"{f}:{a}" for f, a in pairs]
    subprocess.Popen(args, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def stop_old() -> None:
    me = os.getpid()
    for pid in os.listdir("/proc"):
        if pid.isdigit() and int(pid) != me:
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = f.read().split(b"\0")
            except OSError:
                continue
            if b"screenbridge.pnrelay" in cmd and b"-m" in cmd:
                try:
                    os.kill(int(pid), 15)
                except OSError:
                    pass


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    pairs = [tuple(a.rsplit(":", 1)) for a in argv if ":" in a]
    if not pairs:
        print(__doc__)
        return 2
    return run(pairs)


if __name__ == "__main__":
    sys.exit(main())
