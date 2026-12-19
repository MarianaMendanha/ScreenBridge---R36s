"""How many frames a room guest may have on the way (a WebSocket through Tailscale Funnel).

On the cable or the home Wi-Fi the round trip is a few ms, and the fixed `max_inflight`
(1-3 frames) keeps the picture both fresh and fluid. Through the Funnel it is 80-300 ms:
two frames per round trip gave a guest 5-11 frames a second (measured with
tools/remote_link_bench.py), and more frames than the link carries only wait in the relay's
queue (tailscaled takes every byte from the console at once, so the server never sees its
socket back up) and arrive late.

So each guest gets its own window, set from what its acks say (TCP Vegas, in frames): every
ack gives the time from send to ack; the smallest one seen lately is the path with nothing
waiting (`base`). With `w` frames on the way and a round trip of `rtt`, about
w * (1 - base/rtt) of them are waiting in a queue somewhere. Below ALPHA the link has room:
one more frame per round trip. Above BETA a queue is building: one less, at most once per
round trip. Judged on the smallest of the last few round trips: a packet lost and sent
again delays one or two frames by a round trip (TCP holds what follows), which is not a
queue and should not shrink the window. Frames the window does not let through are not queued: the guest gets the newest
one when an ack frees a place (the server keeps only the latest pending frame).

Nothing here encodes anything: a slower guest just gets fewer of the same frames.
"""

from __future__ import annotations

import collections

ALPHA, BETA = 0.5, 1.5     # frames waiting in the network: grow below, shrink above
MIN_W, MAX_W = 1.0, 8.0
START_W = 2.0
BASE_S = 20.0              # the smallest round trip is remembered this long (the path may change)
RECENT = 4                 # a queue shows in every ack; a resent packet only in a few


class FrameWindow:
    def __init__(self, start: float = START_W):
        self.w = start
        self.base = 0.0                     # smallest recent round trip, s (0 = none yet)
        self.srtt = 0.0                     # smoothed round trip, s
        self.mins = collections.deque()     # (time, rtt): a running minimum over BASE_S
        self.sent: dict = {}                # seq -> (time sent, the window was full)
        self.cut_at = 0.0
        self.recent = collections.deque(maxlen=RECENT)  # last round trips: a lost packet's spike is not a queue

    def limit(self) -> int:
        return max(1, int(self.w))

    def on_send(self, seq: int, now: float, inflight: int) -> None:
        """`inflight`: frames on the way, this one included."""
        self.sent[seq] = (now, inflight >= self.limit())
        if len(self.sent) > 64:  # acks never came (page reloaded): forget the oldest
            for k in sorted(self.sent)[:len(self.sent) - 64]:
                del self.sent[k]

    def on_ack(self, seq: int, now: float, decode_s: float = 0.0) -> None:
        rec = self.sent.pop(seq, None)
        for k in [k for k in self.sent if k < seq]:  # in order: older ones were shown or skipped
            del self.sent[k]
        if rec is None:
            return
        t_sent, full = rec
        rtt = max(0.001, now - t_sent - max(0.0, decode_s))
        self.srtt = rtt if not self.srtt else self.srtt + 0.125 * (rtt - self.srtt)
        while self.mins and self.mins[-1][1] >= rtt:
            self.mins.pop()
        self.mins.append((now, rtt))
        while now - self.mins[0][0] > BASE_S:
            self.mins.popleft()
        self.base = self.mins[0][1]
        self.recent.append(rtt)
        queued = self.w * (1.0 - self.base / min(self.recent))
        if queued > BETA:
            if now >= self.cut_at:
                self.w = max(MIN_W, self.w - 1.0)
                self.cut_at = now + self.srtt
        elif queued < ALPHA and full:  # only a window in use proves the link took it
            self.w = min(MAX_W, self.w + 1.0 / self.w)

    def stall_s(self) -> float:
        """How long without any ack before the server stops waiting for one."""
        return min(3.0, max(1.0, 4.0 * self.srtt))

    def reset(self) -> None:
        self.sent.clear()
