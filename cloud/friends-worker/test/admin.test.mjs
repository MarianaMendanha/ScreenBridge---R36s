import test from "node:test";
import assert from "node:assert/strict";
import { checkAccess } from "../admin/worker.js";

const enc = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
async function setup() {
  const kp = await crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048,
    publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
  const jwk = { ...(await crypto.subtle.exportKey("jwk", kp.publicKey)), kid: "k1" };
  const sign = async (claims, kid = "k1") => {
    const head = enc({ alg: "RS256", kid }), body = enc(claims);
    const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", kp.privateKey, new TextEncoder().encode(head + "." + body));
    return head + "." + body + "." + Buffer.from(sig).toString("base64url");
  };
  const fetchImpl = async () => ({ ok: true, json: async () => ({ keys: [jwk] }) });
  return { sign, fetchImpl };
}
const env = { ACCESS_TEAM: "time", ACCESS_AUD: "aud1", ADMIN_EMAIL: "Dona@Example.com" };
const good = { iss: "https://time.cloudflareaccess.com", aud: ["aud1"], email: "dona@example.com", exp: 2000 };

test("admin: only a signed Access token for this app and this login", async () => {
  const { sign, fetchImpl } = await setup();
  assert.equal(await checkAccess(await sign(good), env, 1000, fetchImpl), "dona@example.com");
  assert.equal(await checkAccess(await sign({ ...good, email: "outra@example.com" }), env, 1000, fetchImpl), "");
  assert.equal(await checkAccess(await sign({ ...good, aud: ["x"] }), env, 1000, fetchImpl), "");
  assert.equal(await checkAccess(await sign({ ...good, iss: "https://x.cloudflareaccess.com" }), env, 1000, fetchImpl), "");
  assert.equal(await checkAccess(await sign(good), env, 3000, fetchImpl), "");          // expired
  assert.equal(await checkAccess(await sign(good, "k9"), env, 1000, fetchImpl), "");    // unknown key
  const t = await sign(good);
  assert.equal(await checkAccess(t.slice(0, -4) + "AAAA", env, 1000, fetchImpl), "");  // bad signature
  assert.equal(await checkAccess(t, { ...env, ADMIN_EMAIL: "" }, 1000, fetchImpl), ""); // not configured
});
