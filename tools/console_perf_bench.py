#!/usr/bin/env python3
"""ScreenBridge performance bench for the R36S (read-only, stdlib only).

Run ON THE CONSOLE (SSH), as root, with ScreenBridge installed and running:

    cd /storage/screenbridge/server && python3 ../tools/console_perf_bench.py [--label NAME]

Phases (about 2.5 minutes in all):
  1. base   (45 s): nobody watching. System CPU, RAM, temperature, clocks.
  2. stream (60 s): this script connects to the local ScreenBridge as a viewer
                    (ws://127.0.0.1:8090), starts the stream and acks every
                    frame like the browser does. Same samples + the server's
                    own per-second stats (capture/encode ms, fps, area...).
  3. micro  (~20 s, after the viewer left): cost of each step of the frame
                    pipeline on this CPU, measured on the real scanout buffer:
                    copy from DRM, crc32, strip compare (as now / with memcmp),
                    libjpeg-turbo full frame, RGB->YUV, Hantro full frame,
                    and Hantro vs turbo for patch sizes.

Leave a game running (moving picture) for representative numbers; run once
with --label menu on the EmulationStation menu if you want a light baseline.
Nothing is written except the result JSON in /tmp.
"""

import argparse
import base64
import ctypes
import json
import os
import socket
import struct
import sys
import time
import zlib


# --------------------------------------------------------------------------- sampling
def read_stat():
    with open("/proc/stat") as f:
        lines = [l.split() for l in f if l.startswith("cpu")]
    out = {}
    for p in lines:
        v = [int(x) for x in p[1:]]
        out[p[0]] = (sum(v), v[3] + (v[4] if len(v) > 4 else 0))
    return out


def meminfo():
    d = {}
    with open("/proc/meminfo") as f:
        for l in f:
            k, v = l.split(":", 1)
            d[k] = int(v.split()[0])
    return d


def temps():
    out = []
    i = 0
    while os.path.exists(f"/sys/class/thermal/thermal_zone{i}/temp"):
        try:
            out.append(int(open(f"/sys/class/thermal/thermal_zone{i}/temp").read()) / 1000.0)
        except (OSError, ValueError):
            pass
        i += 1
    return out


def cpufreqs():
    out = []
    for c in range(8):
        p = f"/sys/devices/system/cpu/cpu{c}/cpufreq/scaling_cur_freq"
        if os.path.exists(p):
            try:
                out.append(int(open(p).read()) // 1000)
            except (OSError, ValueError):
                pass
    return out


def find_pids(needle="screenbridge"):
    pids = []
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == os.getpid():
            continue
        try:
            cmd = open(f"/proc/{d}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if needle in cmd and "perf_bench" not in cmd and " ctl" not in cmd:
            pids.append(int(d))
    return pids


def proc_cpu_ticks(pid):
    try:
        f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
        return int(f[11]) + int(f[12])  # utime + stime
    except (OSError, IndexError, ValueError):
        return 0


def proc_rss_kb(pid):
    try:
        for l in open(f"/proc/{pid}/status"):
            if l.startswith("VmRSS"):
                return int(l.split()[1])
    except OSError:
        pass
    return 0


def top_procs(n=6):
    """Busiest processes over 2 s (to know what game is running)."""
    a = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            a[int(d)] = proc_cpu_ticks(int(d))
    time.sleep(2.0)
    hz = os.sysconf("SC_CLK_TCK")
    res = []
    for pid, t0 in a.items():
        t1 = proc_cpu_ticks(pid)
        if t1 > t0:
            try:
                name = open(f"/proc/{pid}/comm").read().strip()
            except OSError:
                name = "?"
            res.append((round((t1 - t0) / hz / 2.0 * 100, 1), pid, name))
    res.sort(reverse=True)
    return res[:n]


class Sampler:
    def __init__(self):
        self.hz = os.sysconf("SC_CLK_TCK")
        self.rows = []

    def run(self, seconds, tick=None):
        pids = find_pids()
        s0, t0 = read_stat(), time.monotonic()
        p0 = {p: proc_cpu_ticks(p) for p in pids}
        end = t0 + seconds
        while time.monotonic() < end:
            nxt = time.monotonic() + 1.0
            while time.monotonic() < nxt:
                if tick:
                    tick(min(0.05, nxt - time.monotonic()))
                else:
                    time.sleep(max(0.0, nxt - time.monotonic()))
            s1, t1 = read_stat(), time.monotonic()
            p1 = {p: proc_cpu_ticks(p) for p in pids}
            row = {"t": round(t1, 2)}
            for k in s1:
                dt, di = s1[k][0] - s0[k][0], s1[k][1] - s0[k][1]
                row[k] = round(100.0 * (1 - di / dt), 1) if dt > 0 else 0.0
            row["sb_cpu_pct_one_core"] = round(sum(p1[p] - p0.get(p, p1[p]) for p in p1) / self.hz / (t1 - t0) * 100, 1)
            row["sb_rss_mb"] = round(sum(proc_rss_kb(p) for p in pids) / 1024.0, 1)
            m = meminfo()
            row["mem_avail_mb"] = round(m.get("MemAvailable", 0) / 1024.0, 1)
            row["swap_used_mb"] = round((m.get("SwapTotal", 0) - m.get("SwapFree", 0)) / 1024.0, 1)
            tz = temps()
            row["temp_c"] = max(tz) if tz else None
            row["mhz"] = cpufreqs()
            self.rows.append(row)
            s0, t0, p0 = s1, t1, p1
        return self.rows


def summarize(rows, skip=3):
    rows = rows[skip:] or rows
    if not rows:
        return {}
    keys = [k for k in rows[0] if k not in ("t", "mhz") and isinstance(rows[0][k], (int, float))]
    out = {}
    for k in keys:
        vals = [r[k] for r in rows if isinstance(r.get(k), (int, float))]
        if vals:
            vals.sort()
            out[k] = {"avg": round(sum(vals) / len(vals), 1), "p95": vals[int(0.95 * (len(vals) - 1))],
                      "max": vals[-1]}
    mhz = [m for r in rows for m in r.get("mhz", [])]
    if mhz:
        out["mhz_avg"] = round(sum(mhz) / len(mhz))
    return out


# --------------------------------------------------------------------------- viewer
class Viewer:
    """Minimal WebSocket viewer: start the stream, ack every frame."""

    def __init__(self, host, port):
        self.s = socket.create_connection((host, port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET /ws HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                        "User-Agent: sb-perf-bench\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise RuntimeError("server closed during handshake")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError("no websocket upgrade: " + head.split(b"\r\n")[0].decode(errors="replace"))
        self.s.setblocking(False)
        self.stats, self.frames, self.bytes = [], 0, 0
        self.sizes = set()      # picture sizes in the frame headers (resolution check)

    def send(self, obj):
        data = json.dumps(obj).encode()
        n = len(data)
        head = struct.pack("!BB", 0x81, 0x80 | n) if n < 126 else struct.pack("!BBH", 0x81, 0x80 | 126, n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.s.setblocking(True)
        self.s.sendall(head + mask + body)
        self.s.setblocking(False)

    def _frames(self):
        while True:
            b = self.buf
            if len(b) < 2:
                return
            op, n, off = b[0] & 0x0F, b[1] & 0x7F, 2
            if n == 126:
                if len(b) < 4:
                    return
                n, off = struct.unpack("!H", b[2:4])[0], 4
            elif n == 127:
                if len(b) < 10:
                    return
                n, off = struct.unpack("!Q", b[2:10])[0], 10
            if len(b) < off + n:
                return
            payload, self.buf = b[off:off + n], b[off + n:]
            yield op, payload

    def pump(self, timeout):
        import select
        r, _, _ = select.select([self.s], [], [], timeout)
        if not r:
            return
        try:
            chunk = self.s.recv(1 << 20)
        except BlockingIOError:
            return
        if not chunk:
            raise RuntimeError("server closed the connection")
        self.buf += chunk
        for op, payload in self._frames():
            if op == 0x1:
                try:
                    m = json.loads(payload)
                except ValueError:
                    continue
                if m.get("t") == "stats":
                    self.stats.append(m)
                elif m.get("t") == "pin":
                    raise RuntimeError("console asks for a PIN; turn the PIN off for the bench")
            elif op == 0x2 and payload[:1] == b"S" and payload[1] in (1, 2):
                seq = struct.unpack_from("<I", payload, 4)[0]
                tc = struct.unpack_from("<d", payload, 8)[0]
                self.frames += 1
                self.sizes.add(struct.unpack_from("<HH", payload, 24))
                self.bytes += len(payload)
                self.send({"t": "ack", "seq": seq, "tc": tc, "decode_ms": 0, "ok": True})
            elif op == 0x9:  # ping -> pong
                self.s.setblocking(True)
                self.s.sendall(struct.pack("!BB", 0x8A, 0x80 | len(payload)) + b"\0\0\0\0" + payload)
                self.s.setblocking(False)

    def close(self):
        try:
            self.send({"t": "stop"})
            self.s.close()
        except OSError:
            pass


# --------------------------------------------------------------------------- micro
def timeit(fn, n=20):
    fn()
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000.0)
    ts.sort()
    return {"median_ms": round(ts[len(ts) // 2], 3), "min_ms": round(ts[0], 3)}


def micro():
    from screenbridge.capture.drm import DrmCapture
    from screenbridge.capture.base import Frame
    from screenbridge.streaming.encoder import TurboJpegEncoder
    res = {}
    cap = DrmCapture()
    cap.open()
    try:
        fr = cap.grab()
        res["frame"] = {"w": fr.width, "h": fr.height, "pitch": fr.pitch, "fmt": fr.fmt, **cap.describe()}
        res["grab_copy_from_scanout"] = timeit(cap.grab)
        data = bytes(fr.data)
        prev = bytearray(data)
        prev[-100] ^= 0xFF
        prev = bytes(prev)
        res["crc32_full"] = timeit(lambda: zlib.crc32(data))
        pitch, h, s = fr.pitch, fr.height, 16
        n = (h + s - 1) // s

        def cmp_slices():
            for i in range(n):
                a, b = i * s * pitch, min((i + 1) * s, h) * pitch
                if data[a:b] != prev[a:b]:
                    pass
        res["strip_compare_slices_now"] = timeit(cmp_slices)
        libc = ctypes.CDLL(None)
        libc.memcmp.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        pa = ctypes.cast(ctypes.c_char_p(data), ctypes.c_void_p).value
        pb = ctypes.cast(ctypes.c_char_p(prev), ctypes.c_void_p).value

        def cmp_memcmp():
            for i in range(n):
                a, b = i * s * pitch, min((i + 1) * s, h) * pitch
                libc.memcmp(pa + a, pb + a, b - a)
        res["strip_compare_memcmp"] = timeit(cmp_memcmp)
        res["bytes_slice_copy_full"] = timeit(lambda: data[1:])

        tj = TurboJpegEncoder()
        res["turbo_full_q80"] = timeit(lambda: tj.encode(fr, 80, "420"))
        try:
            from screenbridge.streaming.hwjpeg import HantroJpegEncoder
            hw = HantroJpegEncoder(soft=tj)
            res["hantro_device"] = hw.device
            res["hantro_full_q80"] = timeit(lambda: hw._encode_hw(fr, 80))
            # where the YUV planes go: one context per size (0.2.17+) or a single one (0.2.16)
            if hasattr(hw, "_context"):
                ctx = hw._context(fr.width, fr.height)
                planes, strides = ctx.plane_ptrs, ctx.strides
            else:
                hw._configure(fr.width, fr.height)
                planes, strides = hw.plane_ptrs, hw.strides
            lib = tj.lib
            src = ctypes.c_char_p(data)

            def yuv():
                lib.tjEncodeYUVPlanes(tj.handle, ctypes.cast(src, ctypes.c_void_p), fr.width, pitch, fr.height,
                                      3 if fr.fmt == "BGRX" else 2, planes, strides, 2, 2048)
            res["rgb_to_yuv420_full_cpu"] = timeit(yuv)
            for rows in (48, 64, 96, 128, 192, 256, 336):
                sub = Frame(data[:rows * pitch], fr.width, rows, pitch, fr.fmt)
                t = time.perf_counter()
                hw._encode_hw(sub, 80)  # first use of this height: sets the hardware up
                res[f"hantro_first_{rows}rows_ms"] = round((time.perf_counter() - t) * 1000.0, 3)
                res[f"hantro_patch_{rows}rows"] = timeit(lambda: hw._encode_hw(sub, 80))
                res[f"turbo_patch_{rows}rows"] = timeit(lambda: tj.encode(sub, 80, "420"))
            # CPU time (not wall) of one hardware frame: what the game loses
            c0, t0 = time.process_time(), time.perf_counter()
            for _ in range(20):
                hw._encode_hw(fr, 80)
            res["hantro_full_cpu_ms"] = round((time.process_time() - c0) / 20 * 1000, 3)
            res["hantro_full_wall_ms"] = round((time.perf_counter() - t0) / 20 * 1000, 3)
            c0 = time.process_time()
            for _ in range(10):
                tj.encode(fr, 80, "420")
            res["turbo_full_cpu_ms"] = round((time.process_time() - c0) / 10 * 1000, 3)
            res["hantro_full_kb"] = round(len(hw._encode_hw(fr, 80)) / 1024.0, 1)
            res["turbo_full_kb"] = round(len(tj.encode(fr, 80, "420")) / 1024.0, 1)
            hw.close()
        except Exception as e:  # noqa: BLE001
            res["hantro_error"] = str(e)
    finally:
        cap.close()
    return res


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="game")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--base", type=int, default=45)
    ap.add_argument("--stream", type=int, default=60)
    ap.add_argument("--no-micro", action="store_true")
    a = ap.parse_args()
    sys.path.insert(0, os.getcwd())
    out = {"label": a.label, "when": time.strftime("%Y-%m-%d %H:%M:%S"), "uname": os.uname().release,
           "screenbridge_pids": find_pids()}
    try:
        out["version"] = open(os.path.join(os.getcwd(), "..", "VERSION")).read().strip()
    except OSError:
        pass
    print("busiest processes:", top_procs())
    out["top_before"] = top_procs()

    print(f"[1/3] base: {a.base}s, nobody watching...")
    out["base"] = summarize(Sampler().run(a.base))
    print(json.dumps(out["base"]))

    print(f"[2/3] stream: {a.stream}s with a local viewer...")
    v = Viewer(a.host, a.port)
    v.send({"t": "hello", "client": "bench", "sid": "bench-" + os.urandom(4).hex()})
    v.send({"t": "start"})
    t0 = time.monotonic()
    rows = Sampler().run(a.stream, tick=v.pump)
    dt = time.monotonic() - t0
    v.close()
    out["stream"] = summarize(rows)
    out["stream"]["viewer_fps"] = round(v.frames / dt, 1)
    out["stream"]["viewer_kbps"] = round(v.bytes * 8 / 1000.0 / dt)
    out["stream"]["picture_sizes"] = sorted(v.sizes)
    keys = ("capture_fps", "sent_fps", "capture_ms", "encode_ms", "frame_kb", "area_pct", "e2e_ms", "server_cpu",
            "system_cpu", "temp_c", "encoder", "backend", "paced", "torn_retries", "skipped_unchanged")
    st = v.stats[3:] or v.stats
    agg = {}
    for k in keys:
        vals = [s.get(k) for s in st if s.get(k) is not None]
        if vals and all(isinstance(x, (int, float)) for x in vals):
            agg[k] = round(sum(vals) / len(vals), 2)
        elif vals:
            agg[k] = vals[-1]
    out["server_stats"] = agg
    print(json.dumps(out["stream"]))
    print(json.dumps(agg))

    if not a.no_micro:
        print("[3/3] micro benchmarks on the real scanout buffer...")
        time.sleep(3)
        try:
            out["micro"] = micro()
        except Exception as e:  # noqa: BLE001
            out["micro"] = {"error": repr(e)}
        print(json.dumps(out["micro"], indent=1))
    path = f"/tmp/sb_perf_{a.label}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    print("saved", path)


if __name__ == "__main__":
    main()
