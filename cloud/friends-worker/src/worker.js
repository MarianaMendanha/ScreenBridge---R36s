// Cloudflare Worker + one Durable Object (SQLite storage, free plan) for ScreenBridge friends.
// All requests go to a single hub object: the data is tiny and this keeps it in one place.
import { DurableObject } from "cloudflare:workers";
import { Hub, relayAllowed } from "./hub.js";
import { Telegram, hookSecret, botStatus } from "./telegram.js";
import { Sfu } from "./live.js";

// spectators' pages (served by each console, any origin) call only these two routes
const OPEN_ROUTES = ["/v1/live/watch", "/v1/live/watch/ready"];
const CORS = { "access-control-allow-origin": "*", "access-control-allow-methods": "POST, OPTIONS",
  "access-control-allow-headers": "content-type", "access-control-max-age": "86400" };

const TG_SETUP_VERSION = "5";  // bump to send the bot's commands and texts again

const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/tg/hook") {
      // only Telegram knows the secret header (set by setWebhook, derived from the token)
      if (!env.TELEGRAM_BOT_TOKEN || request.method !== "POST" ||
          request.headers.get("x-telegram-bot-api-secret-token") !== await hookSecret(env.TELEGRAM_BOT_TOKEN))
        return new Response("no", { status: 403 });
    } else if (url.pathname === "/tg/status") {
      // public facts about the bot (name, webhook, commands): never the token
      if (!env.TELEGRAM_BOT_TOKEN) return Response.json({ configured: false });
      try {
        return Response.json({ configured: true, ...(await botStatus(new Telegram(env.TELEGRAM_BOT_TOKEN))) });
      } catch (e) {
        return Response.json({ configured: true, error: e.message.replace(env.TELEGRAM_BOT_TOKEN, "…") }, { status: 502 });
      }
    } else if (!url.pathname.startsWith("/v1/")) return new Response("ScreenBridge friends\n", { status: 404 });
    const open = OPEN_ROUTES.includes(url.pathname);
    if (open && request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    const stub = env.HUB.get(env.HUB.idFromName("hub"));
    const r = await stub.fetch(request);
    if (!open) return r;
    const h = new Headers(r.headers);
    for (const [k, v] of Object.entries(CORS)) h.set(k, v);
    return new Response(r.body, { status: r.status, headers: h });
  },
};

export class FriendsHub extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    const sql = (q, ...p) => [...ctx.storage.sql.exec(q, ...p)];
    this.token = env.TELEGRAM_BOT_TOKEN || "";
    const sfu = env.REALTIME_APP_ID && env.REALTIME_APP_TOKEN ? new Sfu(env.REALTIME_APP_ID, env.REALTIME_APP_TOKEN) : null;
    this.hub = new Hub(sql, undefined, this.token ? new Telegram(this.token, undefined, env.TG_INVITES === "1") : null, sfu);
    this.tgChecked = false;
  }

  /** The bot's webhook, commands and texts, once per token and address (kept in the meta table). */
  async tgSetup(origin) {
    if (!this.token || this.tgChecked) return;
    this.tgChecked = true;
    const want = (await hookSecret(this.token + "|" + origin)) + ":" + TG_SETUP_VERSION;
    const row = this.hub.one("SELECT value FROM meta WHERE key = 'tg_setup'");
    try {
      if (row && row.value === want) {
        // set up before; still check the webhook: if anything cleared it, the bot stops answering
        const hook = await this.hub.tg.api("getWebhookInfo");
        if (hook.url === origin + "/tg/hook") return;
        console.log("telegram webhook was " + (hook.url ? "elsewhere" : "off") + ": setting it again");
      }
      await this.hub.tg.setup(origin + "/tg/hook", await hookSecret(this.token));
      this.hub.sql("INSERT OR REPLACE INTO meta (key, value) VALUES ('tg_setup', ?)", want);
    } catch (e) {
      this.tgChecked = false;  // try again on a later request
      console.log("telegram setup failed: " + e.message);
    }
  }

  async fetch(request) {
    const url = new URL(request.url);
    const ip = request.headers.get("cf-connecting-ip") || "";
    const auth = request.headers.get("authorization") || "";
    // the admin Worker reaches this object as https://hub/admin/...: not the bot's address
    if (this.token && !this.tgChecked && !url.pathname.startsWith("/admin/")) this.ctx.waitUntil(this.tgSetup(url.origin));
    if (url.pathname === "/tg/hook") {
      let update = {};
      try { update = await request.json(); } catch {}
      try { await this.hub.telegram(update); } catch (e) { console.log("telegram update: " + e.message); }
      return new Response("ok");
    }
    if (url.pathname === "/v1/ws") return this.openSocket(request, url, auth);
    if (url.pathname.startsWith("/admin/")) {
      // reached only from the admin Worker's binding: this Worker's own fetch() above never
      // forwards /admin (it sends only /v1/ and /tg/hook here)
      let body = {};
      if (request.method === "POST") { try { body = await request.json(); } catch {} }
      const r = await this.hub.adminHandle(request.method, url.pathname, body);
      return new Response(JSON.stringify(r.body), { status: r.status, headers: JSON_HEADERS });
    }
    let body = {};
    if (request.method === "POST") {
      const text = await request.text();
      const cap = url.pathname === "/v1/avatar" ? 140000 : url.pathname.startsWith("/v1/live/") ? 24576 : 8192;
      if (text.length > cap) return new Response(JSON.stringify({ ok: false, error: "grande demais" }), { status: 413, headers: JSON_HEADERS });
      try { body = text ? JSON.parse(text) : {}; } catch { body = {}; }
    }
    const r = await this.hub.handle(request.method, url.pathname, body, auth, ip);
    return new Response(JSON.stringify(r.body), { status: r.status, headers: JSON_HEADERS });
  }

  // -- a session's socket: both consoles of a session meet here (WebSocket Hibernation) -----
  async openSocket(request, url, auth) {
    if (request.headers.get("upgrade") !== "websocket") return new Response("websocket", { status: 426 });
    let who;
    try {
      who = await this.hub.sessionFor(auth, url.searchParams.get("session"));
    } catch (e) {
      return new Response(JSON.stringify({ ok: false, error: e.message }), { status: e.status || 403, headers: JSON_HEADERS });
    }
    const tag = "s:" + who.session;
    for (const old of this.ctx.getWebSockets("d:" + who.dev + ":" + who.session)) old.close(4000, "aberta de novo");
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    this.ctx.acceptWebSocket(server, [tag, "d:" + who.dev + ":" + who.session]);
    server.serializeAttachment({ ...who, n: 0, w: 0 });
    for (const other of this.ctx.getWebSockets(tag)) {
      if (other !== server) {
        try { other.send(JSON.stringify({ t: "peer", here: true, nick: who.nick, role: who.role })); } catch {}
        const o = other.deserializeAttachment() || {};
        server.send(JSON.stringify({ t: "peer", here: true, nick: o.nick, role: o.role }));
      }
    }
    return new Response(null, { status: 101, webSocket: client });
  }

  async webSocketMessage(ws, message) {
    const att = ws.deserializeAttachment() || {};
    const size = typeof message === "string" ? message.length : message.byteLength;
    const ok = relayAllowed(att, size, Date.now());
    ws.serializeAttachment(att);
    if (!ok) return;
    for (const other of this.ctx.getWebSockets("s:" + att.session)) {
      if (other !== ws) {
        try { other.send(message); } catch {}
      }
    }
  }

  async webSocketClose(ws, code) {
    const att = ws.deserializeAttachment() || {};
    for (const other of this.ctx.getWebSockets("s:" + att.session)) {
      if (other !== ws) {
        try { other.send(JSON.stringify({ t: "peer", here: false, nick: att.nick })); } catch {}
      }
    }
    try { ws.close(code === 1005 ? 1000 : code, "fim"); } catch {}
  }
}
