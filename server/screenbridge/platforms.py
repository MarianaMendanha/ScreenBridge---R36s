"""Per-OS knowledge: where to install, menu folders, autostart, how to run.

One code base for every supported firmware; only these paths differ.
Sources (Dec 2026): Arch-R docs (arch-r.io), ROCKNIX/distribution, AmberELEC,
christianhaitian/dArkOS + EmulationStation-fcamod. See docs/COMPATIBILITY.md.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import config as config_mod

SERVICE = "screenbridge"
LIVE_UNIT = "screenbridge-live"


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


class Platform:
    id = "linux"
    name = "Linux genérico"
    prefix = "/opt/screenbridge"
    ports_dirs: tuple = ()
    tools_dir: str | None = None
    unit_dir = "/etc/systemd/system"
    menu_user = "root"        # user that runs menu scripts
    readonly_root = False
    default_password = ""
    ssh_hint = ""

    def describe(self) -> dict:
        return {"id": self.id, "name": self.name, "prefix": self.prefix, "ports": self.existing_ports_dirs(),
                "tools": self.tools_dir if self.tools_dir and os.path.isdir(self.tools_dir) else None,
                "systemd": self.has_systemd()}

    def existing_ports_dirs(self) -> list[str]:
        return [d for d in self.ports_dirs if os.path.isdir(d)]

    # -- systemd -----------------------------------------------------------------
    @staticmethod
    def has_systemd() -> bool:
        return shutil.which("systemctl") is not None and os.path.isdir("/run/systemd/system")

    def unit_path(self) -> str:
        return os.path.join(self.unit_dir, SERVICE + ".service")

    def unit_text(self, install_dir: str) -> str:
        py = shutil.which("python3") or "/usr/bin/python3"
        return (f"# Added by ScreenBridge (remove with scripts/uninstall.sh)\n[Unit]\n"
                f"Description=ScreenBridge screen mirroring server\nAfter=network.target\n\n"
                f"[Service]\nType=simple\nWorkingDirectory={install_dir}/server\n"
                f"Environment=PYTHONPATH={install_dir}/server\nExecStart={py} -m screenbridge\n"
                f"Restart=on-failure\nRestartSec=3\nNice=10\n\n[Install]\nWantedBy=multi-user.target\n")

    def autostart_enabled(self) -> bool:
        if not self.has_systemd() or not os.path.exists(self.unit_path()):
            return False
        r = subprocess.run(["systemctl", "is-enabled", SERVICE], capture_output=True, text=True)
        return r.stdout.strip() == "enabled"

    def set_autostart(self, enabled: bool) -> tuple[bool, str]:
        if not self.has_systemd():
            return False, "systemd não disponível neste sistema"
        try:
            if enabled:
                os.makedirs(self.unit_dir, exist_ok=True)
                with open(self.unit_path(), "w") as f:
                    f.write(self.unit_text(str(config_mod.PROJECT_ROOT)))
                subprocess.run(["systemctl", "daemon-reload"], check=True)
                subprocess.run(["systemctl", "enable", SERVICE], check=True, capture_output=True)
                return True, "ScreenBridge vai iniciar junto com o console"
            subprocess.run(["systemctl", "disable", SERVICE], capture_output=True)
            if os.path.exists(self.unit_path()):
                os.remove(self.unit_path())
            subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
            return True, "Início automático desligado"
        except (OSError, subprocess.CalledProcessError) as e:
            return False, f"falhou: {e}"

    # -- server control ------------------------------------------------------------
    def server_info(self, port: int | None = None, timeout: float = 2.0) -> dict | None:
        # While streaming during a game the console is busy and the answer can
        # take well over half a second; a short timeout made a running server
        # look "off" (and "Ligar" then failed because it was already running).
        port = port or config_mod.load().getint("server", "port")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=timeout) as r:
                return json.loads(r.read())
        except Exception:  # noqa: BLE001 - not running
            return None

    @staticmethod
    def port_open(port: int, timeout: float = 0.3) -> bool:
        """Something accepts connections on the port (the kernel answers even when the server is busy)."""
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout):
                return True
        except OSError:
            return False

    def unit_active(self) -> bool:
        if not self.has_systemd():
            return False
        for unit in (SERVICE, LIVE_UNIT):
            r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True)
            if r.stdout.strip() in ("active", "activating", "reloading"):
                return True
        return False

    def pid_alive(self) -> bool:
        pid = _read("/tmp/screenbridge.pid").strip()
        if not pid.isdigit():
            return False
        try:
            os.kill(int(pid), 0)
            return "screenbridge" in _read(f"/proc/{pid}/cmdline")
        except OSError:
            return False

    def is_running(self, port: int | None = None) -> bool:
        port = port or config_mod.load().getint("server", "port")
        return self.port_open(port) or self.unit_active() or self.pid_alive()

    def start_server(self) -> tuple[bool, str]:
        if self.is_running():
            return True, "já está ligado"
        server_dir = str(config_mod.PROJECT_ROOT / "server")
        py = shutil.which("python3") or sys.executable
        if self.has_systemd() and os.geteuid() == 0:
            if os.path.exists(self.unit_path()):
                r = subprocess.run(["systemctl", "start", SERVICE], capture_output=True, text=True)
            else:
                # A transient unit outlives the menu tool / port that started it.
                subprocess.run(["systemctl", "reset-failed", LIVE_UNIT], capture_output=True)
                r = subprocess.run(["systemd-run", f"--unit={LIVE_UNIT}", f"--working-directory={server_dir}",
                                    f"--setenv=PYTHONPATH={server_dir}", "--property=Nice=10",
                                    py, "-m", "screenbridge"], capture_output=True, text=True)
            if r.returncode != 0:
                return False, (r.stderr or r.stdout).strip()[:200]
        else:
            log = open("/tmp/screenbridge.log", "ab")
            p = subprocess.Popen([py, "-m", "screenbridge"], cwd=server_dir, stdout=log, stderr=log,
                                 stdin=subprocess.DEVNULL, start_new_session=True,
                                 env={**os.environ, "PYTHONPATH": server_dir})
            with open("/tmp/screenbridge.pid", "w") as f:
                f.write(str(p.pid))
        return True, "ligado"

    def stop_server(self) -> tuple[bool, str]:
        if self.has_systemd() and os.geteuid() == 0:
            for unit in (SERVICE, LIVE_UNIT):
                subprocess.run(["systemctl", "stop", unit], capture_output=True)
        pid = _read("/tmp/screenbridge.pid").strip()
        if pid.isdigit():
            try:
                os.kill(int(pid), 15)
            except OSError:
                pass
            try:
                os.remove("/tmp/screenbridge.pid")
            except OSError:
                pass
        return True, "desligado"


class ArchR(Platform):
    id, name = "archr", "Arch R"
    prefix = "/storage/screenbridge"
    ports_dirs = ("/storage/roms/ports",)
    default_password = "archr"
    ssh_hint = "Settings › Network › SSH"


class Rocknix(Platform):
    id, name = "rocknix", "ROCKNIX"
    prefix = "/storage/screenbridge"
    ports_dirs = ("/storage/roms/ports",)
    unit_dir = "/storage/.config/system.d"  # mapped to /etc/systemd/system by ROCKNIX
    readonly_root = True
    default_password = "rocknix"
    ssh_hint = "Network Settings › Enable SSH"


class AmberElec(Rocknix):
    id, name = "amberelec", "AmberELEC"
    default_password = "amberelec"


class DArkOS(Platform):
    id, name = "darkos", "dArkOS"
    prefix = "/opt/screenbridge"
    ports_dirs = ("/roms/ports", "/roms2/ports")
    tools_dir = "/opt/system/Tools"
    menu_user = "ark"
    default_password = "ark"
    ssh_hint = "Options › Enable Remote Services"


class ArkOS(DArkOS):
    id, name = "arkos", "ArkOS"


class Desktop(Platform):
    """Development machine (macOS/Windows/Linux PC)."""
    id, name = "desktop", "Computador (desenvolvimento)"

    def set_autostart(self, enabled):
        return False, "início automático só existe no console"

    def autostart_enabled(self):
        return False


def detect() -> Platform:
    if not sys.platform.startswith("linux"):
        return Desktop()
    osr = _read("/etc/os-release")
    low = osr.lower()
    plymouth = _read("/usr/share/plymouth/themes/text.plymouth")
    # Arch R is built with the ROCKNIX build system: test it before ROCKNIX.
    if "arch r" in low or "archr" in low or shutil.which("archr-launcher"):
        return ArchR()
    if "rocknix" in low:
        return Rocknix()
    if "amberelec" in low:
        return AmberElec()
    if "darkos" in plymouth.lower():
        return DArkOS()
    if "arkos" in plymouth.lower() or (os.path.isdir("/opt/system") and os.path.isdir("/home/ark")):
        return ArkOS()
    p = Platform()
    if os.path.isdir("/storage/roms/ports"):
        p.prefix, p.ports_dirs = "/storage/screenbridge", ("/storage/roms/ports",)
    elif os.path.isdir("/roms/ports"):
        p.ports_dirs = ("/roms/ports",)
    return p


PROFILES = {c.id: c for c in (ArchR, Rocknix, AmberElec, DArkOS, ArkOS, Platform)}


def main(argv=None) -> int:
    """`python3 -m screenbridge.platforms [key]` — used by the shell installer."""
    p = detect()
    argv = sys.argv[1:] if argv is None else argv
    d = {**p.describe(), "menu_user": p.menu_user, "unit_dir": p.unit_dir, "readonly_root": p.readonly_root}
    if argv:
        v = d.get(argv[0])
        print(" ".join(v) if isinstance(v, list) else ("" if v is None else v))
    else:
        print(json.dumps(d, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
