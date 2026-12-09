"""Fake memory cards with saves, as on the R36S (Arch-R), for tests and for trying the page."""

import os
import struct
import sys
import time


def param_sfo(entries: dict) -> bytes:
    """A minimal PSP PARAM.SFO with string entries."""
    keys = list(entries)
    key_table = b"".join(k.encode() + b"\0" for k in keys)
    key_table += b"\0" * (-len(key_table) % 4)
    datas = [entries[k].encode() + b"\0" for k in keys]
    sizes = [len(d) + (-len(d) % 4) for d in datas]
    key_start = 20 + 16 * len(keys)
    data_start = key_start + len(key_table)
    index, k_off, d_off = b"", 0, 0
    for k, d, size in zip(keys, datas, sizes):
        index += struct.pack("<HHIII", k_off, 0x0204, len(d), size, d_off)
        k_off += len(k) + 1
        d_off += size
    data = b"".join(d + b"\0" * (size - len(d)) for d, size in zip(datas, sizes))
    return b"\0PSF" + struct.pack("<IIII", 0x101, key_start, data_start, len(keys)) + index + key_table + data


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
       b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82")


def write(path, data, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    if mtime:
        os.utime(path, (mtime, mtime))


def make_cards(base: str) -> dict:
    """tf1/tf2 like the R36S: PSP saves, PS1 next to the ROM, DraStic in nds/backup, MAME noise."""
    t = time.time() - 86400
    tf1, tf2 = os.path.join(base, "tf1"), os.path.join(base, "tf2")
    sd = os.path.join(tf1, "psp", "PSP", "SAVEDATA", "ULUS10336DATA0")
    write(os.path.join(sd, "PARAM.SFO"), param_sfo({"TITLE": "God of War®: Ghost of Sparta",
                                                    "SAVEDATA_TITLE": "Ruins of Atlantis",
                                                    "SAVEDATA_DETAIL": "Total Time: 00:14:48"}), t)
    write(os.path.join(sd, "ICON0.PNG"), PNG, t)
    write(os.path.join(sd, "DATA.BIN"), b"gow-progress-1" * 50, t)
    write(os.path.join(tf1, "psp", "God of War.iso"), b"iso")
    write(os.path.join(tf2, "psx", "Spyro 2 - Riptos Rage.chd"), b"rom")
    write(os.path.join(tf2, "psx", "Spyro 2 - Riptos Rage.srm"), b"MC" + b"\1" * 300, t)
    write(os.path.join(tf2, "psx", "Spyro 2 - Riptos Rage.state.auto"), b"state")  # not a save
    write(os.path.join(tf2, "psx", "media", "images", "Spyro 2 - Riptos Rage.png"), PNG)
    write(os.path.join(tf2, "nds", "Pokemon Diamond.nds"), b"rom")
    write(os.path.join(tf2, "nds", "backup", "Pokemon Diamond.dsv"), b"dsv" * 100, t)
    write(os.path.join(tf2, "mame2003", "nvram", "720.nv"), b"nv")  # noise
    write(os.path.join(tf2, "bios", "neocd.srm"), b"bios")              # not a game
    write(os.path.join(tf2, "gba", "Advance Wars (USA).gba"), b"rom")
    write(os.path.join(tf2, "gba", "Advance Wars (USA).srm"), b"aw" * 64, t)
    return {"tf1": tf1, "tf2": tf2, "env": f"tf1={tf1};tf2={tf2}"}


if __name__ == "__main__":
    print(make_cards(sys.argv[1])["env"])
