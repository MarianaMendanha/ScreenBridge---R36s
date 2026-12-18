// ScreenBridge friends: the admin page. Cloudflare Access sits in front of this whole Worker;
// the Worker checks Access's signed token itself too (signature, issuer, audience, expiry,
// and that the login is ADMIN_EMAIL) before it reaches the hub.
const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };

function b64urlBytes(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  const bin = atob(s + "===".slice((s.length + 3) % 4));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}
const b64urlJson = (s) => JSON.parse(new TextDecoder().decode(b64urlBytes(s)));

let certs = { url: "", keys: [], t: 0 };
async function accessKeys(team, fetchImpl) {
  const url = `https://${team}.cloudflareaccess.com/cdn-cgi/access/certs`;
  if (certs.url !== url || Date.now() - certs.t > 3600_000) {
    const r = await fetchImpl(url);
    if (!r.ok) throw new Error("certs " + r.status);
    certs = { url, keys: (await r.json()).keys || [], t: Date.now() };
  }
  return certs.keys;
}

/** -> the login (email) of a valid Access token for this app, or "" */
export async function checkAccess(token, env, now = Date.now() / 1000, fetchImpl = (...a) => fetch(...a)) {
  if (!token || !env.ACCESS_TEAM || !env.ACCESS_AUD || !env.ADMIN_EMAIL) return "";
  const parts = token.split(".");
  if (parts.length !== 3) return "";
  let head, claims;
  try { head = b64urlJson(parts[0]); claims = b64urlJson(parts[1]); } catch { return ""; }
  if (head.alg !== "RS256") return "";
  const jwk = (await accessKeys(env.ACCESS_TEAM, fetchImpl)).find((k) => k.kid === head.kid);
  if (!jwk) return "";
  const key = await crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const ok = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, b64urlBytes(parts[2]),
    new TextEncoder().encode(parts[0] + "." + parts[1]));
  if (!ok) return "";
  const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  if (claims.iss !== `https://${env.ACCESS_TEAM}.cloudflareaccess.com` || !aud.includes(env.ACCESS_AUD)) return "";
  if (!(claims.exp > now) || (claims.nbf && claims.nbf > now + 60)) return "";
  const email = String(claims.email || "").toLowerCase();
  return email && email === env.ADMIN_EMAIL.trim().toLowerCase() ? email : "";
}

export default {
  async fetch(request, env) {
    if (!env.ACCESS_TEAM || !env.ACCESS_AUD || !env.ADMIN_EMAIL)
      return new Response("Admin ainda não configurado (veja admin/README.md).\n", { status: 503 });
    let who = "";
    try { who = await checkAccess(request.headers.get("cf-access-jwt-assertion"), env); } catch { who = ""; }
    if (!who) return new Response("Sem acesso.\n", { status: 403 });
    const url = new URL(request.url);
    if (url.pathname === "/" || url.pathname === "/index.html")
      return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store",
        "content-security-policy": "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'",
        "x-frame-options": "DENY" } });
    if (url.pathname === "/api/state" || url.pathname === "/api/action") {
      if (url.pathname === "/api/action" && (request.method !== "POST" ||
          (request.headers.get("origin") && request.headers.get("origin") !== url.origin)))
        return new Response(JSON.stringify({ ok: false, error: "não" }), { status: 403, headers: JSON_HEADERS });
      const stub = env.HUB.get(env.HUB.idFromName("hub"));
      const path = url.pathname === "/api/state" ? "/admin/state" : "/admin/action";
      const init = { method: request.method, headers: { "content-type": "application/json" } };
      if (request.method === "POST") init.body = await request.text();
      const r = await stub.fetch("https://hub" + path, init);
      return new Response(await r.text(), { status: r.status, headers: JSON_HEADERS });
    }
    return new Response("não encontrado\n", { status: 404 });
  },
};

const PAGE = `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ScreenBridge · admin</title>
<style>
body{font:14px/1.4 system-ui,sans-serif;margin:0;background:#16131f;color:#eee}
main{max-width:980px;margin:auto;padding:20px}
h1{font-size:20px;margin:0 0 14px}
.cards{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px}
.card{background:#231f31;border-radius:10px;padding:10px 14px;min-width:110px}
.card b{display:block;font-size:22px}
.card span{opacity:.7;font-size:12px}
section{background:#231f31;border-radius:10px;padding:12px 14px;margin-bottom:14px}
table{width:100%;border-collapse:collapse}
td,th{padding:6px;border-bottom:1px solid #332d45;text-align:left;font-size:13px}
th{opacity:.7;font-weight:500}
button{background:#3a3352;color:#eee;border:0;border-radius:8px;padding:6px 10px;cursor:pointer}
button.warn{background:#8a2c3c}
input{background:#16131f;color:#eee;border:1px solid #3a3352;border-radius:6px;padding:5px;width:70px}
.on{color:#4fd38a}.off{opacity:.5}
#msg{min-height:18px;opacity:.8}
</style></head><body><main>
<h1>ScreenBridge · servidor de amigos</h1>
<div class="cards" id="cards"></div>
<section><b>Pausa de emergência</b> <span id="ps"></span> <button id="pause"></button>
<p class="off">Em pausa, os consoles recebem "servidor em pausa" e nada muda nos dados.</p></section>
<section><b>Espectadores pela Cloudflare</b> <span id="lvs"></span><br><span id="lvu"></span><br>
limite do mês (GB) <input id="lcap" style="width:6em"> <button id="lsave">salvar</button> <button id="loff">desligar</button>
<p class="off">O grátis é 1.000 GB por mês (Realtime). Passou do limite, novas transmissões e espectadores são recusados até o mês virar.</p></section>
<section><b>Bloquear por código</b> <input id="code" maxlength="6" placeholder="ABC234"> <button id="blk" class="warn">bloquear</button> <button id="unblk">desbloquear</button></section>
<section><b>Limites</b> (tentativas por janela, em segundos)<table id="lim"></table><button id="save">salvar limites</button> <button id="reset">voltar ao padrão</button></section>
<section><b>Consoles</b><table id="devs"></table></section>
<p id="msg"></p></main><script>
const $=(i)=>document.getElementById(i);let S=null;
const esc=(s)=>String(s).replace(/[&<>"]/g,(c)=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const ago=(t)=>{const d=S.now-t;return d<120?d+" s":d<7200?Math.round(d/60)+" min":d<172800?Math.round(d/3600)+" h":Math.round(d/86400)+" d"};
async function act(b){const r=await fetch("/api/action",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(b)});
 const j=await r.json();$("msg").textContent=j.ok?"feito":"erro: "+j.error;load()}
async function load(){S=await (await fetch("/api/state")).json();const c=S.counts;
 $("cards").innerHTML=[["consoles ativos (30 dias)",c.consoles],["consoles no total",c.all_consoles],["online",c.online],["bloqueados",c.blocked],["amizades",c.friendships],["convites abertos",c.invites],["sessões",c.sessions],["no Telegram",c.telegram]]
  .map(([k,v])=>"<div class=card><b>"+v+"</b><span>"+k+"</span></div>").join("");
 $("ps").textContent=S.paused?"(EM PAUSA)":"(funcionando)";$("pause").textContent=S.paused?"tirar da pausa":"pausar";$("pause").className=S.paused?"":"warn";
 const L=S.live||{};$("lvs").textContent=!L.configured?"(não configurado)":L.off?"(DESLIGADO)":L.allowed?"(funcionando)":"(LIMITE ATINGIDO)";
 $("lvu").textContent="Usado em "+(L.month||"?")+": "+(L.gb||0)+" GB de "+(L.cap_gb||0)+" GB · transmissões abertas: "+(L.streams||0);
 if(document.activeElement!==$("lcap"))$("lcap").value=L.cap_gb||"";$("loff").textContent=L.off?"ligar":"desligar";$("loff").className=L.off?"":"warn";
 $("lim").innerHTML="<tr><th>limite</th><th>máximo</th><th>janela (s)</th><th>padrão</th></tr>"+Object.entries(S.limits).map(([k,[m,w]])=>
  "<tr><td>"+esc(k)+"</td><td><input data-k='"+esc(k)+"' data-i=0 value="+m+"></td><td><input data-k='"+esc(k)+"' data-i=1 value="+w+"></td><td class=off>"+S.defaults[k].join(" / ")+"</td></tr>").join("");
 $("devs").innerHTML="<tr><th>apelido</th><th>código</th><th>códigos antigos</th><th>visto</th><th>desde</th><th>Telegram</th><th></th></tr>"+S.devices.map((d)=>
  "<tr"+(d.active?"":" class=off")+"><td class="+(d.online?"on":"")+">"+esc(d.nick)+"</td><td>"+esc(d.code)+"</td><td class=off>"+esc((d.old_codes||[]).join(" "))+"</td><td>"+(d.online?"online":ago(d.last_seen))+"</td><td>"+ago(d.created)+"</td><td>"+(d.telegram?"sim":"")+"</td><td><button data-id='"+esc(d.id)+"' data-b="+(d.blocked?0:1)+" class="+(d.blocked?"":"warn")+">"+(d.blocked?"desbloquear":"bloquear")+"</button>"+(twin(d)?" <button data-m='"+esc(d.id)+"' title='O mesmo console registrado de novo: junta neste o registro mais antigo'>juntar com "+esc(twin(d).code)+"</button>":"")+"</td></tr>").join("")}
// the same console registered twice (same nickname): the newer record keeps the older one's friends
const twin=(d)=>S.devices.find((o)=>o.id!==d.id&&o.nick===d.nick&&o.created<d.created);
$("pause").onclick=()=>{if(S.paused||confirm("Pausar o servidor para todos os consoles?"))act({op:"pause",on:!S.paused})};
$("blk").onclick=()=>act({op:"block",code:$("code").value});$("unblk").onclick=()=>act({op:"unblock",code:$("code").value});
$("devs").onclick=(e)=>{const b=e.target.closest("button");if(b&&b.dataset.m){const d=S.devices.find((x)=>x.id===b.dataset.m),o=twin(d);
  if(o&&confirm("Juntar "+o.code+" em "+d.code+"? Amigos e Telegram passam para "+d.code+"; "+o.code+" vira código antigo."))act({op:"merge",from:o.id,into:d.id});return}
 if(b&&(b.dataset.b==="0"||confirm("Bloquear este console?")))act({op:b.dataset.b==="1"?"block":"unblock",id:b.dataset.id})};
$("save").onclick=()=>{const l={};document.querySelectorAll("#lim input").forEach((i)=>{(l[i.dataset.k]=l[i.dataset.k]||[0,0])[+i.dataset.i]=+i.value});act({op:"limits",limits:l})};
$("reset").onclick=()=>act({op:"limits",limits:{}});
$("lsave").onclick=()=>act({op:"live",cap_gb:+$("lcap").value});
$("loff").onclick=()=>{const L=S.live||{};if(L.off||confirm("Desligar os espectadores pela Cloudflare?"))act({op:"live",off:!L.off})};
load();setInterval(load,30000);
</script></body></html>`;
