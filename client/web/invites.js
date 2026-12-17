/* ScreenBridge — a friend's invitation, in the corner of the page (owner only).
 * A small card slides in at the bottom right; a click opens it with "Aceitar" and
 * "Agora não". Accepting asks the console to take the call (the same as A on its banner);
 * "Agora não" tells the friend's console at once, so its seat frees.
 * Inside the PC app, the launcher also shows a Windows notification while this window
 * is in the background. */
(() => {
  "use strict";
  const seen = new Set();
  let box = null, cur = null, hideT = null;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }

  function show(call) {
    cur = call;
    if (!box) { box = el("div", "invite glass"); box.setAttribute("role", "alert"); document.body.appendChild(box); }
    box.replaceChildren();
    box.classList.remove("open", "out");
    const head = el("button", "invite-head");
    head.type = "button";
    head.append(el("b", "", call.nick), el("span", "", call.game ? `chamou para jogar ${call.game}` : "quer jogar com você"));
    head.onclick = () => box.classList.toggle("open");
    const acts = el("div", "invite-acts");
    const yes = el("button", "btn primary", "Aceitar"), no = el("button", "btn", "Agora não");
    yes.type = no.type = "button";
    yes.onclick = () => answer(true);
    no.onclick = () => answer(false);
    const note = el("small", "", "O console abre o convite quando você aceita.");
    acts.append(yes, no);
    box.append(head, acts, note);
    requestAnimationFrame(() => box.classList.add("in"));
    clearTimeout(hideT);
    hideT = setTimeout(() => hide(), 120000);
  }

  function hide() {
    if (!box) return;
    box.classList.remove("in");
    box.classList.add("out");
    cur = null;
  }

  async function answer(ok) {
    if (!cur) return;
    const c = cur;
    hide();
    try {
      await window.SBapi.post("/api/friends/answer", { fid: c.fid, ok });
      window.SB.toast(ok ? `Aceito: o console está abrindo o convite de ${c.nick}` : `${c.nick} foi avisado`);
    } catch (e) {
      window.SB.toast(`Não deu para responder: ${e.message}`);
    }
  }

  async function tick() {
    if (!window.SB || !window.SBapi || window.SB.isGuest() || !window.SB.host()) return;
    let r;
    try { r = await window.SBapi.get("/api/friends/calls"); } catch { return; }
    const calls = r.calls || [];
    if (cur && !calls.some((c) => c.fid === cur.fid)) hide();   // taken on the console, or expired
    for (const c of calls) {
      const id = `${c.fid}:${c.t}`;
      if (seen.has(id)) continue;
      seen.add(id);
      show(c);
      if (document.hidden) {   // only the PC app answers this route; elsewhere it fails quietly
        fetch("/api/notify", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: `${c.nick} quer jogar`, text: c.game || "Convite no ScreenBridge" }) }).catch(() => {});
      }
    }
  }
  setInterval(tick, 4000);
  setTimeout(tick, 1500);
})();
