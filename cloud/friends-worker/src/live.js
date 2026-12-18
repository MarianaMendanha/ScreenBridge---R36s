// "Sala com muitos espectadores": the console's picture through Cloudflare Realtime (SFU).
//
// The console publishes its frames once, on one DataChannel of an SFU session; every
// spectator's page pulls that channel from its own SFU session. The App Secret stays here
// (Worker secret REALTIME_APP_TOKEN): consoles and pages only see session ids and SDP.
//
// Free allowance: 1,000 GB of egress a month (SFU and TURN together). The console reports
// what it sent times how many spectators it has; past the monthly cap (default 900 GB,
// the admin page changes it or turns spectators off) new sessions are refused.
//
// Flow (developers.cloudflare.com/realtime/sfu/get-started/connection-patterns/):
//   sessions/new -> datachannels/establish (the SFU offers) -> renegotiate (our answer)
//   -> datachannels/new (local on the console's session, remote on a spectator's)
//   -> each side opens a negotiated channel with the id it got.

export const SFU_BASE = "https://rtc.live.cloudflare.com/v1";
export const CHANNEL = "frames";
export const CHANNEL_OPTS = { ordered: true, maxPacketLifeTime: 1500 };  // a late frame is dropped, not resent forever
export const DEFAULT_CAP_GB = 900;
export const WATCH_S = 6 * 3600;          // a spectator link lives as long as the room's stream
const GB = 1024 ** 3;

export class SfuError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

/** Thin client of the Realtime SFU HTTPS API. fetchImpl is injectable for tests. */
export class Sfu {
  constructor(appId, secret, fetchImpl = (...a) => fetch(...a)) {
    this.appId = appId; this.secret = secret; this.fetch = fetchImpl;
  }

  async call(method, path, body) {
    const r = await this.fetch(`${SFU_BASE}/apps/${this.appId}${path}`, {
      method,
      headers: { authorization: `Bearer ${this.secret}`, "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let data = {};
    try { data = await r.json(); } catch {}
    if (!r.ok || data.errorCode) throw new SfuError(502, `realtime: ${data.errorDescription || data.errorCode || r.status}`);
    return data;
  }

  /** A new session with its DataChannel transport; -> {sessionId, offer} (the SFU's offer). */
  async open() {
    const s = await this.call("POST", "/sessions/new");
    const e = await this.call("POST", `/sessions/${s.sessionId}/datachannels/establish`,
      { dataChannel: { location: "remote", dataChannelName: "server-events" } });
    if (!e.sessionDescription || e.sessionDescription.type !== "offer") throw new SfuError(502, "realtime: sem oferta");
    return { sessionId: s.sessionId, offer: e.sessionDescription.sdp };
  }

  async answer(sessionId, sdp) {
    await this.call("PUT", `/sessions/${sessionId}/renegotiate`, { sessionDescription: { type: "answer", sdp } });
  }

  /** -> the channel id the endpoint opens (negotiated) */
  async channel(sessionId, remoteOf) {
    const ch = { location: remoteOf ? "remote" : "local", dataChannelName: CHANNEL, ...CHANNEL_OPTS };
    if (remoteOf) ch.sessionId = remoteOf;
    const r = await this.call("POST", `/sessions/${sessionId}/datachannels/new`, { dataChannels: [ch] });
    const got = (r.dataChannels || [])[0] || {};
    if (got.errorCode || typeof got.id !== "number") throw new SfuError(502, `realtime: ${got.errorDescription || "canal"}`);
    return got.id;
  }
}

const SDP_MAX = 16384;
function sdpOf(body) {
  const s = String(body.sdp || "");
  if (!s.startsWith("v=0") || s.length > SDP_MAX) throw new SfuError(400, "sdp inválido");
  return s;
}
const okId = (s) => typeof s === "string" && /^[A-Za-z0-9_-]{8,128}$/.test(s);

function month(now) {
  return new Date(now * 1000).toISOString().slice(0, 7);
}

/** The live part of the hub: tables, the month's usage and the routes. */
export class Live {
  /** hub: the Hub (sql, now, meta, limit); sfu: an Sfu or null when Realtime is not set up */
  constructor(hub, sfu) {
    this.hub = hub; this.sfu = sfu;
    hub.sql(`CREATE TABLE IF NOT EXISTS live (dev TEXT PRIMARY KEY, session TEXT NOT NULL, watch TEXT NOT NULL DEFAULT '',
      created INTEGER NOT NULL)`);
    hub.sql(`CREATE TABLE IF NOT EXISTS live_watchers (session TEXT PRIMARY KEY, watch TEXT NOT NULL, created INTEGER NOT NULL)`);
  }

  // -- the month's usage and the cap ---------------------------------------------------------
  usage() {
    const now = this.hub.now(), m = month(now);
    let u = {};
    try { u = JSON.parse(this.hub.meta("live_usage") || "{}"); } catch {}
    if (u.month !== m) u = { month: m, bytes: 0 };
    const cap = Number(this.hub.meta("live_cap_gb") || DEFAULT_CAP_GB);
    const off = this.hub.meta("live_off") === "1";
    return { month: u.month, bytes: u.bytes, gb: +(u.bytes / GB).toFixed(3), cap_gb: cap, off,
      allowed: !off && u.bytes < cap * GB, configured: !!this.sfu };
  }

  addUsage(bytes) {
    const u = this.usage();
    const n = Math.max(0, Math.min(Math.floor(Number(bytes) || 0), 20 * GB));  // one report: at most 20 GB
    this.hub.meta("live_usage", JSON.stringify({ month: u.month, bytes: u.bytes + n }));
    return this.usage();
  }

  check() {
    if (!this.sfu) throw new SfuError(501, "espectadores pela Cloudflare ainda não configurados");
    const u = this.usage();
    if (u.off) throw new SfuError(503, "espectadores pela Cloudflare desligados");
    if (!u.allowed) throw new SfuError(503, "limite de dados do mês atingido");
  }

  expire() {
    const now = this.hub.now();
    this.hub.sql("DELETE FROM live WHERE created < ?", now - WATCH_S);
    this.hub.sql("DELETE FROM live_watchers WHERE created < ?", now - WATCH_S);
  }

  // -- the console (its device token) --------------------------------------------------------
  async start(dev) {
    this.check();
    this.expire();
    const { sessionId, offer } = await this.sfu.open();
    this.hub.sql("INSERT OR REPLACE INTO live (dev, session, watch, created) VALUES (?, ?, '', ?)", dev.id, sessionId, this.hub.now());
    return { ok: true, sessionId, sdp: offer };
  }

  async ready(dev, body) {
    const row = this.hub.one("SELECT * FROM live WHERE dev = ?", dev.id);
    if (!row || row.session !== body.sessionId) throw new SfuError(404, "sessão desconhecida");
    await this.sfu.answer(row.session, sdpOf(body));
    const id = await this.sfu.channel(row.session, null);
    const watch = this.hub.newWatch();
    this.hub.sql("UPDATE live SET watch = ? WHERE dev = ?", watch, dev.id);
    return { ok: true, id, watch, channel: CHANNEL, ...CHANNEL_OPTS };
  }

  stop(dev) {
    const row = this.hub.one("SELECT watch FROM live WHERE dev = ?", dev.id);
    this.hub.sql("DELETE FROM live WHERE dev = ?", dev.id);
    if (row && row.watch) this.hub.sql("DELETE FROM live_watchers WHERE watch = ?", row.watch);
    return { ok: true };
  }

  report(dev, body) {
    if (!this.hub.one("SELECT 1 AS x FROM live WHERE dev = ?", dev.id)) throw new SfuError(404, "sem transmissão");
    const u = this.addUsage(body.bytes);
    return { ok: true, allowed: u.allowed, gb: u.gb, cap_gb: u.cap_gb };
  }

  // -- a spectator's page (no account: the watch key of the room is the pass) -----------------
  async watch(body, ip) {
    this.check();
    this.hub.limit("watch_ip", ip || "?");
    const row = okId(body.watch) && this.hub.one("SELECT session FROM live WHERE watch = ?", body.watch);
    if (!row) throw new SfuError(404, "transmissão encerrada");
    const { sessionId, offer } = await this.sfu.open();
    this.hub.sql("INSERT OR REPLACE INTO live_watchers (session, watch, created) VALUES (?, ?, ?)", sessionId, body.watch, this.hub.now());
    return { ok: true, sessionId, sdp: offer };
  }

  async watchReady(body) {
    const w = okId(body.sessionId) && this.hub.one("SELECT watch FROM live_watchers WHERE session = ?", body.sessionId);
    if (!w || w.watch !== body.watch) throw new SfuError(404, "sessão desconhecida");
    const pub = this.hub.one("SELECT session FROM live WHERE watch = ?", w.watch);
    if (!pub) throw new SfuError(404, "transmissão encerrada");
    await this.sfu.answer(body.sessionId, sdpOf(body));
    const id = await this.sfu.channel(body.sessionId, pub.session);
    return { ok: true, id, channel: CHANNEL, ...CHANNEL_OPTS };
  }

  // -- admin -------------------------------------------------------------------------------
  adminState() {
    const n = (this.hub.one("SELECT COUNT(*) AS n FROM live") || {}).n || 0;
    return { ...this.usage(), streams: n };
  }

  adminAction(body) {
    if (body.cap_gb !== undefined) {
      const cap = Math.floor(Number(body.cap_gb));
      if (!(cap >= 1 && cap <= 100000)) throw new SfuError(400, "limite inválido");
      this.hub.meta("live_cap_gb", cap);
    }
    if (body.off !== undefined) this.hub.meta("live_off", body.off ? "1" : null);
    return { ok: true, live: this.adminState() };
  }
}
