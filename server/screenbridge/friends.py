"""Friends: two consoles that know each other over Tailscale, to call each other to play.

    config/friends.json   (0600, written under a file lock)
      me:       {"id", "nick", "code"}   code = 6 letters/digits without I, O, 0, 1
      friends:  {id: {"nick", "host", "since"}}
      incoming: {id: {"nick", "host", "t"}}      someone typed my code; I have not answered
      outgoing: {id: {"nick", "host", "t"}}      I typed their code and asked; they have not answered
      calls:    {id: {"nick", "t", "key", "port"}}  "<nick> quer jogar" waiting on this screen
      keys:     {key: {"friend", "exp", "uses"}}   play keys I gave (my stream, as player 2)
      seen:     [id]   friends the menu has already shown (a new one = my request was accepted)
      history:  {id: [{"game", "system", "t"}]}   games played with that friend, newest last
    me.avatar / friends[id].avatar: a picture reference (console_ui/faces.py): "preset:<name>",
    "img:<hash>" or "". friends[id] may also hold "playing" {"name", "system"}, "seen_at" (last
    time it answered, epoch s) and "since" (friends since, epoch s).

Routes (menu port 8092; app.py serves the same ones while the stream is on). No owner
token or PIN: each one passes only with my current code or the id of a saved friend
(or of a request in flight). `ping` never returns the code.

    POST /friends/probe    {"code"}                       -> {"ok", "id", "nick"} if it is my code
    POST /friends/request  {"code", "id", "nick", "host"}  -> my screen asks "A aceita, B recusa"
    POST /friends/answer   {"id", "nick", "ok"}           -> they answered a request of mine
    POST /friends/ping     {"id"}                         -> {"ok", "id", "nick", "avatar", "game"} for a friend
    POST /friends/avatar   {"id"}                         -> {"ok", "png": base64} my own picture
    POST /friends/call     {"id", "key", "port"}          -> my screen: "<nick> quer jogar"
    POST /friends/hangup   {"id"}
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import socket
import time
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ModuleNotFoundError:  # Windows (tests): no lock, one process anyway
    fcntl = None

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0, 1
CODE_LEN = 6
PORT = 8092
REQUEST_TTL = 600.0    # an unanswered friend request is forgotten after 10 min
CALL_TTL = 120.0       # "quer jogar" stays 2 min
HUB_CALL_TTL = 660.0   # an invite through the hub lives up to 10 min there (the hub's list decides)
KEY_TTL = 4 * 3600.0   # a play key lasts one evening
KEY_USES = 6           # reconnects allowed with one key
PROBES_PER_MIN = 12    # wrong codes from anyone, per minute, before a pause


PHOTOS_KEEP = 5   # my own photos kept to choose again (config/avatars/<hash>.png, <= 96 KB each)


def keep_photo(folder: Path, data: bytes) -> str:
    """One more photo of my own: kept by its hash in `folder`; past PHOTOS_KEEP the oldest goes.
    -> "img:<hash>" (the same hash as faces.png_hash)."""
    h = hashlib.sha1(data).hexdigest()[:16]
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{h}.png"
    if p.is_file():
        os.utime(p)                       # sent again: it is the newest now
    else:
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
    for old in [f for f in photo_files(folder) if f != p][PHOTOS_KEEP - 1:]:
        try:
            old.unlink()
        except OSError:
            pass
    return "img:" + h


def photo_files(folder: Path) -> list:
    """My own photos, newest first."""
    try:
        fs = [p for p in folder.glob("*.png") if len(p.stem) == 16]
    except OSError:
        return []
    return sorted(fs, key=lambda p: p.stat().st_mtime, reverse=True)


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def clean_code(v) -> str:
    s = "".join(ch for ch in str(v or "").upper() if ch.isalnum())
    return s if len(s) == CODE_LEN and all(ch in ALPHABET for ch in s) else ""


def clean_nick(v, fallback: str = "") -> str:
    s = " ".join(str(v or "").split())[:20]
    return s or fallback


def clean_id(v) -> str:
    s = str(v or "")
    return s if 8 <= len(s) <= 40 and all(ch in "0123456789abcdef" for ch in s) else ""


class Friends:
    playing = None   # () -> {"name", "system"} of the game open now, or None (set by the server)

    def __init__(self, path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.data = self._load()
        self._probes: list[float] = []
        if not self.data["me"].get("id"):
            with self.edit() as d:
                d["me"]["id"] = d["me"]["id"] or secrets.token_hex(8)

    # -- file --------------------------------------------------------------------------
    @staticmethod
    def _empty() -> dict:
        return {"me": {}, "friends": {}, "incoming": {}, "outgoing": {}, "calls": {}, "keys": {},
                "replies": {}, "page_accept": {}, "history": {}}

    def _load(self) -> dict:
        d = self._empty()
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            raw = {}
        if isinstance(raw, dict):
            for k in d:
                if isinstance(raw.get(k), dict):
                    d[k] = raw[k]
            if isinstance(raw.get("seen"), list):   # friends the menu already told about
                d["seen"] = [i for i in map(clean_id, raw["seen"]) if i]
        me = d["me"]
        me["id"] = clean_id(me.get("id"))
        me["code"] = clean_code(me.get("code")) or new_code()
        me["nick"] = clean_nick(me.get("nick"), socket.gethostname()[:20] or "R36S")
        return d

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f, indent=1)
        os.replace(str(tmp), str(self.path))

    @contextmanager
    def edit(self):
        """Read-modify-write under a lock: the menu and the server may both write."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = open(str(self.path) + ".lock", "a")
        try:
            if fcntl:
                fcntl.flock(lock, fcntl.LOCK_EX)
            d = self._load()
            self._expire(d)
            yield d
            self._save(d)
            self.data = d
        finally:
            if fcntl:
                fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    def reload(self) -> dict:
        self.data = self._load()
        self._expire(self.data)
        return self.data

    def _expire(self, d: dict) -> None:
        now = self.clock()
        for k, ttl in (("incoming", REQUEST_TTL), ("outgoing", REQUEST_TTL), ("calls", CALL_TTL)):
            d[k] = {i: v for i, v in d[k].items()
                    if now - float(v.get("t", 0)) < (HUB_CALL_TTL if k == "calls" and v.get("cloud") else ttl)}
        d["keys"] = {k: v for k, v in d["keys"].items()
                     if float(v.get("exp", 0)) > now and int(v.get("uses", 0)) > 0}

    # -- me ----------------------------------------------------------------------------
    @property
    def me(self) -> dict:
        return self.data["me"]

    def set_nick(self, nick: str) -> str:
        with self.edit() as d:
            d["me"]["nick"] = clean_nick(nick, d["me"]["nick"])
        return self.me["nick"]

    def regenerate_code(self) -> str:
        with self.edit() as d:
            d["me"]["code"] = new_code()
        return self.me["code"]

    def remove(self, fid: str) -> bool:
        with self.edit() as d:
            gone = d["friends"].pop(fid, None) is not None
            d["keys"] = {k: v for k, v in d["keys"].items() if v.get("friend") != fid}
        return gone

    # -- my side of adding a friend (I typed their code) ---------------------------------
    def asked(self, fid: str, nick: str, host: str) -> None:
        with self.edit() as d:
            d["outgoing"][fid] = {"nick": clean_nick(nick, "Amigo"), "host": host, "t": self.clock()}

    def accept_incoming(self, fid: str) -> dict | None:
        """A on "<nick> quer ser seu amigo": saved here; the caller tells them."""
        with self.edit() as d:
            req = d["incoming"].pop(fid, None)
            if req:
                d["friends"][fid] = {"nick": req["nick"], "host": req["host"], "since": int(self.clock())}
        return req

    def refuse_incoming(self, fid: str) -> dict | None:
        with self.edit() as d:
            return d["incoming"].pop(fid, None)

    # -- calls -------------------------------------------------------------------------
    def own_picture(self):
        """My own picture's bytes (config/avatar.png, next to friends.json), when it is the one in use."""
        if not str(self.me.get("avatar") or "").startswith("img:"):
            return None
        try:
            return (self.path.parent / "avatar.png").read_bytes()
        except OSError:
            return None

    @property
    def photos_dir(self) -> Path:
        return self.path.parent / "avatars"

    def my_photos(self) -> list:
        """"img:<hash>" of my last own photos, newest first. The picture in use from before this
        list existed (config/avatar.png) joins it the first time."""
        own = self.path.parent / "avatar.png"
        if not self.me.get("photos_since") and own.is_file():   # once
            try:
                keep_photo(self.photos_dir, own.read_bytes())
            except OSError:
                pass
        if not self.me.get("photos_since"):
            with self.edit() as d:
                d["me"]["photos_since"] = int(time.time())
        return ["img:" + p.stem for p in photo_files(self.photos_dir)]

    def drop_photo(self, ref: str) -> bool:
        """Deletes one of my own photos (never a ready-made one). -> it was the one in use."""
        h = str(ref)[4:] if str(ref).startswith("img:") else ""
        if len(h) != 16 or not all(c in "0123456789abcdef" for c in h):
            return False
        try:
            (self.photos_dir / f"{h}.png").unlink()
        except OSError:
            pass
        if str(self.me.get("avatar") or "") == ref:
            with self.edit() as d:
                d["me"]["avatar"], d["me"]["avatar_dirty"] = "", True
            return True
        return False

    def use_photo(self, ref: str) -> bool:
        """One of my own photos goes back in use (copied to config/avatar.png; the hub hears it)."""
        h = str(ref)[4:]
        try:
            data = (self.photos_dir / f"{h}.png").read_bytes()
        except OSError:
            return False
        own = self.path.parent / "avatar.png"
        tmp = own.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(own)
        os.utime(self.photos_dir / f"{h}.png")
        with self.edit() as d:
            d["me"]["avatar"], d["me"]["avatar_dirty"] = ref, True
        return True

    def set_avatar(self, ref: str) -> None:
        with self.edit() as d:
            d["me"]["avatar"] = ref

    def note_friend(self, fid: str, **fields) -> None:
        """What a friend's console or the hub said about it: avatar, playing, seen_at, since."""
        keep = {k: v for k, v in fields.items() if k in ("avatar", "playing", "seen_at", "since")}
        with self.edit() as d:
            f = d["friends"].get(fid)
            if f is None:
                return
            for k, v in keep.items():
                if k == "since":
                    if v and (not f.get("since") or v < f["since"]):
                        f["since"] = int(v)   # the earliest one counts
                elif v is None:
                    f.pop(k, None)
                else:
                    f[k] = v

    def add_history(self, fids, game: dict) -> None:
        """A game played together: kept for each friend's profile (the last 20)."""
        if not game:
            return
        entry = {"game": str(game.get("name", ""))[:60], "system": str(game.get("system", ""))[:20],
                 "t": int(self.clock())}
        with self.edit() as d:
            for fid in fids:
                if fid in d["friends"]:
                    d["history"].setdefault(fid, []).append(entry)
                    d["history"][fid] = d["history"][fid][-20:]

    def make_key(self, fid: str, guest_nick: str = "") -> str:
        """A play key for a friend, or (guest_nick) for someone from a quick-match code."""
        key = secrets.token_urlsafe(18)
        with self.edit() as d:
            d["keys"][key] = {"friend": fid, "exp": self.clock() + KEY_TTL, "uses": KEY_USES}
            if guest_nick:
                d["keys"][key]["nick"] = clean_nick(guest_nick, "Convidado")
        return key

    def use_key(self, key: str) -> dict | None:
        """/ws?play=KEY: the friend this key was made for (one use spent), or None."""
        if not key:
            return None
        with self.edit() as d:
            k = d["keys"].get(key)
            if not k or (k.get("friend") not in d["friends"] and not k.get("nick")):
                return None
            k["uses"] = int(k["uses"]) - 1
            f = d["friends"].get(k["friend"]) or {"nick": k.get("nick", "Convidado")}
            return {"id": k["friend"], "nick": f["nick"]}

    def drop_call(self, fid: str) -> None:
        with self.edit() as d:
            d["calls"].pop(fid, None)

    # -- routes (no owner token: the code or a known id is the pass) --------------------
    def handle(self, path: str, body: dict, ip: str = "") -> tuple:
        """-> (status, reply dict). `ip` is the caller's address (its tailnet IP)."""
        body = body if isinstance(body, dict) else {}
        now = self.clock()
        self.reload()
        me = self.me
        fid = clean_id(body.get("id"))
        if path == "/friends/probe" or path == "/friends/request":
            self._probes = [t for t in self._probes if now - t < 60]
            if len(self._probes) >= PROBES_PER_MIN:
                return 429, {"ok": False, "error": "wait"}
            if clean_code(body.get("code")) != me["code"]:
                self._probes.append(now)
                return 403, {"ok": False, "error": "code"}
            if path == "/friends/probe":
                return 200, {"ok": True, "id": me["id"], "nick": me["nick"]}
            if not fid or fid == me["id"]:
                return 400, {"ok": False}
            with self.edit() as d:
                if fid in d["friends"]:
                    return 200, {"ok": True, "already": True, "id": me["id"], "nick": me["nick"]}
                d["incoming"][fid] = {"nick": clean_nick(body.get("nick"), "Amigo"),
                                      "host": str(body.get("host") or ip)[:80], "t": now}
            return 200, {"ok": True, "pending": True}
        if path == "/friends/answer":
            with self.edit() as d:
                req = d["outgoing"].pop(fid, None)
                if not req:
                    return 403, {"ok": False}
                if body.get("ok"):
                    d["friends"][fid] = {"nick": clean_nick(body.get("nick"), req["nick"]),
                                         "host": req["host"], "since": int(now)}
            return 200, {"ok": True}
        if fid not in self.data["friends"]:
            return 403, {"ok": False}
        if path == "/friends/ping":
            reply = {"ok": True, "id": me["id"], "nick": me["nick"], "avatar": str(me.get("avatar") or "")}
            if me.get("show_game") and self.playing:
                try:
                    g = self.playing()
                except Exception:  # noqa: BLE001
                    g = None
                if g:
                    reply["game"] = {"name": str(g.get("name", ""))[:60], "system": str(g.get("system", ""))[:20]}
            return 200, reply
        if path == "/friends/avatar":
            import base64
            data = self.own_picture()
            if not data:
                return 404, {"ok": False}
            return 200, {"ok": True, "png": base64.b64encode(data).decode()}
        if path == "/friends/call":
            key = str(body.get("key") or "")[:64]
            try:
                port = int(body.get("port") or 8090)
            except (TypeError, ValueError):
                port = 8090
            with self.edit() as d:
                d["calls"][fid] = {"nick": d["friends"][fid]["nick"], "t": now, "key": key, "port": port,
                                   "link": bool(body.get("link")), "game": body.get("game") or {}}
            return 200, {"ok": True}
        if path in ("/friends/hangup", "/friends/reply"):
            # the friend I invited said no (hangup) or yes (reply ok): the lobby shows it
            yes = path == "/friends/reply" and bool(body.get("ok"))
            with self.edit() as d:
                d["calls"].pop(fid, None)
                d["replies"][fid] = {"ok": yes, "t": now}
            return 200, {"ok": True}
        return 404, {"ok": False}


# -- the other console, over HTTP ------------------------------------------------------------
STREAM_PORT = 8090  # the same routes on ScreenBridge's own server, when its menu is closed


def post(host: str, path: str, body: dict, port: int = PORT, timeout: float = 3.0) -> tuple:
    """-> (status, reply) from another console; (0, {}) if nobody answered.
    The menu listens on PORT; with the menu closed the stream server (STREAM_PORT) answers."""
    st, r = _post(host, path, body, port, timeout)
    if st == 0 and port == PORT:
        st, r = _post(host, path, body, STREAM_PORT, timeout)
    return st, r


def _post(host: str, path: str, body: dict, port: int, timeout: float) -> tuple:
    import urllib.error
    import urllib.request
    req = urllib.request.Request(f"http://{host}:{port}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError):
        return 0, {}


def peers(status_json: dict) -> list:
    """Online tailnet peers from `tailscale status --json`: [{"host", "name", "online"}]."""
    out = []
    for p in (status_json.get("Peer") or {}).values():
        ips = p.get("TailscaleIPs") or []
        v4 = next((i for i in ips if "." in i), ips[0] if ips else "")
        if v4:
            out.append({"host": v4, "name": (p.get("HostName") or p.get("DNSName") or v4)[:40],
                        "online": bool(p.get("Online"))})
    return out


def find_by_code(code: str, peer_list: list, send=post) -> dict | None:
    """Ask each online peer's ScreenBridge whether this is its code. Only a peer that
    confirms the code counts: {"id", "nick", "host"}."""
    code = clean_code(code)
    if not code:
        return None
    for p in peer_list:
        if not p.get("online"):
            continue
        st, r = send(p["host"], "/friends/probe", {"code": code})
        if st == 200 and r.get("ok") and clean_id(r.get("id")):
            return {"id": r["id"], "nick": clean_nick(r.get("nick"), p["name"]), "host": p["host"]}
    return None


def presence(friend: dict, me_id: str, peer_list: list, send=post) -> str:
    return presence_info(friend, me_id, peer_list, send)[0]


def presence_info(friend: dict, me_id: str, peer_list: list, send=post) -> tuple:
    """(state, ping reply). state: "online" (ScreenBridge answers), "off" (on Tailscale but
    ScreenBridge does not answer: "ScreenBridge desligado"), "away" ("fora da rede").
    A friend met on the same Wi-Fi (not a Tailscale address) is asked directly."""
    host = friend.get("host", "")
    if not host:
        return "away", {}
    peer = next((p for p in peer_list if p["host"] == host), None)
    if peer is not None and not peer.get("online"):
        return "away", {}
    st, r = send(host, "/friends/ping", {"id": me_id}, timeout=1.5)
    if st == 200 and r.get("ok"):
        return "online", r
    return ("off" if peer is not None else "away"), {}


PRESENCE_TEXT = {"online": "online", "off": "ScreenBridge desligado", "away": "fora da rede"}


# -- cable link: the same ROM on both consoles (only its sha256 travels, never the ROM) ---------
_SHA_CACHE: dict = {}


def rom_sha256(path: str) -> str:
    """sha256 of a ROM file (cached by path, size and mtime: the R36S reads ~30 MB/s)."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    key = (path, st.st_size, st.st_mtime)
    if key not in _SHA_CACHE:
        h = hashlib.sha256()
        try:
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
        except OSError:
            return ""
        _SHA_CACHE[key] = h.hexdigest()
    return _SHA_CACHE[key]


def rom_tags(file: str) -> str:
    """Region and version from a ROM's file name, as No-Intro / GoodTools names write them:
    "Pokemon - Crystal (USA, Europe) (Rev 1) [!].gbc" -> "USA, Europe · Rev 1 · [!]"."""
    import re
    stem = os.path.splitext(os.path.basename(file or ""))[0]
    tags = [t.strip() for t in re.findall(r"\(([^)]*)\)", stem) if t.strip()]
    tags += ["[" + t.strip() + "]" for t in re.findall(r"\[([^\]]*)\]", stem) if t.strip()]
    return " · ".join(tags)[:80]


def link_game(game: dict) -> dict:
    """What a cable-link invite says about the game: name, system, the ROM's sha256, and the
    file's name (never its folder) with its region / version, so a friend can find the same copy."""
    path = str(game.get("path", ""))
    file = os.path.basename(path)[:120]
    return {"name": str(game.get("name", ""))[:80], "system": str(game.get("system", ""))[:20],
            "sha256": rom_sha256(path), "file": file, "tags": rom_tags(file)}


def same_rom(wanted: dict, games: list, sha=rom_sha256) -> tuple:
    """("same", game) when a ROM here has the friend's sha256; ("different", game) when only
    a game of that system with that name is here; ("missing", None) otherwise."""
    want = str((wanted or {}).get("sha256", "")).lower()
    system = (wanted or {}).get("system", "")
    name = str((wanted or {}).get("name", "")).lower()
    same_sys = [g for g in games if g.get("system") == system] or list(games)
    for g in same_sys:
        if want and sha(g.get("path", "")) == want:
            return "same", g
    for g in same_sys:
        if name and str(g.get("name", "")).lower() == name:
            return "different", g
    return "missing", None


def _series(name: str) -> str:
    """"Pokemon - Blue Version (USA, Europe)" -> "pokemon": what pairs of versions share."""
    base = str(name or "").split("(")[0].split(" - ")[0]
    return " ".join(base.lower().split())


def cable_partner(wanted: dict, games: list, sha=rom_sha256) -> tuple:
    """The link cable needs no same copy: each one plays their own game. -> ("same", g) for the
    friend's very file, ("different", g) for the same title, ("partner", g) for another version
    of the series (Red for Blue, Gold for Red: the cable joins Game Boy and Color), else
    ("missing", None)."""
    from .netplay import cable_ok, wireless_ok
    w = wanted or {}
    gba = wireless_ok(w.get("system"), w.get("name", ""))   # the GBA adapter pairs only GBA games
    cable = [g for g in games if cable_ok(g.get("system"), g.get("name", ""))
             and wireless_ok(g.get("system"), g.get("name", "")) == gba]
    m, g = same_rom(wanted, cable, sha) if cable else ("missing", None)
    if g is not None:
        return m, g
    series = _series(w.get("name", ""))
    if series:
        for g in cable:
            if _series(g.get("name", "")) == series:
                return "partner", g
    return "missing", None


# what the friend will get on A, so the invite says it before anyone picks
LINK_TEXT = {"same": "cada um no seu console", "different": "outra versão: vê a tela",
             "missing": "sem o jogo: vê a tela", "partner": "cabo, com o seu jogo"}


# -- consoles nearby: who has ScreenBridge open on the same Wi-Fi ------------------------------
# One UDP broadcast asks; each menu that is open answers with its nickname and friend codes, so
# a friend request needs no typing. A request still waits for the other console's A.
NEAR_PORT = 8093
NEAR_ASK = b"SBNEAR?1"
NEAR_REPLIES_PER_SEC = 20


def near_listen(info, port: int = NEAR_PORT, host: str = "0.0.0.0"):
    """Answer "who is near?" on the local network. info() -> dict, or None to stay quiet.
    -> the socket, or None when the port is taken."""
    import threading
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except OSError:
        return None

    def loop():
        sent: list[float] = []
        while True:
            try:
                data, addr = sock.recvfrom(64)
            except OSError:
                return
            if data != NEAR_ASK:
                continue
            now = time.monotonic()
            sent[:] = [t for t in sent if now - t < 1.0]
            if len(sent) >= NEAR_REPLIES_PER_SEC:
                continue
            try:
                d = info()
                if d:
                    sent.append(now)
                    sock.sendto(json.dumps(dict(d, sb="near", v=1)).encode(), addr)
            except Exception:  # noqa: BLE001 - one bad reply never stops the listener
                pass
    threading.Thread(target=loop, daemon=True).start()
    return sock


def broadcast_addrs() -> list:
    """The local networks' broadcast addresses (Wi-Fi, cable), never Tailscale's; at least
    255.255.255.255."""
    out = []
    try:
        import subprocess
        txt = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True,
                             timeout=2).stdout
        for line in txt.splitlines():
            parts = line.split()
            if len(parts) > 1 and (parts[1] == "lo" or parts[1].startswith("tailscale")):
                continue
            if "brd" in parts:
                b = parts[parts.index("brd") + 1]
                if b not in out:
                    out.append(b)
    except (OSError, ValueError, IndexError):
        pass
    return out + ["255.255.255.255"]


def near_scan(exclude=(), port: int = NEAR_PORT, wait: float = 1.5, targets=None) -> list:
    """Ask the local network who is near. -> [{"id", "nick", "code", "hub_code", "hub_id",
    "host"}] by nickname, without the ids in `exclude` (this console)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    found: dict = {}
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        end = time.monotonic() + wait
        asks = [0.0, wait / 3]  # twice: one lost packet on Wi-Fi is common
        start = time.monotonic()
        while True:
            now = time.monotonic()
            while asks and now - start >= asks[0]:
                asks.pop(0)
                for t in targets or broadcast_addrs():
                    try:
                        sock.sendto(NEAR_ASK, (t, port))
                    except OSError:
                        pass
            left = end - now
            if left <= 0:
                break
            sock.settimeout(min(left, 0.1))
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                d = json.loads(data)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("sb") != "near":
                continue
            fid = clean_id(d.get("id"))
            if not fid or fid in exclude:
                continue
            found[fid] = {"id": fid, "nick": clean_nick(d.get("nick"), "Console"),
                          "code": clean_code(d.get("code")), "hub_code": clean_code(d.get("hub_code")),
                          "hub_id": clean_id(d.get("hub_id")), "host": addr[0]}
    finally:
        sock.close()
    return sorted(found.values(), key=lambda p: p["nick"].lower())


def serve(store: "Friends", port: int = PORT, host: str = "0.0.0.0"):
    """The menu's own listener for the routes above (the stream may be off). -> server or None."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(min(n, 4096)) or b"{}") if n <= 4096 else None
            except ValueError:
                body = None
            if body is None or not self.path.startswith("/friends/"):
                status, reply = 400, {"ok": False}
            else:
                status, reply = store.handle(self.path, body, self.client_address[0])
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):  # quiet
            pass

    try:
        srv = ThreadingHTTPServer((host, port), H)
    except OSError:
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
