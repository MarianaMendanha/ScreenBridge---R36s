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
  await call("POST", "/v1/heartbeat", { game: "Mario Kart" }, a.token);
  st = (await call("GET", "/v1/state", {}, a.token)).body;
  assert.equal(st.friends[0].online, false);       // Lucas went quiet
  st = (await call("GET", "/v1/state", {}, b.token)).body;
  assert.equal(st.friends[0].game, "Mario Kart");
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
