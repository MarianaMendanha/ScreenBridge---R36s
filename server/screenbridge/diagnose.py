"""`python3 -m screenbridge --diagnose` — probe everything without streaming.

Prints what works on this device and writes sample captures to /tmp so you
can check that the capture really shows the game (not a black console).
Read-only: changes nothing on the system.
"""

from __future__ import annotations

import os
import platform
import sys
import time

from . import __version__


def _hdr(t):
    print(f"\n== {t} " + "=" * max(0, 60 - len(t)))


def run(cfg) -> int:
    print(f"ScreenBridge {__version__} diagnostics")
    print(f"python {sys.version.split()[0]} | {platform.platform()} | uid={os.getuid() if hasattr(os, 'getuid') else '?'}")
    _hdr("encoders")
    from .streaming.encoder import PillowEncoder, TurboJpegEncoder, benchmark
    encoders = []
    for cls in (TurboJpegEncoder, PillowEncoder):
        try:
            e = cls()
            encoders.append(e)
            print(f"[ok]   {e.name} ({e.path})")
        except Exception as ex:  # noqa: BLE001
            print(f"[--]   {cls.name}: {ex}")

    _hdr("capture backends")
    from .capture import _build
    good = None
    for name in ("drm", "fbdev"):
        src = _build(name, cfg, None)
        try:
            src.open()
            t0 = time.perf_counter()
            n = 20
            for _ in range(n):
                f = src.grab()
            ms = (time.perf_counter() - t0) * 1000 / n
            nonzero = sum(1 for b in bytes(f.data[: 64 * 1024]) if b) / 65536.0
            print(f"[ok]   {name}: {f.width}x{f.height} {f.fmt} pitch={f.pitch} grab={ms:.2f} ms  "
                  f"non-black={nonzero:.0%}  {src.describe()}")
            if nonzero < 0.02:
                print("       WARNING: image is (almost) all black - this backend may not see the game layer")
            for e in encoders:
                jpeg = e.encode(f, 70)
                path = f"/tmp/screenbridge_{name}_{e.name}.jpg"
                with open(path, "wb") as fh:
                    fh.write(jpeg)
                print(f"       {e.name}: {benchmark(e, f, 70, 10):.2f} ms/frame, {len(jpeg) / 1024:.1f} KB -> {path}")
            good = good or name
        except Exception as ex:  # noqa: BLE001
            print(f"[--]   {name}: {ex}")
        finally:
            try:
                src.close()
            except Exception:
                pass

    _hdr("input")
    try:
        from .input.uinput import is_gamepad, list_devices, uinput_available
        ok, why = uinput_available()
        print(f"[{'ok' if ok else '--'}]   uinput: {why}")
        for d in list_devices():
            kind = "gamepad" if is_gamepad(d) else ("touch" if 0x14A in d["keys"] else
                                                    ("mouse" if 0x110 in d["keys"] else "other"))
            axes = ",".join(hex(a) for a in sorted(d["abs"]))
            print(f"       {d['path']}: '{d['name']}' [{kind}] vid={d['vendor']:04x} pid={d['product']:04x} abs={axes}")
    except Exception as ex:  # noqa: BLE001
        print(f"[--]   input inspection failed: {ex}")

    _hdr("running emulators")
    names = ("retroarch", "drastic", "ppsspp", "mupen64plus", "emulationstation", "citra", "melonds")
    try:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    with open(f"/proc/{pid}/comm") as fh:
                        comm = fh.read().strip()
                except OSError:
                    continue
                if any(n in comm.lower() for n in names):
                    print(f"       pid {pid}: {comm}")
    except OSError:
        print("       (no /proc)")

    _hdr("network")
    from .system.discovery import local_ipv4_addresses
    port = cfg.getint("server", "port")
    for ip in local_ipv4_addresses():
        print(f"       http://{ip}:{port}/")

    _hdr("result")
    if good and encoders:
        print(f"READY: capture={good} encoder={encoders[0].name}")
        return 0
    print("NOT READY: see messages above and docs/TROUBLESHOOTING.md")
    return 1
