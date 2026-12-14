"""Thin Linux uinput / evdev wrapper (stdlib only: os, fcntl, struct)."""

from __future__ import annotations

import fcntl
import os
import struct

# --- event types / codes (linux/input-event-codes.h) -------------------------
EV_SYN, EV_KEY, EV_REL, EV_ABS, EV_MSC = 0x00, 0x01, 0x02, 0x03, 0x04
SYN_REPORT = 0
REL_X, REL_Y, REL_WHEEL = 0x00, 0x01, 0x08
ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05
ABS_HAT0X, ABS_HAT0Y = 0x10, 0x11
ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x2F, 0x35, 0x36, 0x39
ABS_MAX, KEY_MAX = 0x3F, 0x2FF
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 0x110, 0x111, 0x112
BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST = 0x130, 0x131, 0x133, 0x134
BTN_TL, BTN_TR, BTN_TL2, BTN_TR2 = 0x136, 0x137, 0x138, 0x139
BTN_SELECT, BTN_START, BTN_MODE, BTN_THUMBL, BTN_THUMBR = 0x13A, 0x13B, 0x13C, 0x13D, 0x13E
BTN_TOOL_FINGER, BTN_TOUCH = 0x145, 0x14A
BTN_DPAD_UP = 0x220
INPUT_PROP_POINTER, INPUT_PROP_DIRECT = 0x00, 0x01
BUS_USB, BUS_VIRTUAL = 0x03, 0x06

NAMES = {k: v for k, v in globals().items() if k.startswith(("ABS_", "BTN_", "REL_")) and isinstance(v, int)}


def code_from_name(name: str) -> int:
    name = name.strip().upper()
    if name in NAMES:
        return NAMES[name]
    return int(name, 0)


# --- ioctls -------------------------------------------------------------------
def _IOC(d, t, nr, size):
    return (d << 30) | (size << 16) | (ord(t) << 8) | nr


UI_SET_EVBIT = _IOC(1, "U", 100, 4)
UI_SET_KEYBIT = _IOC(1, "U", 101, 4)
UI_SET_RELBIT = _IOC(1, "U", 102, 4)
UI_SET_ABSBIT = _IOC(1, "U", 103, 4)
UI_SET_PROPBIT = _IOC(1, "U", 110, 4)
UI_DEV_CREATE = _IOC(0, "U", 1, 0)
UI_DEV_DESTROY = _IOC(0, "U", 2, 0)

EVIOCGID = _IOC(2, "E", 0x02, 8)
EVIOCGRAB = _IOC(1, "E", 0x90, 4)


def EVIOCGNAME(n):
    return _IOC(2, "E", 0x06, n)


def EVIOCGPHYS(n):
    return _IOC(2, "E", 0x07, n)


def EVIOCGBIT(ev, n):
    return _IOC(2, "E", 0x20 + ev, n)


def EVIOCGABS(code):
    return _IOC(2, "E", 0x40 + code, 24)


INPUT_EVENT = struct.Struct("@llHHi")  # struct input_event (timeval + type/code/value)
UINPUT_USER_DEV = struct.Struct("=80sHHHHI256i")
ABSINFO = struct.Struct("=6i")  # value, min, max, fuzz, flat, resolution


def uinput_available() -> tuple[bool, str]:
    path = "/dev/uinput"
    if not os.path.exists(path):
        return False, "/dev/uinput missing (modprobe uinput)"
    if not os.access(path, os.W_OK):
        return False, "/dev/uinput not writable (run as root)"
    return True, "ok"


class UInputDevice:
    def __init__(self, name: str, keys=(), rels=(), abs_axes: dict | None = None, props=(),
                 vendor: int = 0x1209, product: int = 0x5342, version: int = 1, bustype: int = BUS_VIRTUAL):
        self.name = name
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        abs_axes = abs_axes or {}
        try:
            if keys:
                fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
                for k in keys:
                    fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
            if rels:
                fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_REL)
                for r in rels:
                    fcntl.ioctl(self.fd, UI_SET_RELBIT, r)
            if abs_axes:
                fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_ABS)
                for a in abs_axes:
                    fcntl.ioctl(self.fd, UI_SET_ABSBIT, a)
            for p in props:
                fcntl.ioctl(self.fd, UI_SET_PROPBIT, p)
            absmax, absmin, absfuzz, absflat = [0] * 64, [0] * 64, [0] * 64, [0] * 64
            for code, info in abs_axes.items():
                mn, mx = info[0], info[1]
                absmin[code], absmax[code] = mn, mx
                absfuzz[code] = info[2] if len(info) > 2 else 0
                absflat[code] = info[3] if len(info) > 3 else 0
            os.write(self.fd, UINPUT_USER_DEV.pack(name.encode()[:79], bustype, vendor, product, version, 0,
                                                   *absmax, *absmin, *absfuzz, *absflat))
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except Exception:
            os.close(self.fd)
            raise

    def emit(self, events, syn: bool = True) -> None:
        buf = b"".join(INPUT_EVENT.pack(0, 0, t, c, v) for t, c, v in events)
        if syn:
            buf += INPUT_EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0)
        os.write(self.fd, buf)

    def close(self) -> None:
        if self.fd >= 0:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            except OSError:
                pass
            os.close(self.fd)
            self.fd = -1


# --- evdev inspection (used by the gamepad merge and diagnostics) --------------
def _bits(buf: bytes) -> set[int]:
    out = set()
    for i, byte in enumerate(buf):
        for b in range(8):
            if byte & (1 << b):
                out.add(i * 8 + b)
    return out


def inspect_device(path: str) -> dict:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        name = bytearray(256)
        fcntl.ioctl(fd, EVIOCGNAME(256), name, True)
        ident = bytearray(8)
        fcntl.ioctl(fd, EVIOCGID, ident, True)
        bustype, vendor, product, version = struct.unpack("=4H", ident)
        phys = bytearray(256)
        try:
            fcntl.ioctl(fd, EVIOCGPHYS(256), phys, True)
        except OSError:  # uinput devices without a phys answer ENOENT
            phys = bytearray()
        ev = bytearray(4)
        fcntl.ioctl(fd, EVIOCGBIT(0, 4), ev, True)
        evs = _bits(ev)
        keys, absd, rels = set(), {}, set()
        if EV_KEY in evs:
            kb = bytearray(KEY_MAX // 8 + 1)
            fcntl.ioctl(fd, EVIOCGBIT(EV_KEY, len(kb)), kb, True)
            keys = _bits(kb)
        if EV_REL in evs:
            rb = bytearray(2)
            fcntl.ioctl(fd, EVIOCGBIT(EV_REL, 2), rb, True)
            rels = _bits(rb)
        if EV_ABS in evs:
            ab = bytearray(ABS_MAX // 8 + 1)
            fcntl.ioctl(fd, EVIOCGBIT(EV_ABS, len(ab)), ab, True)
            for code in _bits(ab):
                ai = bytearray(ABSINFO.size)
                fcntl.ioctl(fd, EVIOCGABS(code), ai, True)
                absd[code] = ABSINFO.unpack(ai)
        return {"path": path, "name": name.rstrip(b"\0").decode(errors="replace"),
                "bustype": bustype, "vendor": vendor, "product": product, "version": version,
                "phys": phys.rstrip(b"\0").decode(errors="replace"),
                "ev": evs, "keys": keys, "abs": absd, "rels": rels}
    finally:
        os.close(fd)


def list_devices() -> list[dict]:
    out = []
    try:
        names = sorted(os.listdir("/dev/input"), key=lambda n: (len(n), n))
    except OSError:
        return out
    for n in names:
        if n.startswith("event"):
            try:
                out.append(inspect_device("/dev/input/" + n))
            except OSError:
                continue
    return out


def is_gamepad(d: dict) -> bool:
    return EV_KEY in d["ev"] and (BTN_SOUTH in d["keys"] or BTN_DPAD_UP in d["keys"] or BTN_START in d["keys"])
