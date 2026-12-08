"""Connection modes: Wi-Fi (default), cable (USB-Ethernet) and USB cable (experimental).

* wifi      — nothing is touched. A USB-Ethernet adapter on a router still
              works, because the server answers on every interface.
* ethernet  — also handles a *direct* cable (no router): if the adapter's link
              is up but nobody gave it an address within a few seconds, the
              console takes 10.44.0.1/24 on it and answers DHCP there, so the
              PC/iPad gets an address by itself. Saved in [network] mode.
* usb       — the console becomes a USB network card (net/gadget.py) with
              10.55.x.1 and DHCP, plus 169.254.55.1 for a PC/iPad that only
              uses a link-local address on that kind of link. Never saved: it turns itself off if no
              PC/iPad connects within USB_WAIT seconds, on exit and on reboot.

Everything this module changes is runtime only (addresses it added, modules
it loaded) and is undone by close().
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time

from . import gadget as gadget_mod
from . import links
from .dhcp import DhcpServer

log = logging.getLogger("screenbridge.net")

MODES = {"wifi": "Wi-Fi", "ethernet": "Cabo de rede", "usb": "Cabo USB"}
ETH_IP = "10.44.0.1"
USB_IPS = ("10.55.0.1", "10.55.1.1")
USB_LINK_LOCAL = "169.254.55.1"  # reachable from a PC/iPad that skips DHCP on the USB link
DIRECT_AFTER = 8.0   # seconds of link-up without an address before acting
USB_WAIT = 60.0      # seconds for a PC/iPad to accept the USB cable mode


class ConnectionManager:
    def __init__(self, mode: str = "wifi", root: str = "/", run=subprocess.run, ipv4=links.ipv4_of,
                 clock=time.monotonic, dhcp_factory=DhcpServer, on_saved=None):
        self.mode = mode if mode in ("wifi", "ethernet") else "wifi"
        self.root, self.run, self.ipv4, self.clock = root, run, ipv4, clock
        self.dhcp_factory = dhcp_factory
        self.on_saved = on_saved          # callback(mode) to persist wifi/ethernet
        self.gadget: gadget_mod.UsbGadget | None = None
        self.usb_deadline = 0.0
        self.owned: dict[str, tuple] = {}  # iface -> (ip, dhcp server, [extra "ip/prefix"])
        self.no_ip_since: dict[str, float] = {}
        self.message = ""
        self.lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- background ----------------------------------------------------------
    def start(self) -> "ConnectionManager":
        self._thread = threading.Thread(target=self._loop, name="connection", daemon=True)
        self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._stop.wait(2.0):
            if self.mode != "wifi" or self.gadget:  # Wi-Fi mode: nothing to watch
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001 - never take the server down
                    log.warning("connection tick: %s", e)

    def close(self) -> None:
        self._stop.set()
        with self.lock:
            self._stop_usb()
            for iface in list(self.owned):
                self._release(iface)

    # -- actions ---------------------------------------------------------------
    def _sh(self, *cmd) -> bool:
        try:
            r = self.run(list(cmd), capture_output=True, text=True)
        except OSError as e:
            log.warning("%s: %s", cmd[0], e)
            return False
        if r.returncode != 0:
            log.warning("%s: %s", " ".join(cmd), (r.stderr or r.stdout).strip())
        return r.returncode == 0

    def _own(self, iface: str, ip: str, extra: tuple = ()) -> None:
        self._sh("ip", "link", "set", "dev", iface, "up")
        if not self._sh("ip", "addr", "add", f"{ip}/24", "dev", iface):
            self.message = f"Não foi possível dar o endereço {ip} a {iface}."
            return
        added = [a for a in extra if self._sh("ip", "addr", "add", a, "dev", iface)]
        try:
            srv = self.dhcp_factory(iface, ip).start()
        except OSError as e:
            srv = None
            log.warning("DHCP on %s: %s", iface, e)
        self.owned[iface] = (ip, srv, added)
        log.info("cable %s: console at %s", iface, ip)

    def _release(self, iface: str) -> None:
        ip, srv, extra = self.owned.pop(iface)
        if srv:
            srv.stop()
        for a in extra:
            self._sh("ip", "addr", "del", a, "dev", iface)
        self._sh("ip", "addr", "del", f"{ip}/24", "dev", iface)

    def _stop_usb(self) -> None:
        if self.gadget:
            for iface in [i for i in self.owned if i in self.gadget.ifaces]:
                self._release(iface)
            self.gadget.stop()
            self.gadget = None

    def set_mode(self, mode: str) -> tuple[bool, str]:
        if mode not in MODES:
            return False, f"modo desconhecido: {mode}"
        with self.lock:
            if mode == "usb":
                if self.gadget:
                    return True, "o modo cabo USB já está ligado"
                info = gadget_mod.support(self.root)
                if info["state"] != "possible":
                    return False, info["reason"]
                g = gadget_mod.UsbGadget(info, run=self.run, root=self.root)
                ok, msg = g.start()
                if not ok:
                    return False, msg
                self.gadget = g
                self.usb_deadline = self.clock() + USB_WAIT
                self.message = "Ligue o cabo de dados na porta OTG e no PC/iPad."
                self.tick()
                return True, msg
            self._stop_usb()
            if mode == "wifi":
                for iface in [i for i in self.owned]:
                    self._release(iface)
            self.mode = mode
            self.message = ""
            if self.on_saved:
                self.on_saved(mode)
            return True, f"Conexão: {MODES[mode]}"

    def tick(self) -> None:
        with self.lock:
            now = self.clock()
            ifs = {i["name"]: i for i in links.interfaces(self.root, self.ipv4)}
            # owned links that went away (cable pulled, gadget gone)
            for iface in list(self.owned):
                i = ifs.get(iface)
                gone = i is None or (i["kind"] == "ethernet" and (not i["carrier"] or self.mode != "ethernet"))
                if gone:
                    self._release(iface)
            if self.mode == "ethernet":
                for name, i in ifs.items():
                    if i["kind"] != "ethernet" or name in self.owned:
                        continue
                    if not i["carrier"] or i["ipv4"]:
                        self.no_ip_since.pop(name, None)  # unplugged, or a router gave an address
                        continue
                    since = self.no_ip_since.setdefault(name, now)
                    if now - since >= DIRECT_AFTER:
                        self._own(name, ETH_IP)
            if self.gadget:
                self.gadget.ifaces = self.gadget._find_ifaces()
                for n, iface in enumerate(self.gadget.ifaces[:len(USB_IPS)]):
                    if iface not in self.owned:
                        self._own(iface, USB_IPS[n], (f"{USB_LINK_LOCAL}/16",) if n == 0 else ())
                connected = self.gadget.state() == "configured" or any(
                    self.owned[i][1] and self.owned[i][1].clients for i in self.gadget.ifaces if i in self.owned)
                if connected:
                    self.usb_deadline = now + USB_WAIT  # keep it while in use
                elif now > self.usb_deadline:
                    self._stop_usb()
                    self.message = ("Nenhum PC/iPad conectou pelo cabo USB. O modo USB foi desligado e a porta "
                                    "OTG voltou ao normal.")

    # -- status ------------------------------------------------------------------
    def peers(self) -> list[str]:
        out = []
        for _ip, srv, _extra in self.owned.values():
            out += getattr(srv, "clients", []) if srv else []
        return out

    def prefer(self) -> str:
        """Which kind of address should be shown first (QR code)."""
        if self.gadget and self.owned:
            return "usb"
        if self.mode == "ethernet":
            return "ethernet"
        return "wifi"

    def extra_ips(self) -> list[str]:
        """Addresses ipv4_of() cannot see (second address on an owned link): the USB link-local one."""
        with self.lock:
            return [a.split("/")[0] for _ip, _srv, extra in self.owned.values() for a in extra]

    def status(self) -> dict:
        with self.lock:
            ifs = links.interfaces(self.root, self.ipv4)
            now = self.clock()
            active = "usb" if self.gadget else self.mode
            return {"mode": active, "saved_mode": self.mode, "message": self.message,
                    "links": ifs, "peers": self.peers(),
                    "options": [self._opt_wifi(ifs, active), self._opt_eth(ifs, active),
                                self._opt_usb(active, now)]}

    @staticmethod
    def _opt(id_, state, detail, active):
        """state: ready (works now) | possible (needs something) | unavailable.
        The chosen mode shows as active when ready, else as chosen (waiting)."""
        if active == id_ and state != "unavailable":
            state = "active" if state == "ready" else "chosen"
        return {"id": id_, "label": MODES[id_], "state": state, "detail": detail}

    def _opt_wifi(self, ifs, active):
        w = [i for i in ifs if i["kind"] == "wifi"]
        if any(i["ipv4"] for i in w):
            ip = next(i["ipv4"] for i in w if i["ipv4"])
            return self._opt("wifi", "ready", f"Conectado · {ip}", active)
        if w:
            return self._opt("wifi", "possible", "Adaptador Wi-Fi sem rede: conecte nas configurações do sistema.",
                             active)
        return self._opt("wifi", "unavailable", "Nenhum adaptador Wi-Fi na porta OTG.", active)

    def _opt_eth(self, ifs, active):
        e = [i for i in ifs if i["kind"] == "ethernet"]
        if e:
            i = next((x for x in e if x["carrier"]), e[0])
            if not i["carrier"]:
                return self._opt("ethernet", "possible", "Adaptador encontrado: ligue o cabo de rede.", active)
            if i["name"] in self.owned:
                peers = self.peers()
                who = f" · PC/iPad em {peers[0]}" if peers else " · aguardando o PC/iPad"
                return self._opt("ethernet", "ready", f"Cabo direto · console em {self.owned[i['name']][0]}{who}",
                                 active)
            if i["ipv4"]:
                return self._opt("ethernet", "ready", f"Cabo ligado · {i['ipv4']}", active)
            if self.mode == "ethernet":
                return self._opt("ethernet", "possible", "Cabo ligado · aguardando endereço…", active)
            return self._opt("ethernet", "ready", "Cabo ligado · sem endereço: escolha este modo para o cabo direto",
                             active)
        missing = links.usb_nics_without_driver(self.root)
        if missing:
            return self._opt("ethernet", "unavailable",
                             f"Adaptador {missing[0]} encontrado, mas o sistema não tem o driver dele.", active)
        return self._opt("ethernet", "possible",
                         "Ligue um adaptador USB-Ethernet (chip Realtek RTL8152/8153 ou ASIX) na porta OTG.", active)

    def _opt_usb(self, active, now):
        if self.gadget:
            if self.peers() or self.gadget.state() == "configured":
                peers = self.peers()
                return self._opt("usb", "ready", "Conectado" + (f" · PC/iPad em {peers[0]}" if peers else ""), active)
            left = max(0, int(self.usb_deadline - now))
            return self._opt("usb", "possible", f"Aguardando o PC/iPad pelo cabo… {left} s", active)
        info = gadget_mod.support(self.root)
        return self._opt("usb", info["state"], "Experimental. " + info["reason"], active)
