// Cloudflare Worker + one Durable Object (SQLite storage, free plan) for ScreenBridge friends.
// All requests go to a single hub object: the data is tiny and this keeps it in one place.
import { DurableObject } from "cloudflare:workers";
import { Hub, relayAllowed } from "./hub.js";

const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/v1/")) return new Response("ScreenBridge friends\n", { status: 404 });
    const stub = env.HUB.get(env.HUB.idFromName("hub"));
    return stub.fetch(request);
  },
};

export class FriendsHub extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    const sql = (q, ...p) => [...ctx.storage.sql.exec(q, ...p)];
    this.hub = new Hub(sql);
  }

  async fetch(request) {
    const url = new URL(request.url);
    const ip = request.headers.get("cf-connecting-ip") || "";
    const auth = request.headers.get("authorization") || "";
    if (url.pathname === "/v1/ws") return this.openSocket(request, url, auth);
    let body = {};
    if (request.method === "POST") {
      const text = await request.text();
      if (text.length > 8192) return new Response(JSON.stringify({ ok: false, error: "grande demais" }), { status: 413, headers: JSON_HEADERS });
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
