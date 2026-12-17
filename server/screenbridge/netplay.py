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


def host_args(nick: str, port: int = PORT) -> list:
    return ["--host", f"--port={int(port)}", f"--nick={safe_nick(nick)}"]


def client_args(host: str, nick: str, port: int = PORT) -> list:
    if not re.fullmatch(r"[A-Za-z0-9.:-]+", host or ""):
        raise ValueError("endereço inválido")
    return [f"--connect={host}", f"--port={int(port)}", f"--nick={safe_nick(nick)}"]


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
