// The hub on this computer, no Cloudflare account needed: Node's sqlite + a tiny WebSocket
// relay that behaves like the Durable Object. For tests and for trying two consoles at home.
//   node --experimental-sqlite dev/local.mjs [port] [db file]
import http from "node:http";
import crypto from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { Hub, relayAllowed } from "../src/hub.js";

export function sqliteAdapter(file = ":memory:") {
  const db = new DatabaseSync(file);
  return (q, ...p) => {
    const st = db.prepare(q);
    return /^\s*(SELECT|WITH)/i.test(q) ? st.all(...p) : (st.run(...p), []);
  };
}

function frame(text) {
  const data = Buffer.from(text);
  const n = data.length;
  const head = n < 126 ? Buffer.from([0x81, n])
    : n < 65536 ? Buffer.from([0x81, 126, n >> 8, n & 255])
      : (() => { const b = Buffer.alloc(10); b[0] = 0x81; b[1] = 127; b.writeBigUInt64BE(BigInt(n), 2); return b; })();
  return Buffer.concat([head, data]);
}

class Sock {
  constructor(socket, att) {
    this.socket = socket;
    this.att = att;
    this.buf = Buffer.alloc(0);
    this.open = true;
  }
  send(text) {
    if (this.open) this.socket.write(frame(text));
  }
  close() {
    if (!this.open) return;
    this.open = false;
    try { this.socket.end(Buffer.from([0x88, 0])); } catch {}
  }
  // -> list of text messages; null when the peer closed
  feed(chunk) {
    this.buf = Buffer.concat([this.buf, chunk]);
    const out = [];
    for (;;) {
      if (this.buf.length < 2) return out;
      const op = this.buf[0] & 15;
      let n = this.buf[1] & 127, off = 2;
      if (n === 126) { if (this.buf.length < 4) return out; n = this.buf.readUInt16BE(2); off = 4; }
      else if (n === 127) { if (this.buf.length < 10) return out; n = Number(this.buf.readBigUInt64BE(2)); off = 10; }
      const masked = this.buf[1] & 128;
      const need = off + (masked ? 4 : 0) + n;
      if (this.buf.length < need) return out;
      const mask = masked ? this.buf.subarray(off, off + 4) : null;
      const data = Buffer.from(this.buf.subarray(off + (masked ? 4 : 0), need));
      if (mask) for (let i = 0; i < data.length; i++) data[i] ^= mask[i % 4];
      this.buf = this.buf.subarray(need);
      if (op === 8) return null;
      if (op === 9) { this.socket.write(Buffer.concat([Buffer.from([0x8a, data.length]), data])); continue; }
      if (op === 1 || op === 2) out.push(data.toString());
    }
  }
}

export function startLocal(port = 0, file = ":memory:", now) {
  const hub = new Hub(sqliteAdapter(file), now);
  const sessions = new Map(); // session -> Set<Sock>
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://x");
    let text = "";
    for await (const c of req) text += c;
    let body = {};
    try { body = text ? JSON.parse(text) : {}; } catch { body = {}; }
    const ip = req.socket.remoteAddress || "";
    const r = await hub.handle(req.method, url.pathname, body, req.headers.authorization || "", ip);
    res.writeHead(r.status, { "content-type": "application/json" });
    res.end(JSON.stringify(r.body));
  });
  server.on("upgrade", async (req, socket) => {
    const url = new URL(req.url, "http://x");
    let who;
    try {
      if (url.pathname !== "/v1/ws") throw Object.assign(new Error("not found"), { status: 404 });
      who = await hub.sessionFor(req.headers.authorization || "", url.searchParams.get("session"));
    } catch (e) {
      socket.end(`HTTP/1.1 ${e.status || 403} No\r\ncontent-length: 0\r\n\r\n`);
      return;
    }
    const accept = crypto.createHash("sha1").update(req.headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
    const me = new Sock(socket, { ...who, n: 0, w: 0 });
    const set = sessions.get(who.session) || new Set();
    sessions.set(who.session, set);
    for (const o of [...set]) if (o.att.dev === who.dev) { o.close(); set.delete(o); }
    for (const o of set) {
      o.send(JSON.stringify({ t: "peer", here: true, nick: who.nick, role: who.role }));
      me.send(JSON.stringify({ t: "peer", here: true, nick: o.att.nick, role: o.att.role }));
    }
    set.add(me);
    const bye = () => {
      if (!set.has(me)) return;
      set.delete(me);
      me.close();
      for (const o of set) o.send(JSON.stringify({ t: "peer", here: false, nick: who.nick }));
    };
    socket.on("data", (chunk) => {
      const msgs = me.feed(chunk);
      if (msgs === null) return bye();
      for (const m of msgs) {
        if (!relayAllowed(me.att, m.length, Date.now())) continue;
        for (const o of set) if (o !== me) o.send(m);
      }
    });
    socket.on("close", bye);
    socket.on("error", bye);
  });
  return new Promise((ok) => server.listen(port, "127.0.0.1", () => ok({ server, hub, port: server.address().port })));
}

if (process.argv[1] && process.argv[1].endsWith("local.mjs")) {
  const { port } = await startLocal(Number(process.argv[2] || 8787), process.argv[3] || ":memory:");
  console.log(`hub local em http://127.0.0.1:${port}`);
}
