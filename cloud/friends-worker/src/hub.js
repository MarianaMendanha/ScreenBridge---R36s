// ScreenBridge friends hub: the rules, apart from Cloudflare (tested with Node's sqlite).
//
// Every console registers once and keeps a random token (only its SHA-256 is stored here).
// The hub knows nicknames, 6-letter friend codes, who is friends with whom, who is online,
// and hands out single-use sessions that two consoles then use to reach each other
// (WebRTC signalling or, when that fails, a small relay of button presses).
// It never sees a token in clear after registering, a ROM, or where a ROM is on the card.

export const ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"; // no I, O, 0, 1 (same as friends.py)
export const CODE_LEN = 6;
export const ONLINE_S = 150;          // a heartbeat every ~60 s keeps a console online
export const INVITE_S = 120;          // an invite to play waits this long for an answer
export const MATCH_S = 600;           // a quick-match code works this long, once
export const SESSION_S = 6 * 3600;    // a session (two consoles playing) lasts at most this
export const LIMITS = {
  register_ip: [20, 3600],            // [tries, window in seconds]
  code_dev: [10, 600],                // friend or match codes typed by one console
  code_ip: [30, 600],
  invite_dev: [30, 600],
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
  return {
    name: String(g.name ?? "").slice(0, 80),
    system: String(g.system ?? "").slice(0, 20),
    sha256: /^[0-9a-f]{64}$/.test(sha) ? sha : "",
  };
}

class HttpError extends Error {
  constructor(status, error, extra = {}) {
    super(error);
    this.status = status;
    this.extra = extra;
  }
}

export class Hub {
  /** sql(query, ...params) -> array of row objects; now() -> seconds */
  constructor(sql, now = () => Math.floor(Date.now() / 1000)) {
    this.sql = sql;
    this.now = now;
    for (const q of SCHEMA.split(";").map((x) => x.trim()).filter(Boolean)) this.sql(q);
  }

  one(q, ...p) {
    return this.sql(q, ...p)[0] ?? null;
  }

  // -- limits ----------------------------------------------------------------------------
  limit(name, who) {
    const [max, win] = LIMITS[name];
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
    return dev;
  }

  touch(dev, game) {
    this.sql("UPDATE devices SET last_seen = ?, game = ? WHERE id = ?", this.now(),
      game === undefined ? dev.game : String(game ?? "").slice(0, 80), dev.id);
  }

  uniqueCode() {
    for (let i = 0; i < 20; i++) {
      const c = newCode();
      if (!this.one("SELECT 1 AS x FROM devices WHERE code = ?", c) && !this.one("SELECT 1 AS x FROM matches WHERE code = ?", c)) return c;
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
    this.sql("DELETE FROM matches WHERE expires < ?", now - 600);
    this.sql("DELETE FROM sessions WHERE expires < ?", now);
    this.sql("DELETE FROM limits WHERE start < ?", now - 86400);
  }

  // -- routes ----------------------------------------------------------------------------
  /** -> {status, body} */
  async handle(method, path, body, auth, ip) {
    try {
      body = body && typeof body === "object" ? body : {};
      if (method === "GET" && path === "/v1/health") return { status: 200, body: { ok: true, service: "screenbridge-friends" } };
      if (method === "POST" && path === "/v1/register") return { status: 200, body: await this.register(body, ip) };
      const dev = await this.device(auth);
      const route = `${method} ${path}`;
      const fn = {
        "POST /v1/heartbeat": () => this.heartbeat(dev, body),
        "GET /v1/state": () => this.state(dev),
        "POST /v1/nick": () => this.setNick(dev, body),
        "POST /v1/code/new": () => this.regenerate(dev),
        "POST /v1/friends/request": () => this.request(dev, body, ip),
        "POST /v1/friends/answer": () => this.answer(dev, body),
        "POST /v1/friends/remove": () => this.remove(dev, body),
        "POST /v1/invite": () => this.invite(dev, body),
        "POST /v1/invite/answer": () => this.answerInvite(dev, body),
        "POST /v1/invite/status": () => this.inviteStatus(dev, body),
        "POST /v1/match/new": () => this.matchNew(dev),
        "POST /v1/match/status": () => this.matchStatus(dev, body),
        "POST /v1/match/join": () => this.matchJoin(dev, body, ip),
      }[route];
      if (!fn) throw new HttpError(404, "rota desconhecida");
      this.touch(dev);
      return { status: 200, body: await fn() };
    } catch (e) {
      if (e instanceof HttpError) return { status: e.status, body: { ok: false, error: e.message, ...e.extra } };
      throw e;
    }
  }

  async register(body, ip) {
    this.limit("register_ip", ip || "?");
    this.expire();
    const id = hex(randomBytes(8));
    const token = b64url(randomBytes(32));
    const code = this.uniqueCode();
    const now = this.now();
    this.sql("INSERT INTO devices (id, token_hash, nick, code, created, last_seen) VALUES (?, ?, ?, ?, ?, ?)",
      id, await sha256(token), cleanNick(body.nick, "Console"), code, now, now);
    return { ok: true, id, token, code };
  }

  heartbeat(dev, body) {
    this.touch(dev, body.game);
    return { ok: true, ...this.state(dev) };
  }

  state(dev) {
    const now = this.now();
    const me = this.one("SELECT id, nick, code FROM devices WHERE id = ?", dev.id);
    const friends = this.sql(
      `SELECT d.id, d.nick, d.last_seen, d.game FROM friendships f JOIN devices d ON d.id = f.b WHERE f.a = ?
       ORDER BY d.nick COLLATE NOCASE`, dev.id)
      .map((r) => ({ id: r.id, nick: r.nick, online: now - r.last_seen <= ONLINE_S, game: r.game || "" }));
    const incoming = this.sql(
      "SELECT d.id, d.nick, r.created FROM requests r JOIN devices d ON d.id = r.from_id WHERE r.to_id = ?", dev.id)
      .map((r) => ({ id: r.id, nick: r.nick, t: r.created }));
    const outgoing = this.sql(
      "SELECT d.id, d.nick FROM requests r JOIN devices d ON d.id = r.to_id WHERE r.from_id = ?", dev.id);
    const calls = this.sql(
      `SELECT i.id, i.from_id, d.nick, i.game, i.link, i.created FROM invites i JOIN devices d ON d.id = i.from_id
       WHERE i.to_id = ? AND i.answer = '' AND i.expires >= ?`, dev.id, now)
      .map((r) => ({ invite: r.id, from: r.from_id, nick: r.nick, link: !!r.link,
        game: r.game ? JSON.parse(r.game) : null, t: r.created }));
    return { me, friends, incoming, outgoing, calls };
  }

  setNick(dev, body) {
    const nick = cleanNick(body.nick);
    if (!nick) throw new HttpError(400, "apelido vazio");
    this.sql("UPDATE devices SET nick = ? WHERE id = ?", nick, dev.id);
    return { ok: true, nick };
  }

  regenerate(dev) {
    const code = this.uniqueCode();
    this.sql("UPDATE devices SET code = ? WHERE id = ?", code, dev.id);
    return { ok: true, code };
  }

  isFriend(a, b) {
    return !!this.one("SELECT 1 AS x FROM friendships WHERE a = ? AND b = ?", a, b);
  }

  befriend(a, b) {
    const now = this.now();
    this.sql("INSERT OR IGNORE INTO friendships (a, b, created) VALUES (?, ?, ?)", a, b, now);
    this.sql("INSERT OR IGNORE INTO friendships (a, b, created) VALUES (?, ?, ?)", b, a, now);
    this.sql("DELETE FROM requests WHERE (from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)", a, b, b, a);
  }

  request(dev, body, ip) {
    this.limit("code_dev", dev.id);
    this.limit("code_ip", ip || "?");
    const code = cleanCode(body.code);
    const other = code && this.one("SELECT id, nick FROM devices WHERE code = ?", code);
    if (!other) throw new HttpError(404, "nenhum console com esse código");
    if (other.id === dev.id) throw new HttpError(400, "esse é o seu próprio código");
    if (this.isFriend(dev.id, other.id)) return { ok: true, already: true, friend: other };
    if (this.one("SELECT 1 AS x FROM requests WHERE from_id = ? AND to_id = ?", other.id, dev.id)) {
      this.befriend(dev.id, other.id);   // both asked: friends at once
      return { ok: true, friends: true, friend: other };
    }
    this.sql("INSERT OR IGNORE INTO requests (from_id, to_id, created) VALUES (?, ?, ?)", dev.id, other.id, this.now());
    return { ok: true, pending: true, friend: { id: other.id, nick: other.nick } };
  }

  answer(dev, body) {
    const from = String(body.id ?? "");
    if (!this.one("SELECT 1 AS x FROM requests WHERE from_id = ? AND to_id = ?", from, dev.id))
      throw new HttpError(404, "pedido não encontrado");
    if (body.accept) this.befriend(dev.id, from);
    else this.sql("DELETE FROM requests WHERE from_id = ? AND to_id = ?", from, dev.id);
    return { ok: true };
  }

  remove(dev, body) {
    const other = String(body.id ?? "");
    this.sql("DELETE FROM friendships WHERE (a = ? AND b = ?) OR (a = ? AND b = ?)", dev.id, other, other, dev.id);
    this.sql("DELETE FROM requests WHERE (from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)", dev.id, other, other, dev.id);
    return { ok: true };
  }

  invite(dev, body) {
    this.limit("invite_dev", dev.id);
    const to = String(body.to ?? "");
    if (!this.isFriend(dev.id, to)) throw new HttpError(403, "só dá para chamar amigos");
    const game = cleanGame(body.game);
    const id = hex(randomBytes(12));
    const now = this.now();
    this.sql("DELETE FROM invites WHERE from_id = ? AND to_id = ? AND answer = ''", dev.id, to);
    this.sql("INSERT INTO invites (id, from_id, to_id, game, link, created, expires) VALUES (?, ?, ?, ?, ?, ?, ?)",
      id, dev.id, to, game ? JSON.stringify(game) : "", body.link ? 1 : 0, now, now + INVITE_S);
    return { ok: true, invite: id, expires: now + INVITE_S };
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

  inviteStatus(dev, body) {
    const inv = this.one("SELECT answer, session, expires FROM invites WHERE id = ? AND from_id = ?", String(body.invite ?? ""), dev.id);
    if (!inv) throw new HttpError(404, "convite não encontrado");
    const answer = inv.answer || (inv.expires < this.now() ? "expired" : "");
    return { ok: true, answer, session: answer === "yes" ? inv.session : "" };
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
