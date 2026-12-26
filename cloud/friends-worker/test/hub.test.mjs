import test from "node:test";
import assert from "node:assert/strict";
import { Hub, cleanGame, relayAllowed, ALPHABET } from "../src/hub.js";
import { sqliteAdapter } from "../dev/local.mjs";

function setup() {
  const clock = { t: 1_000_000 };
  const hub = new Hub(sqliteAdapter(), () => clock.t);
  const call = async (method, path, body = {}, token = "", ip = "1.1.1.1") =>
    hub.handle(method, path, body, token ? `Bearer ${token}` : "", ip);
  return { hub, clock, call };
}

async function reg(call, nick, ip) {
  const r = await call("POST", "/v1/register", { nick }, "", ip);
  assert.equal(r.status, 200);
  return r.body;
}

test("register keeps only the token's hash and makes a valid code", async () => {
  const { hub, call } = setup();
  const a = await reg(call, "Mariana");
  assert.match(a.code, new RegExp(`^[${ALPHABET}]{6}$`));
  const row = hub.sql("SELECT * FROM devices")[0];
  assert.notEqual(row.token_hash, a.token);
  assert.equal(row.token_hash.length, 64);
  const st = await call("GET", "/v1/state", {}, a.token);
  assert.equal(st.body.me.nick, "Mariana");
  assert.ok(!JSON.stringify(st.body).includes(a.token));
  assert.equal((await call("GET", "/v1/state", {}, "x".repeat(30))).status, 401);
});

test("register keeps the console's own code when it is free", async () => {
  const { call } = setup();
  const a = (await call("POST", "/v1/register", { nick: "Lia", code: "lea-234" })).body;
  assert.equal(a.code, "LEA234");
  const b = (await call("POST", "/v1/register", { nick: "Teo", code: "LEA234" })).body;
  assert.notEqual(b.code, "LEA234");
  assert.match(b.code, new RegExp(`^[${ALPHABET}]{6}$`));
  const c = (await call("POST", "/v1/register", { nick: "Rui", code: "I0O1AB" })).body;   // not a valid code
  assert.match(c.code, new RegExp(`^[${ALPHABET}]{6}$`));
});

test("friends by code: request, accept, presence, remove", async () => {
  const { call, clock } = setup();
  const a = await reg(call, "Mariana"), b = await reg(call, "Lucas");
  assert.equal((await call("POST", "/v1/friends/request", { code: "ZZZZZZ" }, a.token)).status, 404);
  const r = await call("POST", "/v1/friends/request", { code: b.code.toLowerCase() }, a.token);
  assert.equal(r.body.pending, true);
  let st = (await call("GET", "/v1/state", {}, b.token)).body;
  assert.deepEqual(st.incoming.map((x) => x.nick), ["Mariana"]);
  await call("POST", "/v1/friends/answer", { id: a.id, accept: true }, b.token);
  st = (await call("GET", "/v1/state", {}, a.token)).body;
  assert.deepEqual(st.friends.map((f) => [f.nick, f.online]), [["Lucas", true]]);
  clock.t += 400;
  await call("POST", "/v1/heartbeat", { game: { name: "Mario Kart", system: "n64" } }, a.token);
  st = (await call("GET", "/v1/state", {}, a.token)).body;
  assert.equal(st.friends[0].online, false);       // Lucas went quiet
  st = (await call("GET", "/v1/state", {}, b.token)).body;
  assert.equal(st.friends[0].game.name, "Mario Kart");
  await call("POST", "/v1/friends/remove", { id: b.id }, a.token);
  assert.deepEqual((await call("GET", "/v1/state", {}, b.token)).body.friends, []);
});

test("asking each other makes friends at once", async () => {
  const { call } = setup();
  const a = await reg(call, "A"), b = await reg(call, "B");
  await call("POST", "/v1/friends/request", { code: b.code }, a.token);
  const r = await call("POST", "/v1/friends/request", { code: a.code }, b.token);
  assert.equal(r.body.friends, true);
});

test("guessing codes is limited per console", async () => {
  const { call } = setup();
  const a = await reg(call, "A");
  let last;
  for (let i = 0; i < 11; i++) last = await call("POST", "/v1/friends/request", { code: "ZZZZZZ" }, a.token);
  assert.equal(last.status, 429);
});

test("invite to play: only friends, single answer, session for both", async () => {
  const { call, hub } = setup();
  const a = await reg(call, "A"), b = await reg(call, "B"), c = await reg(call, "C");
  await call("POST", "/v1/friends/request", { code: b.code }, a.token);
  await call("POST", "/v1/friends/answer", { id: a.id, accept: true }, b.token);
  assert.equal((await call("POST", "/v1/invite", { to: c.id }, a.token)).status, 403);
  const inv = (await call("POST", "/v1/invite", { to: b.id, game: { name: "Pokemon", system: "gba",
    sha256: "a".repeat(64), path: "/roms/x.gba" } }, a.token)).body;
  const calls = (await call("GET", "/v1/state", {}, b.token)).body.calls;
  assert.equal(calls[0].nick, "A");
  assert.deepEqual(Object.keys(calls[0].game).sort(), ["name", "sha256", "system"]);   // no path
  assert.equal((await call("POST", "/v1/invite/status", { invite: inv.invite }, a.token)).body.answer, "");
  const yes = (await call("POST", "/v1/invite/answer", { invite: inv.invite, accept: true }, b.token)).body;
  assert.ok(yes.session);
  const st = (await call("POST", "/v1/invite/status", { invite: inv.invite }, a.token)).body;
  assert.equal(st.session, yes.session);
  assert.equal((await call("POST", "/v1/invite/answer", { invite: inv.invite, accept: true }, b.token)).status, 404);
  assert.equal((await hub.sessionFor(`Bearer ${a.token}`, yes.session)).role, "host");
  assert.equal((await hub.sessionFor(`Bearer ${b.token}`, yes.session)).role, "guest");
  await assert.rejects(hub.sessionFor(`Bearer ${c.token}`, yes.session));
});

test("quick match code: no friendship, used once, expires", async () => {
  const { call, clock } = setup();
  const a = await reg(call, "Host"), b = await reg(call, "Guest"), c = await reg(call, "Late");
  const m = (await call("POST", "/v1/match/new", {}, a.token)).body;
  assert.equal((await call("POST", "/v1/match/join", { code: m.code }, a.token)).status, 400);
  const j = (await call("POST", "/v1/match/join", { code: m.code }, b.token)).body;
  assert.equal(j.nick, "Host");
  const s = (await call("POST", "/v1/match/status", { code: m.code }, a.token)).body;
  assert.deepEqual([s.joined, s.session, s.nick], [true, j.session, "Guest"]);
  assert.equal((await call("POST", "/v1/match/join", { code: m.code }, c.token)).status, 404);
  assert.deepEqual((await call("GET", "/v1/state", {}, a.token)).body.friends, []);
  const m2 = (await call("POST", "/v1/match/new", {}, a.token)).body;
  clock.t += 601;
  assert.equal((await call("POST", "/v1/match/join", { code: m2.code }, c.token)).status, 404);
});

test("relay limits size and rate", () => {
  const att = {};
  assert.equal(relayAllowed(att, 5000, 0), false);
  let ok = 0;
  for (let i = 0; i < 200; i++) ok += relayAllowed(att, 50, 1000) ? 1 : 0;
  assert.equal(ok, 120);
  assert.equal(relayAllowed(att, 50, 2100), true);
  assert.equal(cleanGame({ sha256: "nothex" }).sha256, "");
});

// -- Telegram ----------------------------------------------------------------------------------
function fakeTelegram() {
  const sent = [];
  return {
    sent,
    invites: true,
    async linkUrl(code) { return `https://t.me/sb_bot?start=${code}`; },
    async send(chat, text, buttons) { sent.push({ chat, text, buttons }); },
    async answerButton() {},
    async dropButtons() {},
  };
}

test("telegram: link by consent, invite with buttons, refuse tells the host, /parar", async () => {
  const clock = { t: 1_000_000 };
  const tg = fakeTelegram();
  const hub = new Hub(sqliteAdapter(), () => clock.t, tg);
  const call = async (m, p, b = {}, t = "") => hub.handle(m, p, b, t ? `Bearer ${t}` : "", "1.1.1.1");
  const a = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  const b = (await call("POST", "/v1/register", { nick: "Lia" })).body;
  await call("POST", "/v1/friends/request", { code: b.code }, a.token);
  await call("POST", "/v1/friends/request", { code: a.code }, b.token);
  // Lia links her Telegram: /start <code> asks first, the button binds
  const link = (await call("POST", "/v1/tg/link", {}, b.token)).body;
  const code = link.url.split("start=")[1];
  await hub.telegram({ message: { chat: { id: 77 }, text: `/start ${code}` } });
  assert.equal((await call("GET", "/v1/state", {}, b.token)).body.tg, false);  // not before she agrees
  assert.deepEqual(tg.sent.at(-1).buttons[0].map((x) => x.data), [`link:${code}`, "link:no"]);
  await hub.telegram({ callback_query: { id: "c1", data: `link:${code}`, message: { chat: { id: 77 }, message_id: 1 } } });
  assert.equal((await call("GET", "/v1/state", {}, b.token)).body.tg, true);
  // the code works once
  await hub.telegram({ callback_query: { id: "c2", data: `link:${code}`, message: { chat: { id: 99 }, message_id: 2 } } });
  assert.equal(hub.sql("SELECT COUNT(*) AS n FROM tg_chats")[0].n, 1);
  // Mari invites: Lia's Telegram gets the buttons, a 10 min invite at most
  const inv = (await call("POST", "/v1/invite", { to: b.id, game: { name: "Contra" }, ttl: 9999 }, a.token)).body;
  assert.equal(inv.telegram, true);
  assert.equal(inv.expires - clock.t, 600);
  const msg = tg.sent.at(-1);
  assert.equal(msg.chat, "77");
  assert.match(msg.text, /Mari quer jogar Contra/);
  // another chat cannot answer for her
  await hub.telegram({ callback_query: { id: "c3", data: `inv:n:${inv.invite}`, message: { chat: { id: 99 }, message_id: 3 } } });
  assert.equal((await call("POST", "/v1/invite/status", { invite: inv.invite }, a.token)).body.answer, "");
  // she says no: the host sees it at once
  await hub.telegram({ callback_query: { id: "c4", data: `inv:n:${inv.invite}`, message: { chat: { id: 77 }, message_id: 4 } } });
  const st = (await call("POST", "/v1/invite/status", { invite: inv.invite }, a.token)).body;
  assert.deepEqual([st.answer, st.telegram], ["no", "no"]);
  // yes keeps the invite open for her console, and tells the host
  const inv2 = (await call("POST", "/v1/invite", { to: b.id, game: { name: "Contra" } }, a.token)).body;
  await hub.telegram({ callback_query: { id: "c5", data: `inv:y:${inv2.invite}`, message: { chat: { id: 77 }, message_id: 5 } } });
  const st2 = (await call("POST", "/v1/invite/status", { invite: inv2.invite }, a.token)).body;
  assert.deepEqual([st2.answer, st2.telegram], ["", "yes"]);
  assert.equal((await call("POST", "/v1/invite/answer", { invite: inv2.invite, accept: true }, b.token)).status, 200);
  // /parar
  await hub.telegram({ message: { chat: { id: 77 }, text: "/parar" } });
  assert.equal((await call("GET", "/v1/state", {}, b.token)).body.tg, false);
  assert.equal((await call("POST", "/v1/invite", { to: b.id }, a.token)).body.telegram, false);
});

test("telegram: a friend request reaches Telegram, and can be answered there", async () => {
  const tg = fakeTelegram();
  const hub = new Hub(sqliteAdapter(), () => 1_000_000, tg);
  const call = async (m, p, b = {}, t = "") => hub.handle(m, p, b, t ? `Bearer ${t}` : "", "1.1.1.1");
  const a = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  const b = (await call("POST", "/v1/register", { nick: "Lia" })).body;
  const c = (await call("POST", "/v1/register", { nick: "Teo" })).body;
  hub.sql("INSERT INTO tg_chats (dev, chat, created) VALUES (?, '77', 1)", b.id);   // Lia's Telegram
  hub.sql("INSERT INTO tg_chats (dev, chat, created) VALUES (?, '55', 1)", a.id);   // Mari's
  // Mari adds Lia: Lia's Telegram asks, with buttons; asking again sends nothing new
  const r = (await call("POST", "/v1/friends/request", { code: b.code }, a.token)).body;
  assert.equal(r.telegram, true);
  const msg = tg.sent.at(-1);
  assert.equal(msg.chat, "77");
  assert.match(msg.text, /Mari quer ser seu amigo/);
  assert.deepEqual(msg.buttons[0].map((x) => x.data), [`fr:y:${a.id}`, `fr:n:${a.id}`]);
  const n = tg.sent.length;
  assert.equal((await call("POST", "/v1/friends/request", { code: b.code }, a.token)).body.telegram, false);
  assert.equal(tg.sent.length, n);
  // another chat cannot answer for her
  await hub.telegram({ callback_query: { id: "x", data: `fr:y:${a.id}`, message: { chat: { id: 99 }, message_id: 1 } } });
  assert.equal((await call("GET", "/v1/state", {}, b.token)).body.friends.length, 0);
  // Lia taps Aceitar: friends, and Mari's Telegram hears it
  await hub.telegram({ callback_query: { id: "y", data: `fr:y:${a.id}`, message: { chat: { id: 77 }, message_id: 2 } } });
  assert.deepEqual((await call("GET", "/v1/state", {}, b.token)).body.friends.map((f) => f.nick), ["Mari"]);
  assert.ok(tg.sent.some((m) => m.chat === "55" && /Lia aceitou/.test(m.text)));
  assert.match(tg.sent.at(-1).text, /agora são amigos/);
  // the same button again: already friends, nothing breaks
  await hub.telegram({ callback_query: { id: "z", data: `fr:y:${a.id}`, message: { chat: { id: 77 }, message_id: 2 } } });
  // Teo asks, Lia taps Recusar: no friendship, the request is gone
  await call("POST", "/v1/friends/request", { code: b.code }, c.token);
  await hub.telegram({ callback_query: { id: "w", data: `fr:n:${c.id}`, message: { chat: { id: 77 }, message_id: 3 } } });
  const st = (await call("GET", "/v1/state", {}, b.token)).body;
  assert.deepEqual([st.friends.length, st.incoming.length], [1, 0]);
  assert.match(tg.sent.at(-1).text, /recusei o pedido de Teo/);
  // accepted on the console: the asker's Telegram hears it too
  await call("POST", "/v1/friends/request", { code: a.code }, c.token);
  await call("POST", "/v1/friends/answer", { id: c.id, accept: true }, a.token);
  assert.equal(tg.sent.filter((m) => m.chat === "55" && /quer ser seu amigo/.test(m.text)).length, 1);
});

test("telegram: invitations stay off until enabled", async () => {
  const tg = fakeTelegram();
  tg.invites = false;
  const hub = new Hub(sqliteAdapter(), () => 1_000_000, tg);
  const call = async (m, p, b = {}, t = "") => hub.handle(m, p, b, t ? `Bearer ${t}` : "", "1.1.1.1");
  const a = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  const b = (await call("POST", "/v1/register", { nick: "Lia" })).body;
  await call("POST", "/v1/friends/request", { code: b.code }, a.token);
  await call("POST", "/v1/friends/request", { code: a.code }, b.token);
  hub.sql("INSERT INTO tg_chats (dev, chat, created) VALUES (?, '77', 1)", b.id);
  assert.equal((await call("POST", "/v1/invite", { to: b.id }, a.token)).body.telegram, false);
  assert.equal(tg.sent.length, 0);
  await hub.telegram({ message: { chat: { id: 77 }, text: "/ajuda" } });
  assert.match(tg.sent.at(-1).text, /Amigos/);
});

test("invite: the host cancels, the friend's list drops it, answering says it ended", async () => {
  const hub = new Hub(sqliteAdapter(), () => 1_000_000, null);
  const call = async (m, p, b = {}, t = "") => hub.handle(m, p, b, t ? `Bearer ${t}` : "", "1.1.1.1");
  const a = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  const b = (await call("POST", "/v1/register", { nick: "Lia" })).body;
  await call("POST", "/v1/friends/request", { code: b.code }, a.token);
  await call("POST", "/v1/friends/request", { code: a.code }, b.token);
  const inv = (await call("POST", "/v1/invite", { to: b.id, game: { name: "Contra" } }, a.token)).body;
  assert.equal((await call("GET", "/v1/state", {}, b.token)).body.calls.length, 1);
  // only the host can cancel it
  await call("POST", "/v1/invite/cancel", { invite: inv.invite }, b.token);
  assert.equal((await call("GET", "/v1/state", {}, b.token)).body.calls.length, 1);
  await call("POST", "/v1/invite/cancel", { invite: inv.invite }, a.token);
  assert.equal((await call("GET", "/v1/state", {}, b.token)).body.calls.length, 0);
  assert.equal((await call("POST", "/v1/invite/answer", { invite: inv.invite, accept: true }, b.token)).status, 404);
});

test("telegram: no bot configured", async () => {
  const { call } = setup();
  const a = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  assert.equal((await call("POST", "/v1/tg/link", {}, a.token)).status, 503);
  assert.equal((await call("GET", "/v1/state", {}, a.token)).body.tg_bot, false);
});

test("presence: what a friend plays, only while online, never a path", async () => {
  const { call, clock } = setup();
  const a = await reg(call, "Ana", "1.1.1.1"), b = await reg(call, "Bia", "2.2.2.2");
  await call("POST", "/v1/friends/request", { code: b.code }, a.token);
  await call("POST", "/v1/friends/answer", { id: a.id, accept: true }, b.token);
  await call("POST", "/v1/heartbeat", { game: { name: "Contra", system: "nes", players: 2, path: "/roms/x" } }, b.token);
  let st = (await call("GET", "/v1/state", {}, a.token)).body;
  assert.deepEqual(st.friends[0].game, { name: "Contra", system: "nes", players: 2 });
  await call("POST", "/v1/heartbeat", { game: "" }, b.token);
  st = (await call("GET", "/v1/state", {}, a.token)).body;
  assert.equal(st.friends[0].game, "");
  await call("POST", "/v1/heartbeat", { game: { name: "Contra", system: "nes" } }, b.token);
  clock.t += 1000;
  await call("POST", "/v1/heartbeat", {}, a.token);
  st = (await call("GET", "/v1/state", {}, a.token)).body;
  assert.equal(st.friends[0].online, false);
  assert.equal(st.friends[0].game, "");
});

test("admin: counts, block a console by code, pause, limits without redeploy", async () => {
  const { hub, call } = setup();
  const a = await reg(call, "Ana", "1.1.1.1"), b = await reg(call, "Bia", "2.2.2.2");
  let st = (await hub.adminHandle("GET", "/admin/state")).body;
  assert.equal(st.counts.consoles, 2);
  assert.equal(st.counts.online, 2);
  assert.ok(!JSON.stringify(st).includes(a.token));
  assert.ok(!("token_hash" in st.devices[0]));
  await hub.adminHandle("POST", "/admin/action", { op: "block", code: b.code });
  assert.equal((await call("GET", "/v1/state", {}, b.token)).status, 403);
  assert.equal((await call("GET", "/v1/state", {}, a.token)).status, 200);
  await hub.adminHandle("POST", "/admin/action", { op: "unblock", code: b.code });
  assert.equal((await call("GET", "/v1/state", {}, b.token)).status, 200);
  await hub.adminHandle("POST", "/admin/action", { op: "pause", on: true });
  assert.equal((await call("GET", "/v1/state", {}, a.token)).status, 503);
  assert.equal((await call("GET", "/v1/health")).status, 200);
  await hub.adminHandle("POST", "/admin/action", { op: "pause", on: false });
  const r = (await hub.adminHandle("POST", "/admin/action", { op: "limits", limits: { register_ip: [1, 3600], bogus: [1, 1] } })).body;
  assert.deepEqual(r.limits.register_ip, [1, 3600]);
  assert.ok(!("bogus" in r.limits));
  assert.equal((await call("POST", "/v1/register", { nick: "C" }, "", "9.9.9.9")).status, 200);
  assert.equal((await call("POST", "/v1/register", { nick: "D" }, "", "9.9.9.9")).status, 429);
  assert.equal((await hub.adminHandle("POST", "/admin/action", { op: "x" })).status, 400);
});

test("same console registering again keeps its record; old codes and merge", async () => {
  const { hub, clock, call } = setup();
  const inst = "A".repeat(32);
  const a = (await call("POST", "/v1/register", { nick: "Mari", install: inst })).body;
  const lia = await reg(call, "Lia");
  await call("POST", "/v1/friends/request", { code: a.code }, lia.token);
  await call("POST", "/v1/friends/request", { code: lia.code }, a.token);
  const again = (await call("POST", "/v1/register", { nick: "Mari", install: inst })).body;
  assert.equal(again.id, a.id);
  assert.equal(again.code, a.code);
  assert.equal((await call("GET", "/v1/state", {}, a.token)).status, 401);   // old token is gone
  assert.equal((await call("GET", "/v1/state", {}, again.token)).body.friends.length, 1);
  assert.equal(hub.sql("SELECT COUNT(*) AS n FROM devices")[0].n, 2);
  // a new code: the old one still finds the console
  const nc = (await call("POST", "/v1/code/new", {}, again.token)).body.code;
  const bia = await reg(call, "Bia");
  const rq = await call("POST", "/v1/friends/request", { code: a.code }, bia.token);
  assert.equal(rq.body.friend.id, a.id);
  // a console from before 0.2.33 that registered twice: the admin merges them
  const old = await reg(call, "Caio");
  await call("POST", "/v1/friends/request", { code: lia.code }, old.token);
  await call("POST", "/v1/friends/request", { code: old.code }, lia.token);
  clock.t += 100;
  const neu = await reg(call, "Caio");
  assert.equal((await call("POST", "/v1/install", { install: "B".repeat(30) }, neu.token)).status, 200);
  hub.adminAction({ op: "merge", from: old.id, into: neu.id });
  const st = hub.adminState();
  const caio = st.devices.filter((d) => d.nick === "Caio");
  assert.equal(caio.length, 1);
  assert.deepEqual(caio[0].old_codes, [old.code]);
  assert.equal((await call("GET", "/v1/state", {}, neu.token)).body.friends[0].nick, "Lia");
  assert.equal(st.devices.find((d) => d.id === a.id).old_codes[0], a.code);
  assert.notEqual(nc, a.code);
  clock.t += 31 * 86400;
  await call("POST", "/v1/heartbeat", {}, neu.token);
  assert.equal(hub.adminState().counts.consoles, 1);   // only the ones seen in 30 days
  assert.equal(hub.adminState().counts.all_consoles, 4);
});

test("avatar: preset or own picture; friends see it with last seen and since; a Telegram photo sets it", async () => {
  const clock = { t: 1_000_000 };
  const tg = fakeTelegram();
  const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3, 4]);
  tg.download = async () => jpeg;
  const hub = new Hub(sqliteAdapter(), () => clock.t, tg);
  const call = async (m, p, b = {}, t = "") => hub.handle(m, p, b, t ? `Bearer ${t}` : "", "1.1.1.1");
  const a = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  const b = (await call("POST", "/v1/register", { nick: "Lia" })).body;
  const c = (await call("POST", "/v1/register", { nick: "Estranho" })).body;
  await call("POST", "/v1/friends/request", { code: b.code }, a.token);
  await call("POST", "/v1/friends/request", { code: a.code }, b.token);
  // a ready-made one
  assert.equal((await call("POST", "/v1/avatar", { ref: "preset:gato" }, b.token)).status, 200);
  let f = (await call("GET", "/v1/state", {}, a.token)).body.friends[0];
  assert.equal(f.avatar, "preset:gato");
  assert.equal(f.since, 1_000_000);
  assert.ok(f.seen > 0);
  // an own picture must match its hash
  const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 9, 9]);
  const h = (await import("node:crypto")).createHash("sha1").update(png).digest("hex").slice(0, 16);
  assert.equal((await call("POST", "/v1/avatar", { ref: "img:0000000000000000", png: png.toString("base64") }, b.token)).status, 400);
  assert.equal((await call("POST", "/v1/avatar", { ref: "img:" + h, png: png.toString("base64") }, b.token)).status, 200);
  assert.equal((await call("GET", "/v1/state", {}, a.token)).body.friends[0].avatar, "img:" + h);
  const got = (await call("POST", "/v1/avatar/get", { id: b.id, h }, a.token)).body;
  assert.equal(Buffer.from(got.png, "base64").toString("hex"), png.toString("hex"));
  assert.equal((await call("POST", "/v1/avatar/get", { id: b.id, h }, c.token)).status, 403);   // not a friend
  // Lia sends a photo to the bot: it becomes her picture
  const link = (await call("POST", "/v1/tg/link", {}, b.token)).body;
  const code = link.url.split("start=")[1];
  await hub.telegram({ callback_query: { id: "c1", data: `link:${code}`, message: { chat: { id: 77 }, message_id: 1 } } });
  clock.t += 10;
  await hub.telegram({ message: { chat: { id: 77 }, photo: [{ file_id: "s", width: 90 }, { file_id: "m", width: 320 }] } });
  const me = (await call("GET", "/v1/state", {}, b.token)).body.me;
  assert.match(me.avatar, /^img:[0-9a-f]{16}$/);
  assert.equal(me.avatar_t, 1_000_010);
  assert.match(tg.sent.at(-1).text, /sua foto/);
  assert.ok(tg.sent.some((m) => m.chat === "77" && /Mande uma foto/.test(m.text)));   // said when the alerts went on
  // an unlinked chat is told how
  await hub.telegram({ message: { chat: { id: 5 }, photo: [{ file_id: "x", width: 320 }] } });
  assert.match(tg.sent.at(-1).text, /ligue os avisos/);
});

test("merge keeps the newer profile picture", async () => {
  const { call, clock, hub } = setup();
  const a = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3]);
  await hub.storeAvatar(a.id, new Uint8Array(png));
  clock.t += 10;
  const b = (await call("POST", "/v1/register", { nick: "Mari" })).body;
  hub.merge(a.id, b.id);
  const me = hub.one("SELECT avatar FROM devices WHERE id = ?", b.id);
  assert.match(me.avatar, /^img:[0-9a-f]{16}$/);
  assert.ok(hub.one("SELECT 1 AS x FROM avatars WHERE dev = ?", b.id));
  assert.ok(!hub.one("SELECT 1 AS x FROM avatars WHERE dev = ?", a.id));
});

test("a cable-link invite carries the host's addresses, only plain IPv4, at most 4", () => {
  const g = cleanGame({ name: "Contra", addrs: ["192.168.137.50", "100.105.252.36", "evil.com", "999.1.1.1",
    "10.0.0.1", "10.0.0.2", "10.0.0.3"] });
  assert.deepEqual(g.addrs, ["192.168.137.50", "100.105.252.36", "10.0.0.1", "10.0.0.2"]);
  assert.equal(cleanGame({ name: "x" }).addrs, undefined);
});

test("a guest of the lobby brings its own friend: the host invites in the guest's name", async () => {
  const { call } = setup();
  const host = await reg(call, "Mari"), guest = await reg(call, "Luan"), bia = await reg(call, "Bia"),
    eve = await reg(call, "Eve");
  const befriend = async (x, y) => {
    await call("POST", "/v1/friends/request", { code: y.code }, x.token);
    await call("POST", "/v1/friends/answer", { id: x.id, accept: true }, y.token);
  };
  await befriend(host, guest);
  await befriend(guest, bia);
  // not friends with Bia, and no session with Luan yet: refused
  assert.equal((await call("POST", "/v1/invite", { to: bia.id, via: guest.id }, host.token)).status, 403);
  const inv = (await call("POST", "/v1/invite", { to: guest.id }, host.token)).body.invite;
  assert.ok((await call("POST", "/v1/invite/answer", { invite: inv, accept: true }, guest.token)).body.session);
  // Luan is in Mari's lobby now: Mari may call Luan's friend Bia, never a stranger (Eve)
  const r = await call("POST", "/v1/invite", { to: bia.id, via: guest.id, game: { name: "Contra", system: "nes" } }, host.token);
  assert.equal(r.status, 200);
  assert.equal((await call("POST", "/v1/invite", { to: eve.id, via: guest.id }, host.token)).status, 403);
  assert.equal((await call("POST", "/v1/invite", { to: bia.id, via: eve.id }, host.token)).status, 403);
  const st = (await call("GET", "/v1/state", {}, bia.token)).body;
  assert.deepEqual(st.calls.map((c) => [c.nick, c.via]), [["Mari", "Luan"]]);
  const a = await call("POST", "/v1/invite/answer", { invite: r.body.invite, accept: true }, bia.token);
  assert.ok(a.body.session);   // Bia's session is with Mari, the room's owner
  const s = (await call("POST", "/v1/invite/status", { invite: r.body.invite }, host.token)).body;
  assert.equal(s.session, a.body.session);
});

test("over the local link the guest vouches for its friend; the host's invite needs it", async () => {
  const { call, clock } = setup();
  const host = await reg(call, "Mari"), guest = await reg(call, "Luan"), bia = await reg(call, "Bia");
  const befriend = async (x, y) => {
    await call("POST", "/v1/friends/request", { code: y.code }, x.token);
    await call("POST", "/v1/friends/answer", { id: x.id, accept: true }, y.token);
  };
  await befriend(host, guest);
  await befriend(guest, bia);
  assert.equal((await call("POST", "/v1/invite", { to: bia.id, via: guest.id }, host.token)).status, 403);
  assert.equal((await call("POST", "/v1/invite/vouch", { to: host.id, host: bia.id }, guest.token)).status, 200);
  assert.equal((await call("POST", "/v1/invite/vouch", { to: bia.id, host: "nobody" }, guest.token)).status, 403);
  assert.equal((await call("POST", "/v1/invite/vouch", { to: bia.id, host: host.id }, guest.token)).status, 200);
  assert.equal((await call("POST", "/v1/invite", { to: bia.id, via: guest.id }, host.token)).status, 200);
  clock.t += 601;   // the vouch lasts 10 min
  assert.equal((await call("POST", "/v1/invite", { to: bia.id, via: guest.id }, host.token)).status, 403);
});

test("a standing link between friends: same session for both, renewed, never for strangers", async () => {
  const { hub, clock, call } = setup();
  const mari = await reg(call, "Mari"), luan = await reg(call, "Luan"), eve = await reg(call, "Eve");
  await call("POST", "/v1/friends/request", { code: luan.code }, mari.token);
  await call("POST", "/v1/friends/answer", { id: mari.id, accept: true }, luan.token);
  const a = await call("POST", "/v1/link", { to: luan.id }, mari.token);
  const b = await call("POST", "/v1/link", { to: mari.id }, luan.token);
  assert.equal(a.status, 200);
  assert.equal(a.body.session, b.body.session);
  assert.equal((await call("POST", "/v1/link", { to: eve.id }, mari.token)).status, 403);
  assert.equal((await call("POST", "/v1/link", { to: mari.id }, mari.token)).status, 403);
  const who = await hub.sessionFor(`Bearer ${luan.token}`, a.body.session);
  assert.equal(who.session, a.body.session);
  await assert.rejects(hub.sessionFor(`Bearer ${eve.token}`, a.body.session));
  clock.t += 3600;
  const c = await call("POST", "/v1/link", { to: luan.id }, mari.token);
  assert.equal(c.body.session, a.body.session);
  assert.ok(c.body.expires > a.body.expires);
});
