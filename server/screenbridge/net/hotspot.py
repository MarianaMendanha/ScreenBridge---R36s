"""The console's own Wi-Fi network ("Rede do console").

When the router keeps Wi-Fi devices apart (client/AP isolation, guest
networks, mesh "device isolation"), no address trick gets a packet from the
iPad to the console: the router itself drops it. The way around it is to not
use the router at all: the console's Wi-Fi adapter becomes an access point,
the iPad/phone/PC joins it and talks to the console directly, one hop.

Backends, picked by what the system has:

* iwd (Arch-R and other ROCKNIX-like systems): the same AP mode Arch-R's own
  ``wifictl`` uses for netplay. A profile in /var/lib/iwd/ap/<ssid>.ap,
  ``iwctl device X set-property Mode ap`` and ``iwctl ap X start-profile``.
  iwd gives itself 10.66.0.1 and hands out addresses (its own DHCP). If it
  does not (network configuration off), we add the address and run net/dhcp.py.
* NetworkManager (ArkOS, dArkOS): an AP connection made with nmcli
  (autoconnect off, deleted on stop) at 10.66.0.1, plus net/dhcp.py.

The console has one radio: while its own network is on it is off the home
Wi-Fi. Everything is runtime only: stop() switches back to the home network,
and a reboot does too (iwd's Mode and our AP profile/connection don't survive
it). No system file is edited.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shlex
import shutil
import subprocess
import time

from . import links
from .dhcp import DhcpServer

log = logging.getLogger("screenbridge.net.hotspot")

IP = "10.66.0.1"
NM_NAME = "ScreenBridge-Rede"
CHANNEL = 6
AP_DIR = "var/lib/iwd/ap"
PSK_CHARS = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: easy to type from the screen
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def make_credentials(mac: str = "") -> tuple[str, str]:
    """A network name that tells consoles apart (end of the Wi-Fi MAC) and an 8-letter password."""
    tail = re.sub(r"[^0-9a-fA-F]", "", mac)[-4:].upper() or "%04X" % secrets.randbelow(0x10000)
    return "ScreenBridge-" + tail, "".join(secrets.choice(PSK_CHARS) for _ in range(8))


def wifi_qr(ssid: str, psk: str) -> str:
    """Text for a QR code that the iPhone/iPad camera (and Android) offer to join."""
    esc = lambda s: re.sub(r'([\\;,:"])', r"\\\1", s)  # noqa: E731
    return f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(psk)};;"


def _spawn(cmd: list[str]) -> None:
    """Run in the background, detached: reconnecting to the home Wi-Fi can take
    a while and must not hold up the menu or the server's shutdown."""
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        log.warning("%s: %s", cmd[0], e)


class Hotspot:
    def __init__(self, ssid: str, psk: str, run=subprocess.run, spawn=_spawn, root: str = "/",
                 which=shutil.which, ipv4=links.ipv4_of, sleep=time.sleep, dhcp_factory=DhcpServer):
        self.ssid, self.psk = ssid, psk
        self.run, self.spawn, self.root, self.which = run, spawn, root, which
        self.ipv4, self.sleep, self.dhcp_factory = ipv4, sleep, dhcp_factory
        self.backend = ""
        self.iface = ""
        self.active = False
        self.prev = ""            # home network to go back to
        self.dhcp = None          # our DHCP server, when the backend does not run one
        self.own_addr = False     # we added IP to the interface

    # -- helpers ---------------------------------------------------------------
    def _sh(self, *cmd, timeout: float = 15) -> tuple[int, str]:
        try:
            r = self.run(list(cmd), capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as e:
            return 127, str(e)
        return r.returncode, _ANSI.sub("", (r.stdout or "") + (r.stderr or "")).strip()

    def _wifi_iface(self) -> str:
        for i in links.interfaces(self.root, self.ipv4):
            if i["kind"] == "wifi":
                return i["name"]
        return ""

    def _phy(self) -> str:
        p = os.path.join(self.root, "sys/class/net", self.iface, "phy80211")
        return os.path.basename(os.path.realpath(p)) if os.path.exists(p) else "phy0"

    def mac(self) -> str:
        try:
            with open(os.path.join(self.root, "sys/class/net", self._wifi_iface(), "address")) as f:
                return f.read().strip()
        except OSError:
            return ""

    # -- can this console do it? -----------------------------------------------
    def support(self) -> dict:
        """{"state": possible | unavailable, "backend", "reason"} — runs only read-only commands."""
        self.iface = self._wifi_iface()
        if not self.iface:
            return {"state": "unavailable", "backend": "", "reason": "Nenhum adaptador Wi-Fi na porta OTG."}
        if self.which("iwctl") and self._sh("pidof", "iwd", timeout=3)[0] == 0:
            self.backend = "iwd"
            rc, out = self._sh("iwctl", "adapter", self._phy(), "show", timeout=5)
            m = re.search(r"Supported\s*Modes\s+(.*)", out)
            if rc == 0 and m and not re.search(r"\bap\b", m.group(1)):
                return {"state": "unavailable", "backend": "iwd",
                        "reason": "O adaptador Wi-Fi deste console não cria redes (não tem modo AP)."}
        elif self.which("nmcli"):
            self.backend = "nm"
            rc, out = self._sh("nmcli", "-t", "-f", "WIFI-PROPERTIES.AP", "device", "show", self.iface, timeout=5)
            if rc == 0 and out.strip().lower().endswith(":no"):
                return {"state": "unavailable", "backend": "nm",
                        "reason": "O adaptador Wi-Fi deste console não cria redes (não tem modo AP)."}
        else:
            return {"state": "unavailable", "backend": "",
                    "reason": "Este sistema não tem iwd nem NetworkManager para criar a rede."}
        return {"state": "possible", "backend": self.backend,
                "reason": "O console cria a própria rede Wi-Fi (e sai da de casa enquanto isso)."}

    # -- on / off --------------------------------------------------------------------
    def start(self) -> tuple[bool, str]:
        info = self.support()
        if info["state"] != "possible":
            return False, info["reason"]
        ok, msg = self._start_iwd() if self.backend == "iwd" else self._start_nm()
        if not ok:
            return False, msg
        self.active = True
        # the backend should have given the console its address; if not, do it ourselves
        have = False
        for _ in range(8):
            have = self.ipv4(self.iface) == IP
            if have:
                break
            self.sleep(0.5)
        if not have:
            self.own_addr = self._sh("ip", "addr", "add", f"{IP}/24", "dev", self.iface)[0] == 0
        if self.backend == "nm" or not have:  # iwd hands out addresses only when it set the address itself
            try:
                self.dhcp = self.dhcp_factory(self.iface, IP).start()
            except OSError as e:
                log.warning("DHCP on %s: %s", self.iface, e)
        log.info("own network %s on %s (%s)", self.ssid, self.iface, self.backend)
        return True, f"Rede {self.ssid} criada"

    def _ap_profile(self) -> str:
        return os.path.join(self.root, AP_DIR, self.ssid + ".ap")

    def _start_iwd(self) -> tuple[bool, str]:
        rc, out = self._sh("iwctl", "station", self.iface, "show", timeout=5)
        m = re.search(r"Connected network\s+(.+)", out)
        self.prev = m.group(1).strip() if m else ""
        os.makedirs(os.path.dirname(self._ap_profile()), exist_ok=True)
        old = os.umask(0o077)
        try:
            with open(self._ap_profile(), "w") as f:
                f.write(f"[General]\nChannel={CHANNEL}\nDisableHT=true\n\n"
                        f"[Security]\nPassphrase={self.psk}\n\n"
                        f"[IPv4]\nAddress={IP}\nNetmask=255.255.255.0\nGateway={IP}\n")
        finally:
            os.umask(old)
        rc, out = self._sh("iwctl", "device", self.iface, "set-property", "Mode", "ap")
        if rc == 0:
            self.sleep(1.0)
            rc, out = self._sh("iwctl", "ap", self.iface, "start-profile", self.ssid, timeout=20)
        if rc != 0:
            self._stop_iwd()
            return False, "O adaptador não aceitou criar a rede: " + (out or "erro desconhecido")
        return True, ""

    def _start_nm(self) -> tuple[bool, str]:
        rc, out = self._sh("nmcli", "-t", "-f", "NAME,DEVICE", "connection", "show", "--active", timeout=5)
        for line in out.splitlines():
            name, _, dev = line.rpartition(":")
            if dev == self.iface and name:
                self.prev = name.replace("\\:", ":")
        self._sh("nmcli", "connection", "delete", NM_NAME, timeout=10)  # left over by a crash
        rc, out = self._sh("nmcli", "connection", "add", "type", "wifi", "ifname", self.iface, "con-name", NM_NAME,
                           "autoconnect", "no", "ssid", self.ssid,
                           "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg",
                           "802-11-wireless.channel", str(CHANNEL),
                           "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", self.psk,
                           "ipv4.method", "manual", "ipv4.addresses", f"{IP}/24", "ipv6.method", "ignore")
        if rc == 0:
            rc, out = self._sh("nmcli", "connection", "up", NM_NAME, timeout=40)
        if rc != 0:
            self._stop_nm()
            return False, "O adaptador não aceitou criar a rede: " + (out or "erro desconhecido")
        return True, ""

    def stop(self) -> None:
        if self.dhcp:
            self.dhcp.stop()
            self.dhcp = None
        if self.own_addr:
            self._sh("ip", "addr", "del", f"{IP}/24", "dev", self.iface)
            self.own_addr = False
        if self.backend == "iwd":
            self._stop_iwd()
        elif self.backend == "nm":
            self._stop_nm()
        if self.active:
            log.info("own network off; back to %s", self.prev or "the saved Wi-Fi")
        self.active = False

    def _stop_iwd(self) -> None:
        self._sh("iwctl", "ap", self.iface, "stop", timeout=10)
        self._sh("iwctl", "device", self.iface, "set-property", "Mode", "station", timeout=10)
        try:
            os.remove(self._ap_profile())
        except OSError:
            pass
        # iwd joins its known networks by itself in station mode; Arch-R's wifictl
        # also re-applies the network chosen in its settings, like after a boot
        if self.which("wifictl"):
            self.spawn(["wifictl", "connect"])
        elif self.prev:
            self.spawn(["sh", "-c", "sleep 2; iwctl station %s connect %s" % (shlex.quote(self.iface),
                                                                                shlex.quote(self.prev))])

    def _stop_nm(self) -> None:
        self._sh("nmcli", "connection", "down", NM_NAME, timeout=15)
        self._sh("nmcli", "connection", "delete", NM_NAME, timeout=10)
        self.spawn(["nmcli", "connection", "up", self.prev] if self.prev else ["nmcli", "device", "connect", self.iface])

    # -- who joined ------------------------------------------------------------------
    def clients(self) -> list[str]:
        """Addresses of devices on the console's network (ARP table + our DHCP leases)."""
        out = list(self.dhcp.clients) if self.dhcp else []
        try:
            with open(os.path.join(self.root, "proc/net/arp")) as f:
                next(f, None)
                for line in f:
                    p = line.split()
                    if len(p) >= 6 and p[5] == self.iface and p[2] != "0x0" and p[0] not in out:
                        out.append(p[0])
        except OSError:
            pass
        return out
