"""Profile pictures of friends (and of this console), round, for the menu.

A picture is named by a short reference, the same in friends.json, on the hub and between
consoles:
    "preset:<name>"   one of the ready-made ones (client/web/avatars/<name>.png)
    "img:<hash>"      a picture of its own: 96x96 PNG, the hash is its sha1 (first 16 hex)
    ""                none: the nickname's initial on a colour

Pictures of friends are fetched once (fetch(friend id, hash) -> PNG bytes) and kept under
~/.cache/screenbridge/faces/. Decoding is pure Python for PNG (thumbs.py), on any system.
"""

from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path

from .. import config as config_mod
from ..library import CACHE_DIR as _CACHE
from . import thumbs
from .lobby import AVATAR_RGB, Sprite, _bgra, disc_sprite, initial_of

PRESET_DIR = config_mod.PROJECT_ROOT / "client" / "web" / "avatars"
FACE_DIR = _CACHE / "faces"
OWN = config_mod.PROJECT_ROOT / "config" / "avatar.png"
PHOTOS = OWN.parent / "avatars"   # my last own photos (friends.keep_photo)
PNG_MAX = 96 * 1024
_REF = re.compile(r"^(preset:[a-z]{2,16}|img:[0-9a-f]{16})$")
COLORS = list(AVATAR_RGB.values())


def presets() -> list:
    """The ready-made pictures' names, in a stable order."""
    try:
        return sorted(p.stem for p in PRESET_DIR.glob("*.png"))
    except OSError:
        return []


def clean_ref(v) -> str:
    s = str(v or "")
    if not _REF.match(s):
        return ""
    if s.startswith("preset:") and s[7:] not in presets():
        return ""
    return s


def png_hash(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:16]


def valid_png(data: bytes) -> bool:
    """A PNG or a JPEG (Telegram sends JPEG), small: profile pictures only."""
    return (isinstance(data, (bytes, bytearray)) and 0 < len(data) <= PNG_MAX
            and (data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff"))


def path_of(ref: str) -> Path | None:
    """Where the picture is on this console, if it is."""
    if ref.startswith("preset:"):
        return PRESET_DIR / f"{ref[7:]}.png"
    if ref.startswith("img:"):
        h = ref[4:]
        try:
            if OWN.is_file() and png_hash(OWN.read_bytes()) == h:
                return OWN
        except OSError:
            pass
        mine = PHOTOS / f"{h}.png"
        return mine if mine.is_file() else FACE_DIR / f"{h}.png"
    return None


def save_face(data: bytes) -> str:
    """A friend's picture received: kept by its hash. -> its reference, or ""."""
    if not valid_png(data):
        return ""
    h = png_hash(data)
    try:
        FACE_DIR.mkdir(parents=True, exist_ok=True)
        (FACE_DIR / f"{h}.png").write_bytes(data)   # .png even for a JPEG: the decoders look at the bytes
    except OSError:
        return ""
    return "img:" + h


def save_own(data: bytes) -> str:
    """This console's own picture (from the phone/PC page or Telegram). -> its reference."""
    if not valid_png(data):
        return ""
    OWN.parent.mkdir(parents=True, exist_ok=True)
    tmp = OWN.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(OWN)
    from ..friends import keep_photo
    try:
        keep_photo(PHOTOS, data)
    except OSError:
        pass
    return "img:" + png_hash(data)


def own_png(ref: str) -> bytes | None:
    """The PNG of this console's own picture, when `ref` is it."""
    p = path_of(ref) if ref.startswith("img:") else None
    try:
        return p.read_bytes() if p and p.is_file() else None
    except OSError:
        return None


def colour_of(nick: str):
    return COLORS[sum(map(ord, nick or "?")) % len(COLORS)]


class Faces:
    """Round sprites of pictures, made once per size; missing ones fetched in the background."""

    def __init__(self, fetch=None, on_ready=None):
        self.fetch = fetch            # fetch(friend id, hash) -> PNG bytes or None
        self.on_ready = on_ready
        self.cache: dict = {}
        self.pending: set = set()
        self.lock = threading.Lock()

    def want(self, fid: str, ref: str) -> None:
        if not ref.startswith("img:") or not self.fetch:
            return
        p = path_of(ref)
        h = ref[4:]
        if (p and p.is_file()) or h in self.pending:
            return
        self.pending.add(h)

        def get():
            try:
                data = self.fetch(fid, h)
                if data and png_hash(data) == h and save_face(data):
                    with self.lock:
                        self.cache.clear()
                    if self.on_ready:
                        self.on_ready()
            except Exception:  # noqa: BLE001 - the initial stays
                pass
            finally:
                self.pending.discard(h)
        threading.Thread(target=get, daemon=True).start()

    def sprite(self, ref: str, nick: str, size: int, bg, ring=None, fid: str = "") -> Sprite:
        ref = clean_ref(ref)
        key = (ref, nick if not ref else "", size, bg, ring)
        sp = self.cache.get(key)
        if sp is not None:
            return sp
        thumb = None
        p = path_of(ref) if ref else None
        if p is not None and p.is_file():
            thumb = thumbs.load(str(p), size, size, bg, cache_dir=FACE_DIR / "sized", cover=True)
        elif ref and fid:
            self.want(fid, ref)
        ring_w = max(2, size // 22) if ring else 0
        if thumb is not None:
            rows = thumb.rows
            sp = disc_sprite(size, lambda y: rows[y], bg, ring, ring_w)
        else:
            col = colour_of(nick)
            solid = _bgra(col) * size
            sp = disc_sprite(size, lambda y: solid, bg, ring, ring_w)
            sp.letter = initial_of(nick)
            sp.letter_bg = col
        with self.lock:
            if len(self.cache) > 200:
                self.cache.clear()
            self.cache[key] = sp
        return sp

    def draw(self, c, cx: int, cy: int, ref: str, nick: str, size: int, bg, text_mid, ring=None,
             fid: str = "") -> None:
        sp = self.sprite(ref, nick, size, bg, ring, fid)
        sp.draw(c, cx, cy)
        letter = getattr(sp, "letter", None)
        if letter:
            fs = 30 if size >= 60 else 16 if size >= 28 else 14
            text_mid(c, int(cx), cy, letter, fs, (255, 255, 255), sp.letter_bg, align="center")
