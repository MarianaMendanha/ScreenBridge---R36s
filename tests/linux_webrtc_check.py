"""Checks the console's WebRTC library against an independent WebRTC stack.

Runs the server side (screenbridge.streaming.rtc + the bundled
vendor/linux-aarch64/libdatachannel.so.0.24) against aiortc playing the
browser: offer/answer, data channel open, unordered + no resends as
negotiated, 40 KB frames intact, close. Linux aarch64 (the console's CPU):

    docker run --rm --platform linux/arm64 -v "$PWD:/src" python:3.12-slim sh -c '
      pip install -q aiortc && python3 /src/tests/linux_webrtc_check.py'
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from aiortc import RTCPeerConnection, RTCSessionDescription  # noqa: E402

from screenbridge.streaming.rtc import RtcLib, RtcPeer  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""), flush=True)


async def main():
    lib = RtcLib.load()
    check("bundled library loads", lib is not None and "vendor" in lib.path, lib.path if lib else "not found")
    loop = asyncio.get_running_loop()
    q = asyncio.Queue()
    peer = RtcPeer(lib, lambda ev: loop.call_soon_threadsafe(q.put_nowait, ev))
    ev = await asyncio.wait_for(q.get(), 5)
    check("offer with the console's addresses", ev["t"] == "offer" and "a=candidate" in ev["sdp"])

    browser = RTCPeerConnection()
    got, opened = [], asyncio.Event()

    @browser.on("datachannel")
    def on_dc(ch):
        browser.ch = ch
        ch.on("message", lambda m: got.append(m))
        opened.set()

    await browser.setRemoteDescription(RTCSessionDescription(ev["sdp"], "offer"))
    await browser.setLocalDescription(await browser.createAnswer())
    peer.answer(browser.localDescription.sdp)
    t0 = time.monotonic()
    ev = await asyncio.wait_for(q.get(), 10)
    await asyncio.wait_for(opened.wait(), 5)
    check("data channel opens", ev["t"] == "open", f"{(time.monotonic() - t0) * 1000:.0f} ms")
    ch = browser.ch
    check("unordered, no resends (as the browser sees it)", ch.ordered is False and ch.maxRetransmits == 0,
          f"ordered={ch.ordered} maxRetransmits={ch.maxRetransmits}")
    check("remote message limit read", peer.max_message >= 65536, str(peer.max_message))

    frames = [bytes([i]) * 40000 for i in range(60)]
    for f in frames:
        check_sent = peer.send(f)
        if not check_sent:
            break
        await asyncio.sleep(0.005)
    for _ in range(100):
        if len(got) >= len(frames):
            break
        await asyncio.sleep(0.02)
    intact = all(len(m) == 40000 and m == bytes([m[0]]) * 40000 for m in got)
    check("40 KB frames arrive intact", len(got) >= 57 and intact, f"{len(got)}/{len(frames)} received")
    check("too big for the channel: refused (server falls back to WebSocket)", not peer.send(b"x" * (peer.max_message + 1)))

    peer.close()
    await asyncio.sleep(0.5)
    check("close", peer.closed and not peer.open)
    await browser.close()
    print(f"{sum(results)}/{len(results)} PASS")
    return all(results)


sys.exit(0 if asyncio.run(main()) else 1)
