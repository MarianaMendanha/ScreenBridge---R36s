// ScreenBridge friends hub: the rules, apart from Cloudflare (tested with Node's sqlite).
//
// Every console registers once and keeps a random token (only its SHA-256 is stored here).
// The hub knows nicknames, 6-letter friend codes, who is friends with whom, who is online,
// and hands out single-use sessions that two consoles then use to reach each other
// (WebRTC signalling or, when that fails, a small relay of button presses).
// It never sees a token in clear after registering, a ROM, or where a ROM is on the card.
import { Live, SfuError } from "./live.js";

export const ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"; // no I, O, 0, 1 (same as friends.py)
export const CODE_LEN = 6;
export const ONLINE_S = 150;          // a heartbeat every ~60 s keeps a console online
export const ACTIVE_S = 30 * 86400;    // the admin counts a console seen in the last 30 days
export const INVITE_S = 120;          // an invite to play waits this long for an answer
export const MATCH_S = 600;           // a quick-match code works this long, once
export const SESSION_S = 6 * 3600;    // a session (two consoles playing) lasts at most this
export const INVITE_MAX_S = 600;      // an invite from the lobby may wait up to 10 min
export const TG_LINK_S = 600;         // a Telegram link code works this long, once
export const LIMITS = {
  register_ip: [20, 3600],            // [tries, window in seconds]
  code_dev: [10, 600],                // friend or match codes typed by one console
  code_ip: [30, 600],
  invite_dev: [30, 600],
  watch_ip: [60, 600],                // spectators' pages opening the room's stream
};

const SCHEMA = `
CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, nick TEXT NOT NULL,
  code TEXT UNIQUE NOT NULL, created INTEGER NOT NULL, last_seen INTEGER NOT NULL, game TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS friendships (a TEXT NOT NULL, b TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY (a, b));
CREATE TABLE IF NOT EXISTS requests (from_id TEXT NOT NULL, to_id TEXT NOT NULL, created INTEGER NOT NULL,
  PRIMARY KEY (from_id, to_id));
CREATE TABLE IF NOT EXISTS invites (id TEXT PRIMARY KEY, from_id TEXT NOT NULL, to_id TEXT NOT NULL,
  game TEXT NOT NULL DEFAULT '', link INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, expires INTEGER NOT NULL,
  session TEXT NOT NULL DEFAULT '', answer TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS matches (code TEXT PRIMARY KEY, host TEXT NOT NULL, created INTEGER NOT NULL,
  expires INTEGER NOT NULL, session TEXT NOT NULL DEFAULT '', guest_nick TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, a TEXT NOT NULL, b TEXT NOT NULL, created INTEGER NOT NULL,
  expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS limits (key TEXT PRIMARY KEY, start INTEGER NOT NULL, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tg_chats (dev TEXT PRIMARY KEY, chat TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tg_links (code TEXT PRIMARY KEY, dev TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tg_answers (invite TEXT PRIMARY KEY, answer TEXT NOT NULL, t INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS old_codes (code TEXT PRIMARY KEY, dev TEXT NOT NULL, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS avatars (dev TEXT PRIMARY KEY, hash TEXT NOT NULL, data TEXT NOT NULL, t INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS vouches (guest TEXT NOT NULL, to_id TEXT NOT NULL, host TEXT NOT NULL, expires INTEGER NOT NULL,
  PRIMARY KEY (guest, to_id, host));
`;

function randomBytes(n) {
  const b = new Uint8Array(n);
  crypto.getRandomValues(b);
  return b;
}
const hex = (b) => [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
function b64url(b) {
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
export function newCode() {
  // rejection sampling: 256 is a multiple of 32, so a plain modulo is already even
  return [...randomBytes(CODE_LEN)].map((x) => ALPHABET[x % ALPHABET.length]).join("");
}
export async function sha256(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return hex(new Uint8Array(d));
}

/** The console's install secret (config/install_id, made once) -> its hash, or "" if malformed. */
async function installHash(v) {
  return typeof v === "string" && /^[A-Za-z0-9_-]{22,64}$/.test(v) ? sha256("install:" + v) : "";
}
export function cleanCode(v) {
  const s = String(v ?? "").trim().toUpperCase().replace(/[\s-]/g, "");
  return s.length === CODE_LEN && [...s].every((c) => ALPHABET.includes(c)) ? s : "";
}
export function cleanNick(v, fallback = "") {
  const s = String(v ?? "").replace(/[\u0000-\u001f\u007f<>]/g, "").trim().slice(0, 16);
  return s || fallback;
}
// what an invite may say about a game: never a path, never the ROM
export function cleanGame(g) {
  if (!g || typeof g !== "object") return null;
  const sha = String(g.sha256 ?? "").toLowerCase();
  // where the host's console answers on its own network (cable, Wi-Fi, Tailscale): the friend's
  // console tries them for netplay, with no Tailscale needed when both are on the same network
  const addrs = (Array.isArray(g.addrs) ? g.addrs : [])
    .map((a) => String(a ?? ""))
    .filter((a) => /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.test(a) && a.split(".").every((n) => Number(n) <= 255))
    .slice(0, 4);
  const out = {
    name: String(g.name ?? "").slice(0, 80),
    system: String(g.system ?? "").slice(0, 20),
    sha256: /^[0-9a-f]{64}$/.test(sha) ? sha : "",
  };
  if (addrs.length) out.addrs = addrs;
  return out;
}

export function presence(g) {
  if (!g || typeof g !== "object") return "";
  const name = String(g.name ?? "").replace(/[\u0000-\u001f\u007f<>]/g, "").trim().slice(0, 80);
  if (!name) return "";
  const players = Math.max(0, Math.min(8, Math.floor(Number(g.players) || 0)));
  return JSON.stringify({ name, system: String(g.system ?? "").replace(/[^a-z0-9_-]/gi, "").slice(0, 20), players });
}
function readPresence(v) {
  if (!v || v[0] !== "{") return "";
  try { return JSON.parse(v); } catch { return ""; }
}

class HttpError extends Error {
  constructor(status, error, extra = {}) {
    super(error);
    this.status = status;
    this.extra = extra;
  }
}

export class Hub {
  /** sql(query, ...params) -> array of row objects; now() -> seconds;
   *  tg: a Telegram client (src/telegram.js) or null when the bot is not set up */
  constructor(sql, now = () => Math.floor(Date.now() / 1000), tg = null, sfu = null) {
    this.sql = sql;
    this.now = now;
    this.tg = tg;
    for (const q of SCHEMA.split(";").map((x) => x.trim()).filter(Boolean)) this.sql(q);
    // added after the first release: a console the admin blocked
    if (!this.sql("PRAGMA table_info(devices)").some((c) => c.name === "blocked"))
      this.sql("ALTER TABLE devices ADD COLUMN blocked INTEGER NOT NULL DEFAULT 0");
    // 0.2.33: the console's install secret (hashed), so registering again keeps the same console
    if (!this.sql("PRAGMA table_info(devices)").some((c) => c.name === "install_hash"))
      this.sql("ALTER TABLE devices ADD COLUMN install_hash TEXT NOT NULL DEFAULT ''");
    // 0.2.34: the profile picture ("preset:<name>", "img:<sha1 16>" or "") and when it changed
    if (!this.sql("PRAGMA table_info(devices)").some((c) => c.name === "avatar")) {
      this.sql("ALTER TABLE devices ADD COLUMN avatar TEXT NOT NULL DEFAULT ''");
      this.sql("ALTER TABLE devices ADD COLUMN avatar_t INTEGER NOT NULL DEFAULT 0");
    }
    // 0.2.47: an invite the host sends for a guest of its lobby, to the guest's friend ("via")
    if (!this.sql("PRAGMA table_info(invites)").some((c) => c.name === "via"))
      this.sql("ALTER TABLE invites ADD COLUMN via TEXT NOT NULL DEFAULT ''");
    this.live = new Live(this, sfu);   // spectators through Cloudflare Realtime (src/live.js)
  }

  newWatch() {
    return b64url(randomBytes(18));
  }

  meta(key, value) {
    if (value === undefined) return (this.one("SELECT value FROM meta WHERE key = ?", key) || {}).value ?? null;
    if (value === null) this.sql("DELETE FROM meta WHERE key = ?", key);
    else this.sql("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", key, String(value));
    return value;
  }

  /** LIMITS, with what the admin changed (kept in meta, no redeploy) */
  limits() {
    let over = {};
    try { over = JSON.parse(this.meta("limits") || "{}"); } catch {}
    return { ...LIMITS, ...over };
  }

  one(q, ...p) {
    return this.sql(q, ...p)[0] ?? null;
  }

  // -- limits ----------------------------------------------------------------------------
  limit(name, who) {
    const [max, win] = this.limits()[name];
    const key = `${name}:${who}`;
    const now = this.now();
    const row = this.one("SELECT start, count FROM limits WHERE key = ?", key);
    if (!row || now - row.start >= win) {
      this.sql("INSERT OR REPLACE INTO limits (key, start, count) VALUES (?, ?, 1)", key, now);
      return;
    }
    if (row.count >= max) throw new HttpError(429, "muitas tentativas, espere um pouco", { wait: row.start + win - now });
    this.sql("UPDATE limits SET count = count + 1 WHERE key = ?", key);
  }

  // -- who is calling ------------------------------------------------------------------------
  async device(auth) {
    const m = /^Bearer\s+(\S{20,200})$/.exec(auth || "");
    if (!m) throw new HttpError(401, "sem token");
    const dev = this.one("SELECT * FROM devices WHERE token_hash = ?", await sha256(m[1]));
    if (!dev) throw new HttpError(401, "token desconhecido");
    if (dev.blocked) throw new HttpError(403, "console bloqueado");
    return dev;
  }

  touch(dev, game) {
    // game: what this console is playing, only when its owner turned "Mostrar o que estou
    // jogando" on: {name, system, players} (never a path, never the ROM's hash), or "".
    this.sql("UPDATE devices SET last_seen = ?, game = ? WHERE id = ?", this.now(),
      game === undefined ? dev.game : presence(game), dev.id);
  }

  codeFree(c) {
    return !this.one("SELECT 1 AS x FROM devices WHERE code = ?", c) && !this.one("SELECT 1 AS x FROM matches WHERE code = ?", c)
      && !this.one("SELECT 1 AS x FROM old_codes WHERE code = ?", c);
  }

  uniqueCode() {
    for (let i = 0; i < 20; i++) {
      const c = newCode();
      if (this.codeFree(c)) return c;
    }
    throw new HttpError(503, "tente de novo");
  }

  newSession(a, b) {
    const id = hex(randomBytes(16));
    const now = this.now();
    this.sql("INSERT INTO sessions (id, a, b, created, expires) VALUES (?, ?, ?, ?, ?)", id, a, b, now, now + SESSION_S);
    return id;
  }

  expire() {
    const now = this.now();
    this.sql("DELETE FROM invites WHERE expires < ?", now - 600);
    this.sql("DELETE FROM vouches WHERE expires < ?", now);
    this.sql("DELETE FROM matches WHERE expires < ?", now - 600);
    this.sql("DELETE FROM sessions WHERE expires < ?", now);
    this.sql("DELETE FROM limits WHERE start < ?", now - 86400);
    this.sql("DELETE FROM tg_links WHERE expires < ?", now);
    this.sql("DELETE FROM tg_answers WHERE t < ?", now - 86400);
  }

  // -- routes ----------------------------------------------------------------------------
  /** -> {status, body} */
  async handle(method, path, body, auth, ip) {
    try {
      body = body && typeof body === "object" ? body : {};
      if (method === "GET" && path === "/v1/health") return { status: 200, body: { ok: true, service: "screenbridge-friends" } };
      if (this.meta("paused") === "1") throw new HttpError(503, "servidor em pausa, tente mais tarde");
      if (method === "POST" && path === "/v1/register") return { status: 200, body: await this.register(body, ip) };
      // a spectator's page: no console token, the room's watch key
      if (method === "POST" && path === "/v1/live/watch") return { status: 200, body: await this.live.watch(body, ip) };
      if (method === "POST" && path === "/v1/live/watch/ready") return { status: 200, body: await this.live.watchReady(body) };
      const dev = await this.device(auth);
      const route = `${method} ${path}`;
      const fn = {
        "POST /v1/heartbeat": () => this.heartbeat(dev, body),
        "GET /v1/state": () => this.state(dev),
        "POST /v1/nick": () => this.setNick(dev, body),
        "POST /v1/code/new": () => this.regenerate(dev),
        "POST /v1/install": () => this.setInstall(dev, body),
        "POST /v1/friends/request": () => this.request(dev, body, ip),
        "POST /v1/friends/answer": () => this.answer(dev, body),
        "POST /v1/friends/remove": () => this.remove(dev, body),
        "POST /v1/invite": () => this.invite(dev, body),
        "POST /v1/link": () => this.link(dev, body),
        "POST /v1/invite/answer": () => this.answerInvite(dev, body),
        "POST /v1/invite/status": () => this.inviteStatus(dev, body),
        "POST /v1/invite/cancel": () => this.cancelInvite(dev, body),
        "POST /v1/invite/vouch": () => this.vouch(dev, body),
        "POST /v1/avatar": () => this.setAvatar(dev, body),
        "POST /v1/avatar/get": () => this.getAvatar(dev, body),
        "POST /v1/match/new": () => this.matchNew(dev),
        "POST /v1/match/status": () => this.matchStatus(dev, body),
        "POST /v1/match/join": () => this.matchJoin(dev, body, ip),
        "POST /v1/tg/link": () => this.tgLink(dev),
        "POST /v1/tg/off": () => this.tgOff(dev),
        "POST /v1/live/start": () => this.live.start(dev),
        "POST /v1/live/ready": () => this.live.ready(dev, body),
        "POST /v1/live/stop": () => this.live.stop(dev),
        "POST /v1/live/report": () => this.live.report(dev, body),
      }[route];
      if (!fn) throw new HttpError(404, "rota desconhecida");
      this.touch(dev);
      return { status: 200, body: await fn() };
    } catch (e) {
      if (e instanceof HttpError) return { status: e.status, body: { ok: false, error: e.message, ...e.extra } };
      if (e instanceof SfuError) return { status: e.status, body: { ok: false, error: e.message } };
      throw e;
    }
  }

  // -- admin (only through the admin Worker, behind Cloudflare Access; see admin/) ------------
  adminState() {
    const now = this.now();
    const n = (q, ...p) => (this.one(q, ...p) || {}).n || 0;
    const tg = new Set(this.sql("SELECT dev FROM tg_chats").map((r) => r.dev));
    const old = {};
    for (const o of this.sql("SELECT code, dev FROM old_codes ORDER BY until")) (old[o.dev] = old[o.dev] || []).push(o.code);
    const devices = this.sql(
      "SELECT id, nick, code, created, last_seen, blocked FROM devices ORDER BY last_seen DESC LIMIT 300")
      .map((d) => ({ ...d, blocked: !!d.blocked, online: now - d.last_seen <= ONLINE_S, telegram: tg.has(d.id),
        active: now - d.last_seen <= ACTIVE_S, old_codes: old[d.id] || [] }));
    return {
      ok: true, now, paused: this.meta("paused") === "1", limits: this.limits(), defaults: LIMITS,
      counts: {
        consoles: n("SELECT COUNT(*) AS n FROM devices WHERE last_seen >= ?", now - ACTIVE_S),
        all_consoles: n("SELECT COUNT(*) AS n FROM devices"),
        online: n("SELECT COUNT(*) AS n FROM devices WHERE last_seen >= ?", now - ONLINE_S),
        blocked: n("SELECT COUNT(*) AS n FROM devices WHERE blocked = 1"),
        friendships: n("SELECT COUNT(*) AS n FROM friendships") / 2,
        invites: n("SELECT COUNT(*) AS n FROM invites WHERE expires >= ?", now),
        sessions: n("SELECT COUNT(*) AS n FROM sessions WHERE expires >= ?", now),
        telegram: tg.size,
      },
      live: this.live.adminState(),
      devices,
    };
  }

  adminAction(body) {
    const op = String(body.op || "");
    if (op === "block" || op === "unblock") {
      const code = cleanCode(body.code);
      const d = code ? this.one("SELECT id FROM devices WHERE code = ?", code)
        : this.one("SELECT id FROM devices WHERE id = ?", String(body.id || ""));
      if (!d) throw new HttpError(404, "console não encontrado");
      this.sql("UPDATE devices SET blocked = ? WHERE id = ?", op === "block" ? 1 : 0, d.id);
      if (op === "block") {   // its open invites and sessions end now
        this.sql("DELETE FROM invites WHERE from_id = ? OR to_id = ?", d.id, d.id);
        this.sql("DELETE FROM sessions WHERE a = ? OR b = ?", d.id, d.id);
        this.sql("DELETE FROM matches WHERE host = ?", d.id);
      }
      return { ok: true, id: d.id, blocked: op === "block" };
    }
    if (op === "live") return this.live.adminAction(body);
    if (op === "merge") return this.merge(String(body.from || ""), String(body.into || ""));
    if (op === "pause") return { ok: true, paused: this.meta("paused", body.on ? "1" : null) !== null };
    if (op === "limits") {
      const out = {};
      for (const [k, v] of Object.entries(body.limits || {})) {
        if (!(k in LIMITS) || !Array.isArray(v)) continue;
        const max = Math.floor(Number(v[0])), win = Math.floor(Number(v[1]));
        if (max >= 1 && max <= 10000 && win >= 10 && win <= 86400) out[k] = [max, win];
      }
      this.meta("limits", Object.keys(out).length ? JSON.stringify(out) : null);
      return { ok: true, limits: this.limits() };
    }
    throw new HttpError(400, "operação desconhecida");
  }

  async adminHandle(method, path, body) {
    try {
      if (method === "GET" && path === "/admin/state") return { status: 200, body: this.adminState() };
      if (method === "POST" && path === "/admin/action") return { status: 200, body: this.adminAction(body || {}) };
      throw new HttpError(404, "rota desconhecida");
    } catch (e) {
      if (e instanceof HttpError || e instanceof SfuError) return { status: e.status, body: { ok: false, error: e.message } };
      throw e;
    }
  }

  async register(body, ip) {
    this.limit("register_ip", ip || "?");
    this.expire();
    const token = b64url(randomBytes(32));
    const now = this.now();
    const inst = await installHash(body.install);
    const same = inst && this.one("SELECT id, code, blocked FROM devices WHERE install_hash = ?", inst);
    if (same) {   // the same console registering again (its token file was lost): same id, code and friends
      if (same.blocked) throw new HttpError(403, "console bloqueado");
      this.sql("UPDATE devices SET token_hash = ?, last_seen = ? WHERE id = ?", await sha256(token), now, same.id);
      return { ok: true, id: same.id, token, code: same.code, again: true };
    }
    const id = hex(randomBytes(8));
    // 0.2.41: a console that already had its own code (friends through Tailscale) keeps it here
    // when no other console, quick match or old code has it; otherwise it gets a new one.
    const wanted = cleanCode(body.code);
    const code = wanted && this.codeFree(wanted) ? wanted : this.uniqueCode();
    this.sql("INSERT INTO devices (id, token_hash, nick, code, created, last_seen, install_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
      id, await sha256(token), cleanNick(body.nick, "Console"), code, now, now, inst);
    return { ok: true, id, token, code };
  }

  heartbeat(dev, body) {
    this.touch(dev, body.game);
    return { ok: true, ...this.state(dev) };
  }

  state(dev) {
    const now = this.now();
    const me = this.one("SELECT id, nick, code, avatar, avatar_t FROM devices WHERE id = ?", dev.id);
    const friends = this.sql(
      `SELECT d.id, d.nick, d.last_seen, d.game, d.avatar, f.created FROM friendships f JOIN devices d ON d.id = f.b
       WHERE f.a = ? ORDER BY d.nick COLLATE NOCASE`, dev.id)
      .map((r) => {
        const online = now - r.last_seen <= ONLINE_S;
        return { id: r.id, nick: r.nick, online, game: online ? readPresence(r.game) : "",
          avatar: r.avatar, seen: r.last_seen, since: r.created };
      });
    const incoming = this.sql(
      "SELECT d.id, d.nick, r.created FROM requests r JOIN devices d ON d.id = r.from_id WHERE r.to_id = ?", dev.id)
      .map((r) => ({ id: r.id, nick: r.nick, t: r.created }));
    const outgoing = this.sql(
      "SELECT d.id, d.nick FROM requests r JOIN devices d ON d.id = r.to_id WHERE r.from_id = ?", dev.id);
    const calls = this.sql(
      `SELECT i.id, i.from_id, d.nick, i.game, i.link, i.created, v.nick AS via FROM invites i
       JOIN devices d ON d.id = i.from_id LEFT JOIN devices v ON v.id = i.via AND i.via != ''
       WHERE i.to_id = ? AND i.answer = '' AND i.expires >= ?`, dev.id, now)
      .map((r) => ({ invite: r.id, from: r.from_id, nick: r.nick, link: !!r.link,
        game: r.game ? JSON.parse(r.game) : null, t: r.created, ...(r.via ? { via: r.via } : {}) }));
    const tg = !!this.one("SELECT 1 AS x FROM tg_chats WHERE dev = ?", dev.id);
    return { me, friends, incoming, outgoing, calls, tg, tg_bot: !!this.tg };
  }

  setNick(dev, body) {
    const nick = cleanNick(body.nick);
    if (!nick) throw new HttpError(400, "apelido vazio");
    this.sql("UPDATE devices SET nick = ? WHERE id = ?", nick, dev.id);
    return { ok: true, nick };
  }

  /** A console registered before 0.2.33 tells its install secret once. */
  async setInstall(dev, body) {
    const inst = await installHash(body.install);
    if (!inst) throw new HttpError(400, "segredo inválido");
    const other = this.one("SELECT id FROM devices WHERE install_hash = ? AND id != ?", inst, dev.id);
    if (!dev.install_hash && !other) this.sql("UPDATE devices SET install_hash = ? WHERE id = ?", inst, dev.id);
    return { ok: true };
  }

  regenerate(dev) {
    this.sql("INSERT OR REPLACE INTO old_codes (code, dev, until) VALUES (?, ?, ?)", dev.code, dev.id, this.now());
    const code = this.uniqueCode();
    this.sql("UPDATE devices SET code = ? WHERE id = ?", code, dev.id);
    return { ok: true, code };
  }

  isFriend(a, b) {
    return !!this.one("SELECT 1 AS x FROM friendships WHERE a = ? AND b = ?", a, b);
  }

  /** A console by its code, or by a code it had before (old_codes). */
  byCode(code) {
    return this.one("SELECT id, nick FROM devices WHERE code = ?", code)
      || this.one("SELECT d.id, d.nick FROM old_codes o JOIN devices d ON d.id = o.dev WHERE o.code = ?", code);
  }

  /** Two records of one console (it registered again): `from` goes into `into`, which keeps
   *  its code; friends, requests and Telegram move over, from's codes become old codes. */
  merge(fromId, intoId) {
    const a = this.one("SELECT * FROM devices WHERE id = ?", fromId), b = this.one("SELECT * FROM devices WHERE id = ?", intoId);
    if (!a || !b || a.id === b.id) throw new HttpError(404, "console não encontrado");
    const now = this.now();
    for (const f of this.sql("SELECT b AS o, created FROM friendships WHERE a = ?", a.id)) {
      if (f.o === b.id) continue;
      this.sql("INSERT OR IGNORE INTO friendships (a, b, created) VALUES (?, ?, ?)", b.id, f.o, f.created);
      this.sql("INSERT OR IGNORE INTO friendships (a, b, created) VALUES (?, ?, ?)", f.o, b.id, f.created);
    }
    for (const q of this.sql("SELECT from_id, to_id, created FROM requests WHERE from_id = ? OR to_id = ?", a.id, a.id)) {
      const from = q.from_id === a.id ? b.id : q.from_id, to = q.to_id === a.id ? b.id : q.to_id;
      if (from !== to && !this.isFriend(from, to))
        this.sql("INSERT OR IGNORE INTO requests (from_id, to_id, created) VALUES (?, ?, ?)", from, to, q.created);
    }
    if (!this.one("SELECT 1 AS x FROM tg_chats WHERE dev = ?", b.id))
      this.sql("UPDATE tg_chats SET dev = ? WHERE dev = ?", b.id, a.id);
    this.sql("UPDATE old_codes SET dev = ? WHERE dev = ?", b.id, a.id);
    this.sql("INSERT OR REPLACE INTO old_codes (code, dev, until) VALUES (?, ?, ?)", a.code, b.id, now);
    for (const q of ["DELETE FROM friendships WHERE a = ? OR b = ?", "DELETE FROM requests WHERE from_id = ? OR to_id = ?",
      "DELETE FROM invites WHERE from_id = ? OR to_id = ?", "DELETE FROM sessions WHERE a = ? OR b = ?"]) this.sql(q, a.id, a.id);
    this.sql("DELETE FROM matches WHERE host = ?", a.id);
    this.sql("DELETE FROM tg_chats WHERE dev = ?", a.id);
    // the profile picture: the newer of the two stays (a photo sent to the bot may be on `from`)
    if ((a.avatar_t || 0) > (b.avatar_t || 0)) {
      const pic = this.one("SELECT hash, data, t FROM avatars WHERE dev = ?", a.id);
      if (pic) this.sql("INSERT OR REPLACE INTO avatars (dev, hash, data, t) VALUES (?, ?, ?, ?)", b.id, pic.hash, pic.data, pic.t);
      if (pic || !String(a.avatar).startsWith("img:"))
        this.sql("UPDATE devices SET avatar = ?, avatar_t = ? WHERE id = ?", a.avatar, a.avatar_t, b.id);
    }
    this.sql("DELETE FROM avatars WHERE dev = ?", a.id);
    this.sql("DELETE FROM devices WHERE id = ?", a.id);
    if (!b.install_hash && a.install_hash) this.sql("UPDATE devices SET install_hash = ? WHERE id = ?", a.install_hash, b.id);
    if (a.created < b.created) this.sql("UPDATE devices SET created = ? WHERE id = ?", a.created, b.id);
    return { ok: true, id: b.id, code: b.code };
  }

  befriend(a, b) {
    const now = this.now();
    this.sql("INSERT OR IGNORE INTO friendships (a, b, created) VALUES (?, ?, ?)", a, b, now);
    this.sql("INSERT OR IGNORE INTO friendships (a, b, created) VALUES (?, ?, ?)", b, a, now);
    this.sql("DELETE FROM requests WHERE (from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)", a, b, b, a);
  }

  async request(dev, body, ip) {
    this.limit("code_dev", dev.id);
    this.limit("code_ip", ip || "?");
    const code = cleanCode(body.code);
    const other = code && this.byCode(code);
    if (!other) throw new HttpError(404, "nenhum console com esse código");
    if (other.id === dev.id) throw new HttpError(400, "esse é o seu próprio código");
    if (this.isFriend(dev.id, other.id)) return { ok: true, already: true, friend: other };
    if (this.one("SELECT 1 AS x FROM requests WHERE from_id = ? AND to_id = ?", other.id, dev.id)) {
      this.befriend(dev.id, other.id);   // both asked: friends at once
      await this.tgTell(other.id, `🤝 Você e ${dev.nick} agora são amigos no ScreenBridge.`);
      return { ok: true, friends: true, friend: other };
    }
    const asked = this.one("SELECT 1 AS x FROM requests WHERE from_id = ? AND to_id = ?", dev.id, other.id);
    this.sql("INSERT OR IGNORE INTO requests (from_id, to_id, created) VALUES (?, ?, ?)", dev.id, other.id, this.now());
    const told = asked ? false : await this.tgTell(other.id,   // once per request, not on every retry
      `👋 ${dev.nick} quer ser seu amigo no ScreenBridge.`,
      [[{ text: "Aceitar", data: `fr:y:${dev.id}` }, { text: "Recusar", data: `fr:n:${dev.id}` }]]);
    return { ok: true, pending: true, friend: { id: other.id, nick: other.nick }, telegram: told };
  }

  async answer(dev, body) {
    const from = String(body.id ?? "");
    if (!this.one("SELECT 1 AS x FROM requests WHERE from_id = ? AND to_id = ?", from, dev.id))
      throw new HttpError(404, "pedido não encontrado");
    if (body.accept) {
      this.befriend(dev.id, from);
      await this.tgTell(from, `🤝 ${dev.nick} aceitou o seu pedido de amizade no ScreenBridge.`);
    } else this.sql("DELETE FROM requests WHERE from_id = ? AND to_id = ?", from, dev.id);
    return { ok: true };
  }

  remove(dev, body) {
    const other = String(body.id ?? "");
    this.sql("DELETE FROM friendships WHERE (a = ? AND b = ?) OR (a = ? AND b = ?)", dev.id, other, other, dev.id);
    this.sql("DELETE FROM requests WHERE (from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)", dev.id, other, other, dev.id);
    return { ok: true };
  }

  /** A guest of my lobby (an open session between us) may bring its own friends into it. */
  inSession(a, b) {
    return !!this.one("SELECT 1 AS x FROM sessions WHERE ((a = ? AND b = ?) OR (a = ? AND b = ?)) AND expires >= ?",
      a, b, b, a, this.now());
  }

  /** A guest in a friend's lobby (also over the local link, no session here) asks its friend
   *  `to` to be invited by the lobby's owner `host`: valid 10 min, used by invite(via). */
  vouch(dev, body) {
    this.limit("invite_dev", dev.id);
    const to = String(body.to ?? ""), host = String(body.host ?? "");
    if (!to || to === host || !this.isFriend(dev.id, to) || !this.isFriend(dev.id, host))
      throw new HttpError(403, "só dá para chamar amigos");
    this.sql("INSERT OR REPLACE INTO vouches (guest, to_id, host, expires) VALUES (?, ?, ?, ?)",
      dev.id, to, host, this.now() + INVITE_MAX_S);
    return { ok: true };
  }

  vouched(guest, to, host) {
    return !!this.one("SELECT 1 AS x FROM vouches WHERE guest = ? AND to_id = ? AND host = ? AND expires >= ?",
      guest, to, host, this.now());
  }

  async invite(dev, body) {
    this.limit("invite_dev", dev.id);
    const to = String(body.to ?? "");
    let via = "";
    if (!this.isFriend(dev.id, to)) {
      // "Chamar mais gente" from a guest: the host invites the guest's friend in its name
      const v = String(body.via ?? "");
      if (!v || v === to || !this.isFriend(v, to) || !(this.vouched(v, to, dev.id) || this.inSession(dev.id, v)))
        throw new HttpError(403, "só dá para chamar amigos");
      via = v;
    }
    const game = cleanGame(body.game);
    const id = hex(randomBytes(12));
    const now = this.now();
    this.sql("DELETE FROM invites WHERE from_id = ? AND to_id = ? AND answer = ''", dev.id, to);
    const ttl = Math.max(INVITE_S, Math.min(INVITE_MAX_S, Number(body.ttl) || INVITE_S));
    this.sql("INSERT INTO invites (id, from_id, to_id, game, link, created, expires, via) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
      id, dev.id, to, game ? JSON.stringify(game) : "", body.link ? 1 : 0, now, now + ttl, via);
    const told = body.link ? false : await this.tgInvite(dev, to, id, game);
    return { ok: true, invite: id, expires: now + ttl, telegram: told };
  }

  /** A standing session between two friends for games that keep talking while they run (the
   *  3DS local wireless, Stardew): the same id for both, renewed each time either asks. */
  async link(dev, body) {
    this.limit("invite_dev", dev.id);
    const to = String(body.to ?? "");
    if (!to || to === dev.id || !this.isFriend(dev.id, to)) throw new HttpError(403, "só dá para ligar com amigos");
    const [a, b] = [dev.id, to].sort();
    const id = "link" + (await sha256(`link:${a}:${b}`)).slice(0, 28);
    const now = this.now();
    this.sql("INSERT OR REPLACE INTO sessions (id, a, b, created, expires) VALUES (?, ?, ?, ?, ?)", id, a, b, now, now + SESSION_S);
    return { ok: true, session: id, expires: now + SESSION_S };
  }

  answerInvite(dev, body) {
    const inv = this.one("SELECT * FROM invites WHERE id = ? AND to_id = ?", String(body.invite ?? ""), dev.id);
    if (!inv || inv.answer) throw new HttpError(404, "convite não encontrado ou já respondido");
    if (inv.expires < this.now()) throw new HttpError(410, "o convite expirou");
    if (!body.accept || inv.link) {   // a cable-link invite only compares ROMs: no session
      this.sql("UPDATE invites SET answer = ? WHERE id = ?", body.accept ? "seen" : "no", inv.id);
      return { ok: true };
    }
    const session = this.newSession(inv.from_id, dev.id);
    this.sql("UPDATE invites SET answer = 'yes', session = ? WHERE id = ?", session, inv.id);
    return { ok: true, session };
  }

  /** My profile picture: a ready-made one ("preset:<name>"), my own (png: base64 of a PNG or
   *  JPEG up to 96 KB, named by its sha1) or none. */
  async setAvatar(dev, body) {
    const ref = String(body.ref ?? "");
    const t = this.now();
    if (ref === "" || /^preset:[a-z]{2,16}$/.test(ref)) {
      this.sql("UPDATE devices SET avatar = ?, avatar_t = ? WHERE id = ?", ref, t, dev.id);
      return { ok: true, ref, t };
    }
    const m = /^img:([0-9a-f]{16})$/.exec(ref);
    if (!m) throw new HttpError(400, "foto inválida");
    const b64 = String(body.png ?? "");
    const have = this.one("SELECT hash FROM avatars WHERE dev = ?", dev.id);
    if (!b64 && have && have.hash === m[1]) {
      this.sql("UPDATE devices SET avatar = ?, avatar_t = ? WHERE id = ?", ref, t, dev.id);
      return { ok: true, ref, t };
    }
    return this.storeAvatar(dev.id, b64ToBytes(b64), m[1]);
  }

  /** Keeps a picture (bytes) for a console; `want` = the hash it must have, if given. */
  async storeAvatar(devId, bytes, want = "") {
    if (!bytes || !bytes.length || bytes.length > AVATAR_MAX || !isImage(bytes)) throw new HttpError(400, "foto inválida");
    const hash = (await sha1Hex(bytes)).slice(0, 16);
    if (want && hash !== want) throw new HttpError(400, "foto inválida");
    const t = this.now();
    this.sql("INSERT OR REPLACE INTO avatars (dev, hash, data, t) VALUES (?, ?, ?, ?)", devId, hash, bytesToB64(bytes), t);
    this.sql("UPDATE devices SET avatar = ?, avatar_t = ? WHERE id = ?", "img:" + hash, t, devId);
    return { ok: true, ref: "img:" + hash, t };
  }

  /** A friend's own picture (or mine), by its hash. */
  getAvatar(dev, body) {
    const id = String(body.id ?? "");
    if (id !== dev.id && !this.isFriend(dev.id, id)) throw new HttpError(403, "não é seu amigo");
    const row = this.one("SELECT hash, data FROM avatars WHERE dev = ?", id);
    if (!row || (body.h && row.hash !== String(body.h))) throw new HttpError(404, "sem foto");
    return { ok: true, h: row.hash, png: row.data };
  }

  /** The host gave up (closed the lobby): the invitation leaves the friend's list at once. */
  cancelInvite(dev, body) {
    this.sql("UPDATE invites SET answer = 'cancel' WHERE id = ? AND from_id = ? AND answer = ''",
      String(body.invite ?? ""), dev.id);
    return { ok: true };
  }

  inviteStatus(dev, body) {
    const inv = this.one("SELECT answer, session, expires FROM invites WHERE id = ? AND from_id = ?", String(body.invite ?? ""), dev.id);
    if (!inv) throw new HttpError(404, "convite não encontrado");
    const answer = inv.answer || (inv.expires < this.now() ? "expired" : "");
    const tg = this.one("SELECT answer FROM tg_answers WHERE invite = ?", String(body.invite ?? ""));
    return { ok: true, answer, session: answer === "yes" ? inv.session : "", telegram: tg ? tg.answer : "" };
  }

  matchNew(dev) {
    this.sql("DELETE FROM matches WHERE host = ? AND session = ''", dev.id);  // one open code at a time
    const code = this.uniqueCode();
    const now = this.now();
    this.sql("INSERT INTO matches (code, host, created, expires) VALUES (?, ?, ?, ?)", code, dev.id, now, now + MATCH_S);
    return { ok: true, code, expires: now + MATCH_S };
  }

  matchStatus(dev, body) {
    const m = this.one("SELECT * FROM matches WHERE code = ? AND host = ?", cleanCode(body.code), dev.id);
    if (!m) throw new HttpError(404, "código não encontrado");
    if (m.session) return { ok: true, joined: true, session: m.session, nick: m.guest_nick };
    return { ok: true, joined: false, expired: m.expires < this.now() };
  }

  matchJoin(dev, body, ip) {
    this.limit("code_dev", dev.id);
    this.limit("code_ip", ip || "?");
    const m = this.one("SELECT * FROM matches WHERE code = ?", cleanCode(body.code));
    if (!m || m.session || m.expires < this.now()) throw new HttpError(404, "código inválido, já usado ou vencido");
    if (m.host === dev.id) throw new HttpError(400, "esse código é seu");
    const session = this.newSession(m.host, dev.id);
    this.sql("UPDATE matches SET session = ?, guest_nick = ? WHERE code = ?", session, dev.nick, m.code);
    const host = this.one("SELECT nick FROM devices WHERE id = ?", m.host);
    return { ok: true, session, nick: host ? host.nick : "Console" };
  }

  // -- Telegram: invitations reach a friend's own Telegram (src/telegram.js) ------------------
  async tgLink(dev) {
    if (!this.tg) throw new HttpError(503, "o bot do Telegram não está configurado neste servidor");
    const code = b64url(randomBytes(12));
    this.sql("DELETE FROM tg_links WHERE dev = ?", dev.id);
    this.sql("INSERT INTO tg_links (code, dev, expires) VALUES (?, ?, ?)", code, dev.id, this.now() + TG_LINK_S);
    return { ok: true, url: await this.tg.linkUrl(code), expires: this.now() + TG_LINK_S };
  }

  tgOff(dev) {
    this.sql("DELETE FROM tg_chats WHERE dev = ?", dev.id);
    return { ok: true };
  }

  /** A message to a console's linked Telegram, if it has one. Never fails the caller. */
  async tgTell(to, text, buttons) {
    const row = this.tg && this.tg.invites && this.one("SELECT chat FROM tg_chats WHERE dev = ?", to);
    if (!row) return false;
    try {
      await this.tg.send(row.chat, text, buttons);
      return true;
    } catch {
      return false;
    }
  }

  async tgInvite(dev, to, id, game) {
    const row = this.tg && this.tg.invites && this.one("SELECT chat FROM tg_chats WHERE dev = ?", to);
    if (!row) return false;
    const what = game && game.name ? `${game.name}` : "um jogo";
    try {
      await this.tg.send(row.chat, `🎮 ${dev.nick} quer jogar ${what} com você no ScreenBridge.`,
        [[{ text: "Aceitar", data: `inv:y:${id}` }, { text: "Agora não", data: `inv:n:${id}` }]]);
      return true;
    } catch {
      return false;
    }
  }

  /** One update from Telegram's webhook. Plain text only, never a token or a code in a reply. */
  async telegram(update) {
    if (!this.tg) return { ok: false };
    this.expire();
    const msg = update && update.message;
    if (msg && msg.chat && Array.isArray(msg.photo) && msg.photo.length) {
      // a photo sent to the bot: it becomes the profile picture of the linked console
      const chat = String(msg.chat.id);
      const me = this.one("SELECT d.id FROM tg_chats c JOIN devices d ON d.id = c.dev WHERE c.chat = ?", chat);
      if (!me) {
        await this.tg.send(chat, "Para usar esta foto no ScreenBridge, primeiro ligue os avisos: no console, Amigos › Você › Avisos no Telegram.");
        return { ok: true };
      }
      // the smallest size that is still sharp on the console (they come smallest first)
      const sizes = [...msg.photo].sort((a, b) => (a.width || 0) - (b.width || 0));
      const pick = sizes.find((p) => (p.width || 0) >= 160 && (p.file_size || 0) <= AVATAR_MAX) || sizes[0];
      try {
        const bytes = await this.tg.download(pick.file_id, AVATAR_MAX);
        await this.storeAvatar(me.id, bytes);
        await this.tg.send(chat, "Pronto, esta é a sua foto no ScreenBridge agora. Seus amigos já veem na lista de amigos.");
      } catch {
        await this.tg.send(chat, "Não consegui usar essa foto. Tente outra, menor.");
      }
      return { ok: true };
    }
    if (msg && msg.chat && typeof msg.text === "string") {
      const chat = String(msg.chat.id);
      const [cmd, arg] = msg.text.trim().split(/\s+/, 2);
      if (cmd === "/parar" || cmd === "/stop") {
        this.sql("DELETE FROM tg_chats WHERE chat = ?", chat);
        await this.tg.send(chat, "Pronto, não vou mais mandar avisos. Para ativar de novo, use o link do seu console.");
        return { ok: true };
      }
      if (cmd === "/ajuda" || cmd === "/help") {
        await this.tg.send(chat,
          "Eu ligo o seu Telegram ao seu console com ScreenBridge, para avisar quando um amigo chamar você para jogar " +
          "ou quando alguém pedir para ser seu amigo. Mande uma foto aqui para ela virar a sua foto de perfil. " +
          "Para ligar: no console, Amigos › Você › Avisos no Telegram, e abra o link que aparece lá. Para desligar: /parar.");
        return { ok: true };
      }
      if (cmd === "/start" && arg) {
        const link = this.one("SELECT * FROM tg_links WHERE code = ? AND expires >= ?", arg, this.now());
        const d = link && this.one("SELECT nick FROM devices WHERE id = ?", link.dev);
        if (!d) {
          await this.tg.send(chat, "Esse link venceu (vale 10 minutos). Gere outro no console: Amigos › Você › Avisos no Telegram.");
          return { ok: true };
        }
        await this.tg.send(chat,
          `Ativar avisos de convite para o console "${d.nick}"?\n\n` +
          "Você vai receber aqui uma mensagem quando um amigo do ScreenBridge chamar você para jogar " +
          "ou quando alguém pedir para ser seu amigo, com botões para responder. O ScreenBridge guarda só o número deste chat, ligado ao seu console, " +
          "e mais nada do seu Telegram. Para parar, mande /parar.",
          [[{ text: "Ativar avisos", data: `link:${arg}` }, { text: "Agora não", data: "link:no" }]]);
        return { ok: true };
      }
      await this.tg.send(chat,
        "Eu aviso quando um amigo do ScreenBridge chama você para jogar no R36S. " +
        "Para ativar, abra no seu console Amigos › Você › Avisos no Telegram e use o link que aparece lá.");
      return { ok: true };
    }
    const cb = update && update.callback_query;
    if (!cb || !cb.message || !cb.message.chat) return { ok: true };
    const chat = String(cb.message.chat.id);
    const data = String(cb.data || "");
    await this.tg.dropButtons(chat, cb.message.message_id);
    if (data === "link:no") {
      await this.tg.answerButton(cb.id, "Tudo bem");
      return { ok: true };
    }
    if (data.startsWith("link:")) {
      const link = this.one("SELECT * FROM tg_links WHERE code = ? AND expires >= ?", data.slice(5), this.now());
      if (!link) {
        await this.tg.answerButton(cb.id, "Esse link venceu");
        return { ok: true };
      }
      this.sql("DELETE FROM tg_links WHERE code = ?", link.code);
      this.sql("INSERT OR REPLACE INTO tg_chats (dev, chat, created) VALUES (?, ?, ?)", link.dev, chat, this.now());
      await this.tg.answerButton(cb.id, "Avisos ativados");
      await this.tg.send(chat, "Pronto! Quando um amigo chamar você para jogar, ou alguém pedir para ser seu amigo, eu aviso aqui.\n\n" +
        "📷 Quer uma foto de perfil? Mande uma foto aqui nesta conversa e ela vira a sua foto no ScreenBridge: " +
        "seus amigos veem na lista de amigos do console.");
      return { ok: true };
    }
    const fr = /^fr:([yn]):([0-9a-f]{8,64})$/.exec(data);
    if (fr) {   // a friend request, answered from Telegram: same as answering on the console
      const me = this.one("SELECT d.id, d.nick FROM tg_chats c JOIN devices d ON d.id = c.dev WHERE c.chat = ?", chat);
      const from = me && this.one(
        "SELECT d.nick FROM requests r JOIN devices d ON d.id = r.from_id WHERE r.from_id = ? AND r.to_id = ?", fr[2], me.id);
      if (!from) {
        await this.tg.answerButton(cb.id, this.isFriend(me ? me.id : "", fr[2]) ? "Vocês já são amigos" : "Esse pedido já acabou");
        return { ok: true };
      }
      const yes = fr[1] === "y";
      await this.answer(me, { id: fr[2], accept: yes });
      await this.tg.answerButton(cb.id, yes ? "Amigo adicionado" : "Tudo bem");
      await this.tg.send(chat, yes
        ? `Pronto, você e ${from.nick} agora são amigos. Já aparece na aba Amigos do seu console.`
        : `Tudo bem, recusei o pedido de ${from.nick}.`);
      return { ok: true };
    }
    const m = /^inv:([yn]):([0-9a-f]{24})$/.exec(data);
    if (!m) return { ok: true };
    const inv = this.one(
      `SELECT i.*, d.nick AS host FROM invites i JOIN devices d ON d.id = i.from_id
       JOIN tg_chats c ON c.dev = i.to_id WHERE i.id = ? AND c.chat = ?`, m[2], chat);
    if (!inv || inv.answer || inv.expires < this.now()) {
      await this.tg.answerButton(cb.id, "Esse convite já acabou");
      return { ok: true };
    }
    const yes = m[1] === "y";
    this.sql("INSERT OR REPLACE INTO tg_answers (invite, answer, t) VALUES (?, ?, ?)", inv.id, yes ? "yes" : "no", this.now());
    if (!yes) this.sql("UPDATE invites SET answer = 'no' WHERE id = ?", inv.id);
    await this.tg.answerButton(cb.id, yes ? "Avisei" : "Tudo bem");
    await this.tg.send(chat, yes
      ? `Avisei ${inv.host} que você vai. Abra o ScreenBridge no seu console: o convite está lá, e ao aceitar você cai direto no lobby.`
      : `Avisei ${inv.host} que agora não dá.`);
    return { ok: true };
  }

  // -- sessions (the WebSocket part lives in worker.js) ---------------------------------------
  /** Who may open the session's socket: one of its two consoles, before it ends. */
  async sessionFor(auth, sessionId) {
    const dev = await this.device(auth);
    const s = this.one("SELECT * FROM sessions WHERE id = ?", String(sessionId ?? ""));
    if (!s || s.expires < this.now() || (s.a !== dev.id && s.b !== dev.id)) throw new HttpError(403, "sessão inválida");
    return { dev: dev.id, nick: dev.nick, session: s.id, role: s.a === dev.id ? "host" : "guest" };
  }
}

export { HttpError };

const AVATAR_MAX = 96 * 1024;

function isImage(b) {
  const png = b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47;
  const jpg = b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff;
  return png || jpg;
}

async function sha1Hex(bytes) {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-1", bytes));
  return [...d].map((x) => x.toString(16).padStart(2, "0")).join("");
}

export function b64ToBytes(s) {
  try {
    const bin = atob(String(s));
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  } catch {
    return null;
  }
}

export function bytesToB64(b) {
  let s = "";
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000));
  return btoa(s);
}

/** One relayed message: small JSON only (signalling or buttons), at most `perSec` a second. */
export function relayAllowed(att, size, now, perSec = 120, maxBytes = 4096) {
  if (size > maxBytes) return false;
  if (now - (att.w || 0) >= 1000) {
    att.w = now;
    att.n = 0;
  }
  att.n = (att.n || 0) + 1;
  return att.n <= perSec;
}
