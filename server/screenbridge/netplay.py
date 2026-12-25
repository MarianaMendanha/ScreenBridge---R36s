"""RetroArch netplay between two consoles that have the same ROM (same sha256).

Each console runs the game itself; only the buttons travel (RetroArch's own netplay, over
the Tailscale address of the host). ArchR's runemu.sh already takes the netplay arguments
(--host / --connect=IP / --port= / --nick=) and its setsettings.sh turns netplay on for that
run only, so nothing in the user's own RetroArch settings changes.

The ROM never travels: the consoles compare only sha256 (friends.same_rom)."""
from __future__ import annotations

import re
import socket
import time

PORT = 55435


def safe_nick(nick: str) -> str:
    """runemu.sh accepts [A-Za-z0-9_. -]{1,32}; anything else would be dropped there."""
    s = re.sub(r"[^A-Za-z0-9_. -]", "", nick or "").strip()[:32]
    return s or "ScreenBridge"


# The real link cable (Game Boy / Color): each console runs its OWN game with its OWN save
# and only the cable's bytes travel, through Gambatte's network link. ArchR's setsettings.sh
# already does it when the core is gambatte and the run has a netplay mode: the host's
# Gambatte listens on port + 1 ("Network Server"), the guest's connects to the host's IP
# ("Network Client"); RetroArch's own netplay stays off. Red and Blue link like the cable.
# Gambatte only takes link ports 56400-56420 (any other value falls back to 56400, seen on
# the console), and setsettings.sh writes port + 1: so the run's port is 56399.
CABLE_SYSTEMS = {"gb", "gbh", "gbc", "gbch"}
CABLE_CORE = "gambatte"
CABLE_PORT = 56400      # where the host's Gambatte listens
CABLE_RUN_PORT = CABLE_PORT - 1


# GBA: the Wireless Adapter. ArchR's gpSP hands RetroArch's netplay to its own link code
# (SET_NETPACKET_INTERFACE): each console runs its own game and save and only the adapter's
# packets travel. Its "Automatic" link mode picks the adapter for the games in its list (the
# Pokémon FireRed / LeafGreen / Emerald codes BPR*, BPG*, BPE* are in the core), which use it
# to trade and battle (the Union Room, the Pokémon Center's 2nd floor).
WIRELESS_SYSTEMS = {"gba", "gbah"}
WIRELESS_CORE = "gpsp"
WIRELESS_RE = re.compile(r"pok[eé]mon\b.*\b(fire ?red|leaf ?green|emerald)", re.I)


def wireless_ok(system: str, name: str = "") -> bool:
    return (system or "") in WIRELESS_SYSTEMS and bool(WIRELESS_RE.search(name or ""))


def cable_ok(system: str, name: str = "") -> bool:
    """Each one with their own game and save: the Game Boy cable, or the GBA wireless adapter."""
    return (system or "") in CABLE_SYSTEMS or wireless_ok(system, name)


def cable_port(system: str = "", name: str = "") -> int:
    """Where the guest waits for the host: Gambatte's link port, or RetroArch's own (gpSP)."""
    return PORT if wireless_ok(system, name) else CABLE_PORT


def cable_host_args(nick: str, port: int = CABLE_RUN_PORT, system: str = "", name: str = "") -> list:
    if wireless_ok(system, name):
        return [f"--core={WIRELESS_CORE}"] + host_args(nick, PORT)
    return [f"--core={CABLE_CORE}"] + host_args(nick, port)


def cable_client_args(host: str, nick: str, port: int = CABLE_RUN_PORT, system: str = "", name: str = "") -> list:
    if wireless_ok(system, name):
        return [f"--core={WIRELESS_CORE}"] + client_args(host, nick, PORT)
    return [f"--core={CABLE_CORE}"] + client_args(host, nick, port)


def netplay_ok(system: str) -> bool:
    """Each one on their own console (same file) works for this system."""
    return (system or "").lower() in NETPLAY_SYSTEMS


def core_args(system: str) -> list:
    core = NETPLAY_CORE.get((system or "").lower())
    return [f"--core={core}"] if core else []


def host_args(nick: str, port: int = PORT, system: str = "") -> list:
    return core_args(system) + ["--host", f"--port={int(port)}", f"--nick={safe_nick(nick)}"]


def client_args(host: str, nick: str, port: int = PORT, system: str = "") -> list:
    if not re.fullmatch(r"[A-Za-z0-9.:-]+", host or ""):
        raise ValueError("endereço inválido")
    return core_args(system) + [f"--connect={host}", f"--port={int(port)}", f"--nick={safe_nick(nick)}"]


def port_open(host: str, port: int = PORT, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_host(host: str, port: int = PORT, limit: float = 600.0, stop=lambda: False,
                  probe=port_open, sleep=time.sleep) -> bool:
    """The guest waits until the host's RetroArch listens (the host starts from the lobby)."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if stop():
            return False
        if probe(host, port):
            return True
        sleep(2.0)
    return False


# ArchR's runemu.sh leaves two things behind after a netplay game (seen on the console,
# ArchR with RetroArch 1.22.2): system.cfg keeps "netplay.mode=host|client", and
# retroarch.cfg keeps savestate_auto_save = "false" (the append config lends that key twice,
# so archr-retroarch-unappend takes RetroArch's saved value for the user's own). ScreenBridge
# notes those lines before a netplay game and puts them back when its menu comes back.
SYSTEM_CFG = "/storage/.config/system/configs/system.cfg"
RA_CFG = "/storage/.config/retroarch/retroarch.cfg"
# setsettings.sh writes the link keys into Gambatte's options and never takes them out: a
# later game alone would still try to be the cable's server. Noted and put back like the rest.
GAMBATTE_OPT = "/storage/.config/retroarch/config/Gambatte/Gambatte.opt"
# GBA: ArchR's gpSP hands RetroArch's netplay to its own link code (SET_NETPACKET_INTERFACE,
# only the wireless adapter), so a normal netplay game drops the friend right after connecting
# (seen 25/12 with Advance Wars 2). mGBA does RetroArch's rollback netplay: tested on two
# consoles, connected and in step. Each console boots its own BIOS file when it has one, so
# both use mGBA's built-in one (C1 has no gba_bios.bin, C2 has); noted and put back.
MGBA_OPT = "/storage/.config/retroarch/config/mGBA/mGBA.opt"
NETPLAY_CORE = {"gba": "mgba"}
SAME_OPTS = {"gba": (MGBA_OPT, {"mgba_use_bios": "OFF"})}
# Systems whose netplay was tested between two R36S (25/12: NES, SNES, Mega Drive, GBA with
# mGBA) and their other names in ArchR. Heavy ones (N64, PS1...) stay with "vendo a sua tela":
# a rollback re-runs frames the RK3326 has no time for.
NETPLAY_SYSTEMS = {"nes", "famicom", "fds", "snes", "sfc", "snesh", "sfch", "megadrive", "genesis",
                   "megadrive-japan", "gba"}
KEEP = {SYSTEM_CFG: ("netplay.mode",),
        MGBA_OPT: ("mgba_use_bios",),
        GAMBATTE_OPT: ("gambatte_gb_link_mode", "gambatte_gb_link_network_port")
        + tuple(f"gambatte_gb_link_network_server_ip_{i}" for i in range(1, 13)),
        RA_CFG: ("savestate_auto_save", "savestate_auto_load", "cheevos_hardcore_mode_enable",
                 "netplay_input_latency_frames_min", "netplay_input_latency_frames_range")}

# Heavy systems: a fixed input delay on both consoles, so RetroArch rolls back less often
# (each rollback re-runs frames, which an RK3326 cannot afford on N64/PS1). Light systems
# keep RetroArch's own setting.
HEAVY = {"n64": 3, "psx": 2, "dreamcast": 3, "saturn": 3, "psp": 3, "nds": 2}
NOTE = "/tmp/screenbridge-netplay-keys.json"


def _key(line: str) -> str:
    return line.split("=", 1)[0].strip()


ABSENT = "\0absent"  # in the note: this file was not there before the game


def note_settings(keep=None, note: str = NOTE) -> None:
    import json
    keep = KEEP if keep is None else keep
    saved = {}
    for path, keys in keep.items():
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            lines = None  # not there yet: whatever the game writes there goes again after
        saved[path] = {k: next((ln for ln in lines or () if "=" in ln and _key(ln) == k), None) for k in keys}
        if lines is None:
            saved[path][ABSENT] = None
    with open(note, "w", encoding="utf-8") as f:
        json.dump(saved, f)


def set_delay(system: str, path: str = RA_CFG) -> int:
    """The fixed delay for this system in retroarch.cfg (noted before, put back after)."""
    frames = HEAVY.get(system, 0)
    if not frames:
        return 0
    want = {"netplay_input_latency_frames_min": f'netplay_input_latency_frames_min = "{frames}"',
            "netplay_input_latency_frames_range": 'netplay_input_latency_frames_range = "0"'}
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    out = [ln for ln in lines if not ("=" in ln and _key(ln) in want)] + list(want.values())
    tmp = path + ".sb-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    import os
    os.replace(tmp, path)
    return frames


def set_same_opts(system: str) -> bool:
    """Core options both consoles must share for this system's netplay (see SAME_OPTS)."""
    import os
    if system not in SAME_OPTS:
        return False
    path, want = SAME_OPTS[system]
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    out = [ln for ln in lines if not ("=" in ln and _key(ln) in want)]
    out += [f'{k} = "{v}"' for k, v in want.items()]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".sb-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, path)
    return True


# 3 to 5 players on one console: each system's adapter, on for that game only and put back
# like the netplay keys (PS1 multitap, SNES Super Multitap, Mega Drive Team Player or EA 4 Way
# Play, NES Four Score / Famicom 4-player adapter). PC Engine needs nothing: Beetle PCE Fast
# always has its 5-port multitap. Cores are ArchR's defaults (pcsx_rearmed, snes9x,
# genesis_plus_gx, nestopia); device numbers are the cores' RETRO_DEVICE_SUBCLASS values.
PCSX_OPT = "/storage/.config/retroarch/config/PCSX-ReARMed/PCSX-ReARMed.opt"
NESTOPIA_OPT = "/storage/.config/retroarch/config/Nestopia/Nestopia.opt"
MULTITAP_SYSTEMS = {"psx", "ps1", "playstation"}
SNES_SYSTEMS = {"snes", "sfc", "snesh", "sfch", "snesmsu1"}
MD_SYSTEMS = {"megadrive", "genesis", "megadrive-japan", "megadriveh"}
NES_SYSTEMS = {"nes", "famicom", "nesh"}
SNES_MULTITAP = "257"       # snes9x: multitap in port 2 = players 2-5
MD_TEAMPLAYER = "1537"      # Genesis Plus GX: 3-button pads on a Team Player in port 1
MD_WAYPLAY = "1025"         # Genesis Plus GX: EA 4 Way Play (takes both ports)
# EA's games want the 4 Way Play, not Sega's Team Player.
EA_4WAY = re.compile(r"fifa|madden nfl '?9[4-8]|nhl hockey '?9[4-8]|nhl '?9[5-8]|nba live|"
                     r"general chaos|rugby world cup|australian rugby|bill walsh|"
                     r"college football usa|coach k|mutant league hockey|triple play|"
                     r"img international|elitserien|pga tour 96|nba showdown", re.I)
WEST = re.compile(r"\((usa|europe|world|u|e)\b", re.I)
JAPAN = re.compile(r"\((japan|j)\b|\(j\)", re.I)
MULTITAP_KEEP = {PCSX_OPT: ("pcsx_rearmed_multitap",)}
# RetroArch takes a port's device type from the core's remap file, not from retroarch.cfg
# (input_libretro_device_pN there is ignored: tested with snes9x on the R36S, Super Bomberman 2
# only offered COM for players 3-4). ArchR keeps remaps in ~/remappings, auto_remaps_enable on.
REMAP_DIR = "/storage/remappings"


def core_remap(core: str) -> str:
    return f"{REMAP_DIR}/{core}/{core}.rmp"


def adapter_settings(system: str, name: str = "", pads: int = 0) -> dict:
    """{file: {key: value}} that gives this game its multiplayer adapter; {} when it needs none."""
    s = (system or "").lower()
    if pads <= 2:
        return {}
    if s in MULTITAP_SYSTEMS:
        return {PCSX_OPT: {"pcsx_rearmed_multitap": "port 1"}}
    if s in SNES_SYSTEMS:
        return {core_remap("Snes9x"): {"input_libretro_device_p2": SNES_MULTITAP}}
    if s in MD_SYSTEMS:
        if EA_4WAY.search(name or ""):
            return {core_remap("Genesis Plus GX"): {"input_libretro_device_p1": MD_WAYPLAY,
                                                    "input_libretro_device_p2": MD_WAYPLAY}}
        return {core_remap("Genesis Plus GX"): {"input_libretro_device_p1": MD_TEAMPLAYER}}
    if s in NES_SYSTEMS:
        # The region decides the adapter (ArchR keeps USA dumps in famicom/ too). With no
        # region in the name, Nestopia's own database ("auto") knows the dump better than us.
        if JAPAN.search(name or ""):
            return {NESTOPIA_OPT: {"nestopia_select_adapter": "famicom"}}
        if WEST.search(name or ""):
            return {NESTOPIA_OPT: {"nestopia_select_adapter": "ntsc"}}
        return {}
    return {}


def multitap_needed(system: str, pads: int, name: str = "") -> bool:
    return bool(adapter_settings(system, name, pads))


def set_opts(want: dict) -> None:
    """Writes each {file: {key: value}} (note_settings first, so restore_settings puts them back)."""
    import os
    for path, kv in want.items():
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            lines = []
        out = [ln for ln in lines if not ("=" in ln and _key(ln) in kv)]
        out += [f'{k} = "{v}"' for k, v in kv.items()]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".sb-tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        os.replace(tmp, path)


def set_adapter(system: str, name: str, pads: int) -> bool:
    want = adapter_settings(system, name, pads)
    if not want:
        return False
    note_settings({p: tuple(kv) for p, kv in want.items()})
    set_opts(want)
    return True


def set_multitap(path: str = PCSX_OPT) -> None:
    set_opts({path: {"pcsx_rearmed_multitap": "port 1"}})


def restore_settings(note: str = NOTE) -> bool:
    """After a netplay game: each noted key gets its line back (or goes, when it had none)."""
    import json
    import os
    try:
        with open(note, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return False
    for path, keys in saved.items():
        if ABSENT in keys and path.startswith(REMAP_DIR + "/"):
            # a remap file made for this game's adapter: RetroArch rewrites the whole file when
            # the game ends, so taking our line out would leave its copy of every setting behind
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        keys = {k: v for k, v in keys.items() if k != ABSENT}
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        out, put = [], set()
        for ln in lines:
            k = _key(ln) if "=" in ln else None
            if k in keys:
                if keys[k] is not None and k not in put:
                    out.append(keys[k])
                put.add(k)
                continue
            out.append(ln)
        out += [v for k, v in keys.items() if v is not None and k not in put]
        if out != lines:
            tmp = path + ".sb-tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(out) + "\n")
            os.replace(tmp, path)
    os.remove(note)
    return True


# -- a line inside the game ----------------------------------------------------------------
# RetroArch shows a message sent to its command port (SHOW_MSG, UDP 55355), only when
# network_cmd_enable is on in retroarch.cfg. ScreenBridge never turns it on by itself: with it
# on, any device on the network can send RetroArch commands. Off, this does nothing.
RA_CMD_PORT = 55355


def ra_message(text: str, port: int = RA_CMD_PORT) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(b"SHOW_MSG " + text.replace("\n", " ")[:120].encode("utf-8"), ("127.0.0.1", port))
        return True
    except OSError:
        return False
