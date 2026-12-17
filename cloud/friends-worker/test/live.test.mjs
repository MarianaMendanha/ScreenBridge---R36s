import test from "node:test";
import assert from "node:assert/strict";
import { Hub } from "../src/hub.js";
import { Sfu, SFU_BASE } from "../src/live.js";
import { sqliteAdapter } from "../dev/local.mjs";

// A pretend Realtime API: records calls, answers like the docs say.
function fakeSfu() {
  const calls = [];
  let n = 0;
  const fetchImpl = async (url, init) => {
    const path = url.slice(SFU_BASE.length);
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method: init.method, path, body, auth: init.headers.authorization });
    let out = {};
    if (path.endsWith("/sessions/new")) out = { sessionId: "sess" + String(++n).padStart(6, "0") };
    else if (path.endsWith("/datachannels/establish")) out = { requiresImmediateRenegotiation: true, sessionDescription: { type: "offer", sdp: "v=0 offer" } };
    else if (path.endsWith("/renegotiate")) out = {};
    else if (path.endsWith("/datachannels/new")) out = { dataChannels: [{ ...body.dataChannels[0], id: body.dataChannels[0].location === "local" ? 2 : 5 }] };
    return { ok: true, json: async () => out };
  };
  return { sfu: new Sfu("app1", "s3cret", fetchImpl), calls };
}

function setup(withSfu = true) {
  const clock = { t: 1_800_000_000 };
  const f = fakeSfu();
  const hub = new Hub(sqliteAdapter(), () => clock.t, null, withSfu ? f.sfu : null);
  const call = async (method, path, body = {}, token = "", ip = "1.1.1.1") =>
    hub.handle(method, path, body, token ? `Bearer ${token}` : "", ip);
  return { hub, clock, call, calls: f.calls };
}

test("live: console publishes once, a spectator pulls the same channel", async () => {
  const { call, calls } = setup();
  const a = (await call("POST", "/v1/register", { nick: "Mariana" })).body;
  const st = await call("POST", "/v1/live/start", {}, a.token);
  assert.equal(st.status, 200);
  assert.equal(st.body.sdp, "v=0 offer");
  assert.deepEqual(calls.slice(0, 2).map((c) => c.path), ["/apps/app1/sessions/new", `/apps/app1/sessions/${st.body.sessionId}/datachannels/establish`]);
  assert.equal(calls[0].auth, "Bearer s3cret");
  assert.equal((await call("POST", "/v1/live/ready", { sessionId: "other", sdp: "v=0 x" }, a.token)).status, 404);
  const rd = await call("POST", "/v1/live/ready", { sessionId: st.body.sessionId, sdp: "v=0 answer" }, a.token);
  assert.equal(rd.body.id, 2);
  assert.ok(rd.body.watch.length >= 20);
  assert.equal(calls.at(-1).body.dataChannels[0].location, "local");
  assert.ok(!JSON.stringify(rd.body).includes("s3cret"));

  // a spectator: no console token, only the watch key
  assert.equal((await call("POST", "/v1/live/watch", { watch: "wrongwrongwrong" })).status, 404);
  const w = await call("POST", "/v1/live/watch", { watch: rd.body.watch });
  assert.equal(w.status, 200);
  assert.equal((await call("POST", "/v1/live/watch/ready", { watch: "nope-nope-nope", sessionId: w.body.sessionId, sdp: "v=0 a" })).status, 404);
  const wr = await call("POST", "/v1/live/watch/ready", { watch: rd.body.watch, sessionId: w.body.sessionId, sdp: "v=0 a" });
  assert.equal(wr.body.id, 5);
  const pull = calls.at(-1).body.dataChannels[0];
  assert.equal(pull.location, "remote");
  assert.equal(pull.sessionId, st.body.sessionId);
  assert.equal(pull.dataChannelName, "frames");
  assert.equal((await call("POST", "/v1/live/watch/ready", { watch: rd.body.watch, sessionId: w.body.sessionId, sdp: "nope" })).status, 400);

  // the console stops: the key is dead
  await call("POST", "/v1/live/stop", {}, a.token);
  assert.equal((await call("POST", "/v1/live/watch", { watch: rd.body.watch })).status, 404);
});

test("live: monthly cap, admin view and off switch", async () => {
  const { hub, call, clock } = setup();
  const a = (await call("POST", "/v1/register", { nick: "M" })).body;
  const st = await call("POST", "/v1/live/start", {}, a.token);
  await call("POST", "/v1/live/ready", { sessionId: st.body.sessionId, sdp: "v=0 a" }, a.token);
  const GB = 1024 ** 3;
  let r = await call("POST", "/v1/live/report", { bytes: 5 * GB }, a.token);
  assert.equal(r.body.allowed, true);
  assert.equal(hub.adminState().live.gb, 5);
  hub.adminAction({ op: "live", cap_gb: 5 });
  assert.equal((await call("POST", "/v1/live/report", { bytes: 1 }, a.token)).body.allowed, false);
  assert.equal((await call("POST", "/v1/live/start", {}, a.token)).status, 503);
  // next month starts again from zero
  clock.t += 40 * 86400;
  assert.equal(hub.live.usage().bytes, 0);
  assert.equal((await call("POST", "/v1/live/start", {}, a.token)).status, 200);
  hub.adminAction({ op: "live", off: true });
  const off = await call("POST", "/v1/live/start", {}, a.token);
  assert.equal(off.status, 503);
  assert.match(off.body.error, /desligados/);
  assert.throws(() => hub.adminAction({ op: "live", cap_gb: 0 }));
  // a single report cannot add more than 20 GB
  hub.adminAction({ op: "live", off: false, cap_gb: 900 });
  await call("POST", "/v1/live/report", { bytes: 1e15 }, a.token);
  assert.equal(hub.live.usage().gb, 20);
});

test("live: without Realtime set up, clear refusal", async () => {
  const { call } = setup(false);
  const a = (await call("POST", "/v1/register", { nick: "M" })).body;
  const r = await call("POST", "/v1/live/start", {}, a.token);
  assert.equal(r.status, 501);
  assert.equal((await call("POST", "/v1/live/watch", { watch: "x".repeat(24) })).status, 501);
});
