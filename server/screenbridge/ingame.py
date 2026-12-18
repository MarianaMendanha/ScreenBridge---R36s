"""'Convites dentro do jogo': a friend's invitation as one line inside a RetroArch game.

RetroArch shows a line sent to its command port (SHOW_MSG, UDP 55355), only with
network_cmd_enable on. On, RetroArch takes commands from any device of the network, so
ScreenBridge opens it only behind a firewall rule that lets nothing but the console itself
reach the port, and only after that rule is in place and checked. Off by default; the menu
asks once. Turning it off (or uninstalling) puts the setting back as it was and removes
the rule.

The port is never left on for a console without ScreenBridge: the saved retroarch.cfg has
it on only while ScreenBridge runs. ScreenBridge turns it on at start (after putting the
rule back and checking it), puts the setting back when it stops (the rule stays, closed is
the safe side), and turning "Iniciar com o console" off turns the feature off.

Where it works: a system whose RetroArch config is at a known place (ArchR, ROCKNIX, JELOS,
AmberELEC: /storage/.config/retroarch; ArkOS and dArkOS: ~/.config/retroarch) and which has
iptables. Anywhere else the feature stays off and nothing changes.

python3 -m screenbridge.ingame on|off|status|boot|rest"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

from . import config as config_mod
from .netplay import RA_CMD_PORT, ra_message

CONFIGS = ("/storage/.config/retroarch/retroarch.cfg",        # ArchR, ROCKNIX, JELOS, AmberELEC
           "/home/ark/.config/retroarch/retroarch.cfg",       # ArkOS, dArkOS
           "/home/ark/.config/retroarch32/retroarch.cfg")
KEY = "network_cmd_enable"
ON_LINE = f'{KEY} = "true"'
OFF_LINE = f'{KEY} = "false"'
TAG = "screenbridge-ingame"
STATE = config_mod.PROJECT_ROOT / "config" / "ingame.json"


def ra_configs(cands=CONFIGS) -> list:
    """The RetroArch configs here, each once (ArchR links ~ark/.config/retroarch to /storage)."""
    out, seen = [], set()
    for p in cands:
        real = os.path.realpath(p)
        if os.path.isfile(p) and real not in seen:
            seen.add(real)
            out.append(p)
    return out


def supported() -> bool:
    return sys.platform.startswith("linux") and bool(ra_configs()) and bool(shutil.which("iptables"))


def load(path=None) -> dict:
    try:
        with open(path or STATE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(d: dict, path=None) -> None:
    path = str(path or STATE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(path + ".tmp", path)


# -- the firewall rule: UDP 55355 only from the console itself ------------------------------
def _ipv6() -> bool:
    return os.path.exists("/proc/net/if_inet6")


def _rule(tool):
    # no "-m comment": ArchR's kernel has no xt_comment; the exact rule is its own name
    return [tool, "-w", "5", "INPUT", "-p", "udp", "--dport", str(RA_CMD_PORT), "!", "-i", "lo", "-j", "DROP"]


def _run(args, run=subprocess.run) -> bool:
    try:
        return run(args[:1] + args[1:], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _tools(which=shutil.which) -> list:
    tools = ["iptables"]
    if _ipv6():
        tools.append("ip6tables")
    return tools if all(which(t) for t in tools) else []


def firewall_on(run=subprocess.run, which=shutil.which) -> bool:
    """Put the rule in (IPv4 and, when the console has IPv6, IPv6) and check it is there."""
    tools = _tools(which)
    if not tools:
        return False
    for t in tools:
        r = _rule(t)
        check = [r[0], "-w", "5", "-C"] + r[3:]
        if not _run(check, run):
            _run([r[0], "-w", "5", "-I"] + r[3:4] + ["1"] + r[4:], run)
        if not _run(check, run):
            return False
    return True


def firewall_off(run=subprocess.run, which=shutil.which) -> None:
    for t in ("iptables", "ip6tables"):
        if not which(t):
            continue
        r = _rule(t)
        for _ in range(4):  # every copy, if a rule went in twice
            if not _run([r[0], "-w", "5", "-D"] + r[3:], run):
                break


# -- retroarch.cfg -------------------------------------------------------------------------
def _get(path: str):
    with open(path, encoding="utf-8") as f:
        for ln in f.read().splitlines():
            if "=" in ln and ln.split("=", 1)[0].strip() == KEY:
                return ln
    return None


def _restore(d: dict) -> None:
    """Each config's line as it was before ScreenBridge (port off, unless the person had it on)."""
    for p, line in (d.get("before") or {}).items():
        if os.path.isfile(p):
            try:
                _put(p, OFF_LINE if line == ON_LINE else line)
            except OSError:
                pass


def _put(path: str, line) -> None:
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    out, done = [], False
    for ln in lines:
        if "=" in ln and ln.split("=", 1)[0].strip() == KEY:
            if line is not None and not done:
                out.append(line)
            done = True
            continue
        out.append(ln)
    if line is not None and not done:
        out.append(line)
    with open(path + ".sb-tmp", "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.replace(path + ".sb-tmp", path)


def game_running() -> bool:
    from . import library
    return any(library.game_kind(raw) == "emulator" for _pid, raw in library._read_processes())


# -- on / off ----------------------------------------------------------------------------
def _autostart() -> bool:
    try:
        from . import platforms
        return bool(platforms.detect().autostart_enabled())
    except Exception:  # noqa: BLE001 - unknown: do not block on it
        return True


def enable(state=None, cfgs=None, fw_on=firewall_on, running=game_running, autostart=None) -> tuple:
    """-> (ok, message). The port opens only after the rule is in and checked."""
    cfgs = ra_configs() if cfgs is None else cfgs
    if not cfgs:
        return False, "Este sistema não tem o RetroArch num lugar conhecido"
    if not (autostart or _autostart)():
        return False, "Ligue antes \"Iniciar com o console\" (é ele que protege a porta depois de religar)"
    if running():
        return False, "Feche o jogo antes"
    if not fw_on():
        return False, "Não deu para proteger a porta neste sistema: ficou desligado"
    d = load(state)
    before = d.get("before") or {}
    for p in cfgs:
        if p not in before:
            # what to put back when it goes off. "true" here is ours, not the person's:
            # RetroArch saves its config on exit (config_save_on_exit), so a game that was open
            # while this was on writes "true" back. Putting back "true" would leave the port on.
            line = _get(p)
            before[p] = OFF_LINE if line == ON_LINE else line
            shutil.copy2(p, p + ".antes-screenbridge")
        _put(p, ON_LINE)
    d.update(on=True, asked=True, before=before, touched=True)
    save(d, state)
    return True, "Convites dentro do jogo ligados"


def disable(state=None, fw_off=firewall_off, running=game_running) -> tuple:
    d = load(state)
    if running() and d.get("before"):
        return False, "Feche o jogo antes"
    _restore(d)
    fw_off()
    d.update(on=False, asked=True, before={})
    save(d, state)
    return True, "Convites dentro do jogo desligados"


def boot(state=None, fw_on=firewall_on, running=game_running) -> bool:
    """When ScreenBridge starts (also after a reboot): the rule again and checked, then the
    port on; without the rule the setting goes back and the feature off."""
    d = load(state)
    if not d.get("on"):
        if d.get("touched"):   # off, but a game closed after we stopped may have saved "true" back
            for p in ra_configs():
                try:
                    if _get(p) == ON_LINE:
                        _put(p, OFF_LINE)
                except OSError:
                    pass
        return False
    if fw_on():
        for p in d.get("before") or {}:
            if os.path.isfile(p):
                try:
                    _put(p, ON_LINE)
                except OSError:
                    pass
        return True
    _restore(d)  # no rule, no open port
    d.update(on=False, before={}, off_why="firewall")
    save(d, state)
    return False


def rest(state=None) -> None:
    """ScreenBridge is stopping: the saved setting goes back to how it was, so a console
    started without ScreenBridge never has the port on. The rule stays until the reboot.
    A game open now keeps what it loaded; the next start turns it on again."""
    d = load(state)
    if d.get("on"):
        _restore(d)


def autostart_changed(enabled: bool, state=None, fw_off=firewall_off) -> None:
    """'Iniciar com o console' off: nobody would put the rule back after a reboot, so the
    feature goes off for good (the person can turn both on again)."""
    if enabled:
        return
    d = load(state)
    if d.get("on"):
        _restore(d)
        fw_off()
        d.update(on=False, before={}, off_why="autostart")
        save(d, state)


def notify(text: str) -> bool:
    """Silent when it is off or RetroArch is not listening (UDP: nothing waits)."""
    return bool(load().get("on")) and ra_message(text)


def main(argv=None) -> int:
    cmd = (argv or sys.argv[1:] or ["status"])[0]
    if cmd == "on":
        ok, msg = enable()
    elif cmd == "off":
        ok, msg = disable()
    elif cmd == "boot":
        ok, msg = boot(), ""
    elif cmd == "rest":
        rest()
        ok, msg = True, ""
    else:
        d = load()
        ok, msg = True, f"on={bool(d.get('on'))} supported={supported()} configs={ra_configs()}"
    if msg:
        print(msg)
    return 0 if ok or cmd == "boot" else 1


if __name__ == "__main__":
    sys.exit(main())
