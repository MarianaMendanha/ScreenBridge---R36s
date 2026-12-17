"""Cover art for the ScreenBridge entry in Ports, in the colours of the chosen theme.

    python3 -m screenbridge.cover            # create/update (also done by the menu and the server)
    python3 -m screenbridge.cover remove     # undo (used by uninstall.sh)

For each Ports folder holding our launcher (ScreenBridge.sh) it writes
images/ScreenBridge-image.png and points the launcher's entry in gamelist.xml
at it. Careful with the user's files:
  * gamelist.xml is changed only if it parses as XML, by inserting text (the
    rest of the file stays byte-for-byte), and a backup is kept the first time;
  * an image the user picked for ScreenBridge is never replaced;
  * the PNG is rewritten only when the theme changed (the theme is stored in it).
EmulationStation reads gamelists at start: the cover shows after it restarts.
"""

from __future__ import annotations

import os
import re
import struct
import sys
import threading
import zlib
from pathlib import Path
from xml.etree import ElementTree

LAUNCHER = "ScreenBridge.sh"
IMAGE = "ScreenBridge-image.png"
REL_IMAGE = "./images/" + IMAGE
MARK = "ScreenBridge"  # <developer> of entries we created (removed on uninstall)
W, H = 400, 300
# Ready-made covers for the 10 themes ship in the package (python3 -m screenbridge.cover build):
# changing the theme only copies a small file instead of drawing the logo on the console's CPU.
PREBUILT = Path(__file__).resolve().parent / "covers"


def render(ui: dict):
    """The cover: only the app's icon (same palette as the console menu), on a transparent
    background. Returns (w, h, RGBA bytes)."""
    from .console_ui import theme as themes
    p = themes.palette(ui.get("appearance", "dark"), ui.get("theme", "ametista"))
    size = 260
    # drawn over black and over white: the difference gives each pixel's transparency
    black = themes.logo_rows(size, p["LOGO"][0], p["LOGO"][1], (0, 0, 0), ss=3)
    white = themes.logo_rows(size, p["LOGO"][0], p["LOGO"][1], (255, 255, 255), ss=3)
    x0, y0 = (W - size) // 2, (H - size) // 2
    out = bytearray(W * H * 4)
    for y, (rb, rw) in enumerate(zip(black, white)):
        for x in range(len(rb) // 4):
            o = x * 4
            a = 255 - (rw[o + 1] - rb[o + 1])
            if a <= 0:
                continue
            a = min(255, a)
            d = ((y0 + y) * W + x0 + x) * 4
            out[d:d + 4] = bytes((min(255, rb[o + 2] * 255 // a), min(255, rb[o + 1] * 255 // a),
                                  min(255, rb[o] * 255 // a), a))
    return W, H, bytes(out)


def png_bytes(img, text: str = "") -> bytes:
    """Encode (w, h, RGBA bytes) as a PNG with no dependency."""
    w, h, rgba = img
    raw = bytearray()
    for y in range(h):
        raw += b"\x00" + rgba[y * w * 4:(y + 1) * w * 4]

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    if text:
        out += chunk(b"tEXt", b"screenbridge\x00" + text.encode())
    return out + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


def _theme_key(ui: dict) -> str:
    return f"{ui.get('theme', 'ametista')}:{ui.get('appearance', 'dark')}:v2"


def write_image(folder: Path, ui: dict) -> bool:
    """Write images/ScreenBridge-image.png unless it already has this theme. True if written."""
    path = folder / "images" / IMAGE
    key = _theme_key(ui)
    try:
        if b"screenbridge\x00" + key.encode() in path.read_bytes()[:200]:
            return False
    except OSError:
        pass
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    ready = PREBUILT / f"{ui.get('theme', 'ametista')}-{ui.get('appearance', 'dark')}.png"
    tmp.write_bytes(ready.read_bytes() if ready.is_file() else png_bytes(render(ui), key))
    os.replace(tmp, path)
    return True


# ---- gamelist.xml ------------------------------------------------------------------
_ENTRY = re.compile(r"<game\b[^>]*>(?:(?!</game>).)*?<path>\s*(?:\./)?" + re.escape(LAUNCHER)
                    + r"\s*</path>(?:(?!</game>).)*?</game>", re.S)
_NEW = ("\t<game>\n\t\t<path>./" + LAUNCHER + "</path>\n\t\t<name>ScreenBridge</name>\n"
        "\t\t<desc>Espelhe a tela do console no PC ou no iPad e use toque e mouse por lá.</desc>\n"
        "\t\t<image>" + REL_IMAGE + "</image>\n\t\t<developer>" + MARK + "</developer>\n\t</game>\n")


def _valid(text: str) -> bool:
    try:
        ElementTree.fromstring(text.encode("utf-8"))
        return True
    except ElementTree.ParseError:
        return False


def _save(path: Path, old: str, new: str) -> None:
    if not _valid(new):
        raise ValueError("resultado inválido")  # never write a broken gamelist
    backup = path.with_name(path.name + ".screenbridge-backup")
    if old and not backup.exists():
        backup.write_text(old, encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    os.replace(tmp, path)


def link_gamelist(folder: Path) -> str:
    """Make the launcher's gamelist entry show our image. Returns what was done."""
    path = folder / "gamelist.xml"
    if not path.exists():
        _save(path, "", '<?xml version="1.0"?>\n<gameList>\n' + _NEW + "</gameList>\n")
        return "criado"
    old = path.read_text(encoding="utf-8")
    if not _valid(old):
        return "ignorado (gamelist.xml inválido)"
    m = _ENTRY.search(old)
    if m:
        block = m.group(0)
        img = re.search(r"<image>\s*(.*?)\s*</image>", block, re.S)
        if img:
            return "ok" if img.group(1) == REL_IMAGE else "mantido (imagem escolhida pelo usuário)"
        end = block.rfind("</game>")
        indent = re.search(r"\n([ \t]*)<path>", block)
        tag = "<image>" + REL_IMAGE + "</image>"
        line = block.rfind("\n", 0, end) + 1
        if block[line:end].strip():  # "</game>" shares a line with other content
            block2 = block[:end] + tag + block[end:]
        else:
            block2 = block[:line] + (indent.group(1) if indent else "\t\t") + tag + "\n" + block[line:]
        _save(path, old, old[:m.start()] + block2 + old[m.end():])
        return "imagem adicionada"
    close = old.rfind("</gameList>")
    if close < 0:
        return "ignorado (sem </gameList>)"
    _save(path, old, old[:close] + _NEW + old[close:])
    return "entrada adicionada"


def unlink_gamelist(folder: Path) -> str:
    path = folder / "gamelist.xml"
    try:
        old = path.read_text(encoding="utf-8")
    except OSError:
        return "sem gamelist"
    m = _ENTRY.search(old)
    if not m or not _valid(old):
        return "nada a desfazer"
    block = m.group(0)
    if "<developer>" + MARK + "</developer>" in block:  # whole entry was ours
        start = old.rfind("\n", 0, m.start()) + 1
        tail = m.end() + (1 if old[m.end():m.end() + 1] == "\n" else 0)
        new = old[:start] + old[tail:] if not old[start:m.start()].strip() else old[:m.start()] + old[m.end():]
    else:  # only the image line was ours
        new = old[:m.start()] + re.sub(r"[ \t]*<image>\s*" + re.escape(REL_IMAGE) + r"\s*</image>\n?", "", block) \
            + old[m.end():]
    if new == old:
        return "nada a desfazer"
    _save(path, old, new)
    return "removido"


# ---- entry points ----------------------------------------------------------------------
def folders() -> list[Path]:
    """Ports folders where our launcher is installed."""
    from . import platforms
    return [Path(d) for d in platforms.detect().existing_ports_dirs() if (Path(d) / LAUNCHER).is_file()]


def update(ui: dict | None = None, dirs=None) -> list[str]:
    """Create/refresh the cover for the current theme. Never raises (it is cosmetic)."""
    if ui is None:
        from . import config as config_mod
        from . import settings_store
        ui = settings_store.current_ui(config_mod.load())
    done = []
    for d in (folders() if dirs is None else dirs):
        try:
            wrote = write_image(Path(d), ui)
            done.append(f"{d}: imagem {'atualizada' if wrote else 'já atual'}, gamelist {link_gamelist(Path(d))}")
        except Exception as e:  # noqa: BLE001 - read-only card, odd file...: skip
            done.append(f"{d}: não foi possível ({e})")
    return done


def remove(dirs=None) -> list[str]:
    done = []
    for d in (folders() if dirs is None else dirs):
        d = Path(d)
        try:
            msg = unlink_gamelist(d)
            (d / "images" / IMAGE).unlink()
            done.append(f"{d}: {msg}, imagem apagada")
        except FileNotFoundError:
            done.append(f"{d}: {msg}")
        except Exception as e:  # noqa: BLE001
            done.append(f"{d}: não foi possível ({e})")
    return done


_latest: list = []  # newest theme waiting for the background worker
_lock = threading.Lock()


def update_async(ui: dict | None = None) -> None:
    """Refresh in the background; quick theme changes collapse into one update (newest wins)."""
    with _lock:
        busy = bool(_latest)
        _latest[:] = [ui]
    if not busy:
        threading.Thread(target=_worker, daemon=True).start()


def _worker() -> None:
    while True:
        with _lock:
            ui = _latest[0]
        update(ui)
        with _lock:
            if _latest[0] is ui:
                _latest.clear()
                return


def build(out: Path = PREBUILT) -> list[str]:
    """Write the 10 ready-made covers (development; they ship in the package)."""
    from .console_ui import theme as themes
    out.mkdir(exist_ok=True)
    done = []
    for appearance, theme in themes.ORDER:
        ui = {"theme": theme, "appearance": appearance}
        (out / f"{theme}-{appearance}.png").write_bytes(png_bytes(render(ui), _theme_key(ui)))
        done.append(f"{theme}-{appearance}.png")
    return done


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    out = remove() if argv[:1] == ["remove"] else build() if argv[:1] == ["build"] else update()
    print("\n".join(out) or "Nenhuma pasta Ports com o ScreenBridge.sh encontrada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
