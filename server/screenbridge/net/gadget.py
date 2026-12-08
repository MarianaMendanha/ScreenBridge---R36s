"""USB cable mode: the console presents itself to the PC/iPad as a USB network card.

EXPERIMENTAL and opt-in. Nothing here edits files of the system: it only loads
kernel modules / writes configfs at runtime, and `stop()` undoes it (a reboot
undoes it too). While active, the OTG port is a *device* port, so a USB Wi-Fi
adapter in it cannot work at the same time.

Two ways, whichever the system has:
* `g_ether` module: RNDIS (Windows) + CDC-ECM (macOS, Linux, iPad) on one usb0.
* configfs (libcomposite): the same two configurations built by hand.

Whether it can work at all is decided by the system (device tree `dr_mode`,
kernel gadget support) and by the board wiring, which only a real cable test
shows. `support()` reports what can be checked without touching anything.
"""

from __future__ import annotations

import glob
import logging
import os
import platform
import subprocess

log = logging.getLogger("screenbridge.net.gadget")

GADGET_DIR = "sys/kernel/config/usb_gadget/screenbridge"
HOST_MAC, DEV_MAC = "02:5b:42:00:00:02", "02:5b:42:00:00:01"


def _write(path: str, value: str) -> None:
    with open(path, "w") as f:
        f.write(value)


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip().strip("\0")
    except OSError:
        return ""


def _module_available(name: str, root: str = "/") -> bool:
    if os.path.isdir(os.path.join(root, "sys/module", name)):
        return True  # loaded or built in
    pattern = os.path.join(root, "lib/modules", platform.release() if root == "/" else "*", "**", name + ".ko*")
    return bool(glob.glob(pattern, recursive=True))


def otg_dr_mode(root: str = "/") -> str:
    """dr_mode of the OTG controller (RK3326: usb@ff300000), '' if unknown."""
    modes = {}
    for p in glob.glob(os.path.join(root, "proc/device-tree", "**", "dr_mode"), recursive=True):
        modes[p] = _read(p)
    for p, m in modes.items():
        if "ff300000" in p:
            return m
    return next(iter(modes.values()), "")


def support(root: str = "/") -> dict:
    """{'state': 'possible'|'unavailable', 'method', 'udc', 'dr_mode', 'reason'} — reads only."""
    udcs = sorted(os.listdir(os.path.join(root, "sys/class/udc"))) \
        if os.path.isdir(os.path.join(root, "sys/class/udc")) else []
    dr = otg_dr_mode(root)
    method = "g_ether" if _module_available("g_ether", root) else \
        "configfs" if (_module_available("libcomposite", root) and _module_available("usb_f_ecm", root)) else ""
    info = {"udc": udcs[0] if udcs else "", "dr_mode": dr, "method": method}
    if dr == "host":
        return {**info, "state": "unavailable",
                "reason": "O sistema deixa a porta OTG só para receber aparelhos (dr_mode = host)."}
    if not udcs:
        return {**info, "state": "unavailable",
                "reason": "O sistema não ativa o modo USB-dispositivo nesta porta (sem UDC)."}
    if not method:
        return {**info, "state": "unavailable",
                "reason": "O sistema não tem os módulos de rede USB (g_ether / usb_f_ecm)."}
    return {**info, "state": "possible",
            "reason": "O sistema permite. Falta testar com o cabo: depende da placa e de um cabo de dados."}


class UsbGadget:
    """Turn the gadget on/off. Run as root on the console."""

    def __init__(self, info: dict, run=subprocess.run, root: str = "/"):
        self.info = info
        self.run = run
        self.root = root
        self.active = False
        self.ifaces: list[str] = []

    def _sh(self, *cmd) -> bool:
        r = self.run(list(cmd), capture_output=True, text=True)
        if r.returncode != 0:
            log.warning("%s: %s", " ".join(cmd), (r.stderr or r.stdout).strip())
        return r.returncode == 0

    def state(self) -> str:
        """'configured' once the PC/iPad has accepted the device."""
        return _read(os.path.join(self.root, "sys/class/udc", self.info["udc"], "state")) if self.info.get("udc") else ""

    def start(self) -> tuple[bool, str]:
        if self.info.get("method") == "g_ether":
            ok = self._sh("modprobe", "g_ether", f"host_addr={HOST_MAC}", f"dev_addr={DEV_MAC}",
                          "iManufacturer=ScreenBridge", "iProduct=R36S ScreenBridge")
            if not ok:
                return False, "não foi possível carregar o módulo g_ether"
        elif self.info.get("method") == "configfs":
            ok, msg = self._configfs_up()
            if not ok:
                self._configfs_down()
                return False, msg
        else:
            return False, "sem método de modo USB neste sistema"
        self.active = True
        self.ifaces = self._find_ifaces()
        return True, "modo cabo USB ligado"

    def _find_ifaces(self) -> list[str]:
        out = []
        for d in glob.glob(os.path.join(self.root, "sys/class/net", "*")):
            if "/gadget" in os.path.realpath(d):
                out.append(os.path.basename(d))
        for f in ("rndis.usb0", "ecm.usb0"):
            n = _read(os.path.join(self.root, GADGET_DIR, "functions", f, "ifname"))
            if n and n not in out:
                out.append(n)
        return sorted(out)

    def _configfs_up(self) -> tuple[bool, str]:
        cfg = os.path.join(self.root, "sys/kernel/config")
        if not os.path.isdir(os.path.join(cfg, "usb_gadget")):
            self._sh("modprobe", "libcomposite")
            if not os.path.ismount(cfg):
                self._sh("mount", "-t", "configfs", "none", cfg)
        g = os.path.join(self.root, GADGET_DIR)
        try:
            for d in ("strings/0x409", "configs/c.1/strings/0x409", "configs/c.2/strings/0x409",
                      "functions/rndis.usb0", "functions/ecm.usb0"):
                os.makedirs(os.path.join(g, d), exist_ok=True)
            w = lambda rel, v: _write(os.path.join(g, rel), v)  # noqa: E731
            w("idVendor", "0x1d6b")   # Linux Foundation
            w("idProduct", "0x0104")  # Multifunction Composite Gadget
            w("bcdDevice", "0x0100")
            w("strings/0x409/manufacturer", "ScreenBridge")
            w("strings/0x409/product", "R36S ScreenBridge")
            w("strings/0x409/serialnumber", "screenbridge")
            w("configs/c.1/strings/0x409/configuration", "RNDIS")
            w("configs/c.2/strings/0x409/configuration", "CDC ECM")
            for f in ("rndis.usb0", "ecm.usb0"):
                w(f"functions/{f}/host_addr", HOST_MAC)
                w(f"functions/{f}/dev_addr", DEV_MAC)
            if os.path.isdir(os.path.join(g, "os_desc")):  # Windows picks the RNDIS driver by itself
                w("os_desc/use", "1")
                w("os_desc/b_vendor_code", "0xcd")
                w("os_desc/qw_sign", "MSFT100")
                comp = os.path.join(g, "functions/rndis.usb0/os_desc/interface.rndis")
                if os.path.isdir(comp):
                    w("functions/rndis.usb0/os_desc/interface.rndis/compatible_id", "RNDIS")
                    w("functions/rndis.usb0/os_desc/interface.rndis/sub_compatible_id", "5162001")
                if not os.path.exists(os.path.join(g, "os_desc/c.1")):
                    os.symlink(os.path.join(g, "configs/c.1"), os.path.join(g, "os_desc/c.1"))
            for c, f in (("c.1", "rndis.usb0"), ("c.2", "ecm.usb0")):
                link = os.path.join(g, "configs", c, f)
                if not os.path.exists(link):
                    os.symlink(os.path.join(g, "functions", f), link)
            w("UDC", self.info["udc"])
        except OSError as e:
            return False, f"configfs: {e}"
        return True, ""

    def _configfs_down(self) -> None:
        g = os.path.join(self.root, GADGET_DIR)
        if not os.path.isdir(g):
            return
        try:
            _write(os.path.join(g, "UDC"), "")
        except OSError:
            pass
        for p in (glob.glob(os.path.join(g, "configs/*/*.usb0")) + [os.path.join(g, "os_desc/c.1")]):
            try:
                os.unlink(p)
            except OSError:
                pass
        for d in (glob.glob(os.path.join(g, "configs/*/strings/0x409")) + glob.glob(os.path.join(g, "configs/*"))
                  + glob.glob(os.path.join(g, "functions/*")) + [os.path.join(g, "strings/0x409"), g]):
            try:
                os.rmdir(d)
            except OSError:
                pass

    def stop(self) -> None:
        if not self.active:
            return
        if self.info.get("method") == "g_ether":
            self._sh("modprobe", "-r", "g_ether")
        else:
            self._configfs_down()
        self.active = False
        self.ifaces = []
        log.info("USB cable mode off")
