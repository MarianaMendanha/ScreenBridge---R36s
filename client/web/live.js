/* A guest of the room watches through Cloudflare Realtime when the console streams there
   (server/screenbridge/live.py): the console sends each frame once, Cloudflare hands it to
   every spectator. The chat, the pad and the sound stay on the console's WebSocket.
   Anything that fails leaves the picture on the WebSocket, as before. */
(() => {
  "use strict";
  let cur = null, busy = false, failedFor = "", retryAt = 0;

  async function post(hub, path, body) {
    const r = await fetch(hub + path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) throw new Error(j.error || "HTTP " + r.status);
    return j;
  }

  function gathered(pc, ms) {
    if (pc.iceGatheringState === "complete") return Promise.resolve();
    return new Promise((res) => {
      const t = setTimeout(res, ms);
      pc.addEventListener("icegatheringstatechange", () => { if (pc.iceGatheringState === "complete") { clearTimeout(t); res(); } });
    });
  }

  async function connect(live) {
    busy = true;
    const pc = new RTCPeerConnection({ iceServers: [{ urls: "stun:stun.cloudflare.com:3478" }] });
    const me = { pc, dc: null, watch: live.watch };
    cur = me;
    try {
      const s = await post(live.hub, "/v1/live/watch", { watch: live.watch });
      await pc.setRemoteDescription({ type: "offer", sdp: s.sdp });
      await pc.setLocalDescription(await pc.createAnswer());
      await gathered(pc, 3000);
      const ch = await post(live.hub, "/v1/live/watch/ready", { watch: live.watch, sessionId: s.sessionId, sdp: pc.localDescription.sdp });
      if (cur !== me) { pc.close(); return; }
      // Only the id: tried on Cloudflare (17/12/2026), a channel opened here with ordered /
      // maxPacketLifeTime set was closed by the SFU at once; the defaults receive everything.
      const dc = pc.createDataChannel(ch.channel || "frames", { negotiated: true, id: ch.id });
      dc.binaryType = "arraybuffer";
      me.dc = dc;
      const giveUp = setTimeout(() => { if (dc.readyState !== "open") fail(me, "não abriu"); }, 10000);
      dc.onopen = () => { clearTimeout(giveUp); window.SB.setLive(true); window.SB.send({ t: "live_on" }); };
      dc.onmessage = (ev) => { if (typeof ev.data !== "string") window.SB.frame(ev.data); };
      dc.onclose = () => fail(me, "fechou");
      pc.onconnectionstatechange = () => { if (pc.connectionState === "failed") fail(me, "falhou"); };
    } catch (e) {
      fail(me, e && e.message || String(e));
    } finally {
      busy = false;
    }
  }

  function fail(me, why) {
    if (cur !== me) return;
    failedFor = me.watch;
    retryAt = Date.now() + 60000;
    stop();
    if (window.console) console.info("ScreenBridge: imagem pela Cloudflare indisponível (" + why + "); seguindo pelo console");
  }

  function stop() {
    const was = cur;
    cur = null;
    if (!was) return;
    if (was.dc) { was.dc.onclose = null; was.dc.onmessage = null; try { was.dc.close(); } catch { } }
    try { was.pc.close(); } catch { }
    if (window.SB) { window.SB.setLive(false); window.SB.send({ t: "live_off" }); }
  }

  function onRoom(m) {
    const live = m && m.live;
    if (!window.SB || !window.SB.isGuest()) return;
    if (!live || !live.hub || !live.watch) { if (cur) stop(); return; }
    if (cur && cur.watch === live.watch) return;
    if (cur) stop();
    if (busy || typeof RTCPeerConnection !== "function") return;
    if (failedFor === live.watch && Date.now() < retryAt) return;
    connect(live);
  }

  window.SBlive = { onRoom, stop, active: () => !!(cur && cur.dc && cur.dc.readyState === "open") };
})();
