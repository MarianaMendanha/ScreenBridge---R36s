"""Control ScreenBridge on the console — shared by the on-screen menu and the CLI.

CLI (advanced users, via SSH):
  python3 -m screenbridge.ctl status
  python3 -m screenbridge.ctl start | stop | restart
  python3 -m screenbridge.ctl preset equilibrado|fluido|latencia|economia|qualidade
  python3 -m screenbridge.ctl stylus off|auto|r2|r3|l3
  python3 -m screenbridge.ctl stylus detect           (move the stylus stick, then press its button)
  python3 -m screenbridge.ctl autostart on|off
  python3 -m screenbridge.ctl connection [wifi|ethernet|usb]   (status, or change how PC/iPad connect)
  python3 -m screenbridge.ctl theme grafite|rubi|ametista|safira|esmeralda [dark|light]
  python3 -m screenbridge.ctl set stream.fps 25        (any key of screenbridge.conf)
  python3 -m screenbridge.ctl config                   (print the config file path)
  python3 -m screenbridge.ctl update [check]           (install the newest release from GitHub)
"""

from __future__ import annotations

import json
import socket
import sys
import time
import urllib.error
import urllib.request

from . import __version__
from . import config as config_mod
from . import platforms, settings_store
from .system.discovery import local_ipv4_addresses


class Controller:
    def __init__(self):
        self.platform = platforms.detect()

    @property
    def port(self) -> int:
        return config_mod.load().getint("server", "port")

    def status(self) -> dict:
        port = self.port
        info = self.platform.server_info(port)
        # Busy (streaming during a game) is not off: the port still accepts.
        running = info is not None or self.platform.is_running(port)
        cfg = config_mod.load()
        conn = (info or {}).get("connection") or {"mode": cfg.get("network", "mode")}
        from .net.links import split_tailscale
        ips, ts_ips = split_tailscale(local_ipv4_addresses(conn["mode"]) + list(conn.get("extra_ips") or []))
        token = cfg.get("server", "token")
        q = f"?token={token}" if token else ""
        return {
            "version": __version__, "running": running, "busy": running and info is None,
            "clients": (info or {}).get("clients", 0),
            "capture": ((info or {}).get("capture") or {}).get("backend"),
            "capture_error": (info or {}).get("capture_error"),
            "urls": [f"http://{ip}:{port}/{q}" for ip in ips],
            # from anywhere, on the owner's own devices with Tailscale
            "tailscale_urls": [f"http://{ip}:{port}/{q}" for ip in ts_ips],
            "hostname": socket.gethostname(),
            "profile": settings_store.current_profile(cfg),
            "ui": settings_store.current_ui(cfg),
            "autostart": self.platform.autostart_enabled(),
            "platform": self.platform.name,
            "connection": conn,
            "visitors": (info or {}).get("visitors") or [],
            "viewers": (info or {}).get("viewers") or [],
            "alt_port": (info or {}).get("alt_port") or 0,
            "room_on": (info or {}).get("room_on"),
            "room_players": (info or {}).get("room_players") or [],
        }

    def start(self):
        ok, msg = self.platform.start_server()
        if not ok and self.platform.is_running(self.port):
            return True, "A transmissão já está ligada"  # e.g. started by the autostart service
        if not ok:
            return ok, msg
        for _ in range(40):  # Python takes a few seconds to start on the console
            if self.platform.port_open(self.port):
                return True, "Transmissão ligada"
            time.sleep(0.2)
        return True, "Iniciando…"

    def stop(self):
        return self.platform.stop_server()

    def restart(self):
        self.stop()
        time.sleep(0.5)
        return self.start()

    def _post(self, path: str, body: dict, timeout: float = 2) -> dict | None:
        cfg = config_mod.load()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json",
                                              "X-ScreenBridge-Token": cfg.get("server", "token")})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:  # the server answered with an error message
            try:
                return json.loads(e.read())
            except ValueError:
                return {"ok": False, "message": str(e)}
        except Exception:  # noqa: BLE001 - server not running
            return None

    def apply(self, preset: str | None = None, stylus: str | None = None, changes: dict | None = None):
        """Change settings; the running server applies them (restarting if needed)."""
        body = {k: v for k, v in (("preset", preset), ("stylus", stylus), ("set", changes)) if v}
        if self._post("/api/config", body) is not None:
            return True, "Aplicado"
        merged: dict = {}
        for name in (preset, stylus):
            if name:
                for sec, vals in settings_store.preset_changes(name).items():
                    merged.setdefault(sec, {}).update(vals)
        for sec, vals in (changes or {}).items():
            merged.setdefault(sec, {}).update(vals)
        settings_store.apply_changes(merged)
        return True, "Salvo (vale na próxima vez que ligar)"

    def connection(self) -> dict | None:
        """Live connection status from the server (None when it is off)."""
        cfg = config_mod.load()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/connection",
                                     headers={"X-ScreenBridge-Token": cfg.get("server", "token")})
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return json.loads(r.read())
        except Exception:  # noqa: BLE001
            return None

    def set_connection(self, mode: str):
        r = self._post("/api/connection", {"mode": mode}, timeout=60)  # creating a Wi-Fi network takes a while
        if r is not None:
            return bool(r.get("ok")), r.get("message") or r.get("error", "")
        if mode == "usb":
            return False, "Ligue a transmissão primeiro (o modo cabo USB roda junto com o servidor)."
        if mode == "hotspot":
            return False, "Ligue a transmissão primeiro (a rede do console roda junto com o servidor)."
        settings_store.apply_changes({"network": {"mode": mode}})
        return True, "Salvo (vale na próxima vez que ligar)"

    def set_autostart(self, enabled: bool):
        ok, msg = self.platform.set_autostart(enabled)
        if ok and sys.platform.startswith("linux"):
            from . import ingame
            ingame.autostart_changed(enabled)   # no autostart: no rule after a reboot, so off
        return ok, msg

    def _get(self, path: str, timeout: float = 2, raw: bool = False):
        cfg = config_mod.load()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     headers={"X-ScreenBridge-Token": cfg.get("server", "token")})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                return data if raw else json.loads(data)
        except Exception:  # noqa: BLE001 - server not running, or nothing there
            return None

    # -- the lobby before a game for several players --------------------------------------
    def prepare_players(self, count: int):
        """Virtual pads P2..Pcount exist before the game opens (RetroArch sees only those)."""
        return self._post("/api/players/prepare", {"count": int(count)})

    def lobby_open(self, game: dict | None, need: int = 2, top: int = 2, start: bool = False, sha: str = ""):
        body = {"game": None, "start": bool(start)} if not game else {
            "game": game.get("name"), "system": game.get("system"), "min": need, "max": top, "sha": sha}
        return self._post("/api/lobby", body)

    def lobby_own(self, cid, ok: bool):
        """Answer a friend's console that asked to play on its own (same file)."""
        return self._post("/api/lobby/own", {"id": cid, "ok": bool(ok)}) or {"ok": False}

    def room_invite(self):
        """{"ok", "url", "pin"} for a guest of the online room, or {"ok": False, "error"}."""
        return self._post("/api/room/invite", {}, timeout=20) or {"ok": False, "error": "A transmissão está desligada"}

    def lobby(self, take: bool = False):
        return self._get("/api/lobby" + ("?take=1" if take else ""))

    def lobby_avatar(self, cid: str):
        from urllib.parse import quote
        return self._get("/api/lobby/avatar?id=" + quote(cid), raw=True)

    def drop_viewer(self, vid: str):
        """Disconnect one PC/iPad that is on the console now."""
        r = self._post("/api/viewers/drop", {"id": vid})
        if r is None:
            return False, "A transmissão está desligada"
        if not r.get("ok"):
            return False, "Esse aparelho já saiu"
        return True, "Aparelho desconectado"


def detect_cli(c: "Controller"):
    from .input.learn import LearnSession
    sess = LearnSession(timeout=30.0).start()
    last = None
    while True:
        st = sess.status()
        if st["state"] != last:
            last = st["state"]
            if st["message"] and st["state"] in ("stick", "button"):
                print(st["message"], flush=True)
        if st["state"] not in ("stick", "button"):
            break
        time.sleep(0.1)
    if st["state"] != "done":
        return False, st["message"]
    print("Detectado:", st["result"]["label"])
    return c.apply(changes=settings_store.learned_changes(st["result"]))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    c = Controller()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    if cmd == "status":
        print(json.dumps(c.status(), indent=2, ensure_ascii=False))
        return 0
    if cmd == "update":  # update [check]: newest release from GitHub
        from . import updater
        return updater.main(args)
    if cmd == "config":
        print(settings_store.ensure_conf())
        return 0
    try:
        if cmd in ("start", "stop", "restart"):
            ok, msg = getattr(c, cmd)()
        elif cmd == "preset" and args:
            ok, msg = c.apply(preset=args[0])
        elif cmd == "stylus" and args and args[0] in ("detect", "detectar"):
            ok, msg = detect_cli(c)
        elif cmd == "stylus" and args:
            ok, msg = c.apply(stylus=args[0])
        elif cmd == "theme" and args:
            ui = {"theme": args[0]}
            if len(args) > 1:
                ui["appearance"] = args[1]
            ok, msg = c.apply(changes={"ui": ui})
            from . import cover
            cover.update()
        elif cmd == "connection" and args and args[0] in ("wifi", "ethernet", "usb"):
            ok, msg = c.set_connection(args[0])
        elif cmd == "connection":
            print(json.dumps(c.connection() or {"error": "servidor desligado"}, indent=2, ensure_ascii=False))
            return 0
        elif cmd == "autostart" and args:
            ok, msg = c.set_autostart(args[0] in ("on", "1", "true", "sim"))
        elif cmd == "set" and len(args) == 2 and "." in args[0]:
            sec, key = args[0].split(".", 1)
            ok, msg = c.apply(changes={sec: {key: args[1]}})
        else:
            print(__doc__)
            return 2
    except ValueError as e:
        ok, msg = False, str(e)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
