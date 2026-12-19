/* The lobby of a game for several players, as the console shows it: big seats P1..Pn,
   a strip of the people watching, and the moves between them.
   Guests: ↑ (or the arrow key) takes a free seat, ↓ goes to watch.
   The owner's page: "Começar" once enough players are in (the console opens the game).
   An avatar that changes place flies there, growing or shrinking (FLIP, ~350 ms).
   "Ver o jogo" hides it; while the console's lobby is still open a pill under the bar
   ("Voltar ao lobby") brings it back in one tap. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  const COLORS = ["", "#ec4899", "#3b82f6", "#22c55e", "#eab308"];
  let box = null, back = null, hidden = false, last = null, rects = new Map();

  // the pill shows only while the console is in a lobby that this page has hidden
  function syncBack() { if (back) back.classList.toggle("hidden", !(last && hidden)); }
  function show() { hidden = false; if (last) box.classList.remove("hidden"); syncBack(); }

  function build() {
    box = document.createElement("section");
    box.id = "lobby";
    box.className = "lobby hidden";
    box.setAttribute("aria-label", "Sala de jogo");
    box.innerHTML = `
      <header><div><b class="lb-game"></b><small class="lb-sub"></small></div>
        <button type="button" class="btn small-btn lb-hide" aria-label="Esconder a sala de jogo">Ver o jogo</button></header>
      <div class="lb-seats"></div>
      <div class="lb-watch"><small class="lb-watch-label"></small><div class="lb-strip"></div></div>
      <footer>
        <button type="button" class="btn lb-up">↑ Jogar</button>
        <button type="button" class="btn lb-down">↓ Assistir</button>
        <button type="button" class="btn primary lb-start"></button>
      </footer>`;
    document.body.appendChild(box);
    back = document.createElement("button");
    back.type = "button";
    back.id = "lobby-back";
    back.className = "lobby-back hidden";
    back.innerHTML = `<span class="lb-dot" aria-hidden="true"></span>Voltar ao lobby`;
    back.addEventListener("click", show);
    document.body.appendChild(back);
    box.querySelector(".lb-hide").addEventListener("click", () => { hidden = true; box.classList.add("hidden"); syncBack(); });
    box.querySelector(".lb-up").addEventListener("click", () => window.SB.send({ t: "room_seat", play: true }));
    box.querySelector(".lb-down").addEventListener("click", () => window.SB.send({ t: "room_seat", play: false }));
    box.querySelector(".lb-start").addEventListener("click", () => window.SB.send({ t: "lobby_start" }));
    document.addEventListener("keydown", (e) => {
      if (!last || box.classList.contains("hidden") || last.owner) return;
      if (e.target && /INPUT|TEXTAREA/.test(e.target.tagName)) return;
      if (e.key === "ArrowUp") { window.SB.send({ t: "room_seat", play: true }); e.preventDefault(); }
      if (e.key === "ArrowDown") { window.SB.send({ t: "room_seat", play: false }); e.preventDefault(); }
    });
  }

  function avatarEl(p, big) {
    const el = document.createElement("span");
    el.className = "avatar lb-av" + (big ? " big" : "");
    el.dataset.id = p.id;
    if (window.SBroom && window.SBroom.paintAvatar) window.SBroom.paintAvatar(el, p.avatar, p.nick);
    else el.textContent = (p.nick || "?")[0];
    return el;
  }

  // FLIP: remember where each avatar was, put the new one there, then let it glide home
  function flip() {
    const now = new Map();
    for (const el of box.querySelectorAll(".lb-av")) {
      const r = el.getBoundingClientRect();
      now.set(el.dataset.id, r);
      const was = rects.get(el.dataset.id);
      if (!was) { el.animate([{ transform: "scale(.2)", opacity: 0 }, { transform: "none", opacity: 1 }],
        { duration: 300, easing: "cubic-bezier(.2,.8,.2,1)" }); continue; }
      const dx = was.left - r.left, dy = was.top - r.top, s = was.width / (r.width || 1);
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1 && Math.abs(s - 1) < .01) continue;
      el.animate([{ transform: `translate(${dx}px, ${dy}px) scale(${s})`, transformOrigin: "top left" },
                  { transform: "none", transformOrigin: "top left" }],
        { duration: 350, easing: "cubic-bezier(.16,1,.3,1)" });
    }
    rects = now;
  }

  function render(st) {
    if (!box) build();
    const lb = st.lobby;
    if (!lb) { box.classList.add("hidden"); last = null; hidden = false; rects = new Map(); syncBack(); return; }
    if (!last || last.lobby.game !== lb.game) hidden = false;
    last = st;
    const people = st.people || [];
    const host = people.find((p) => p.role === "host") || { id: "host", nick: "Console", avatar: {} };
    const guests = people.filter((p) => p.role === "guest");
    const seats = box.querySelector(".lb-seats"), strip = box.querySelector(".lb-strip");
    // where everyone was, before the DOM changes
    for (const el of box.querySelectorAll(".lb-av")) rects.set(el.dataset.id, el.getBoundingClientRect());
    box.querySelector(".lb-game").textContent = lb.game;
    box.querySelector(".lb-sub").textContent =
      `${(lb.system || "").toUpperCase()} · até ${lb.max} jogadores · começa com ${lb.min}`;
    seats.textContent = "";
    seats.dataset.n = lb.max;  // style.css: 3-4 seats on a phone held upright go in two rows of two
    for (let pl = 1; pl <= lb.max; pl++) {
      const who = pl === 1 ? { ...host, id: "host" } : guests.find((p) => p.player === pl);
      const card = document.createElement("div");
      card.className = "lb-seat" + (who ? "" : " free") + (who && who.id === st.me ? " me" : "");
      card.style.setProperty("--pc", COLORS[pl]);
      const tag = document.createElement("span"); tag.className = "lb-tag"; tag.textContent = "P" + pl;
      card.append(tag);
      if (who) {
        const name = document.createElement("b"); name.textContent = pl === 1 ? (who.nick || "Console") : who.nick;
        const sub = document.createElement("small"); sub.textContent = pl === 1 ? "Console" : who.id === st.me ? "Você" : "Pronto";
        card.append(avatarEl(who, true), name, sub);
      } else {
        const ph = document.createElement("span"); ph.className = "lb-free"; ph.textContent = "+";
        const sub = document.createElement("small"); sub.className = "lb-wait"; sub.textContent = "esperando";
        // the dashed outline is drawn by an SVG rect with the card's own corner radius: a CSS
        // dashed border loses its dashes on the curves (Safari draws the corners almost bare)
        const ring = document.createElementNS(SVG, "svg");
        ring.setAttribute("class", "lb-ring");
        ring.setAttribute("aria-hidden", "true");
        const rect = document.createElementNS(SVG, "rect");
        for (const [k, v] of [["width", "100%"], ["height", "100%"], ["rx", "15"], ["ry", "15"]]) rect.setAttribute(k, v);
        ring.appendChild(rect);
        card.append(ring, ph, sub);
      }
      seats.appendChild(card);
    }
    const watching = guests.filter((p) => !p.player || p.player > lb.max);
    box.querySelector(".lb-watch-label").textContent = watching.length ? `Assistindo (${watching.length})` : "Ninguém assistindo";
    strip.textContent = "";
    for (const p of watching) strip.appendChild(avatarEl(p, false));
    const mine = guests.find((p) => p.id === st.me);
    const up = box.querySelector(".lb-up"), down = box.querySelector(".lb-down"), start = box.querySelector(".lb-start");
    up.classList.toggle("hidden", !mine); down.classList.toggle("hidden", !mine);
    if (mine) { up.disabled = !!mine.player; down.disabled = !mine.player; }
    start.classList.toggle("hidden", !st.owner);
    const seated = st.seated || 1, miss = Math.max(0, lb.min - seated);
    start.disabled = miss > 0;
    start.textContent = miss ? (miss === 1 ? "Falta 1 jogador" : `Faltam ${miss} jogadores`) : `Começar com ${seated}`;
    if (!hidden) box.classList.remove("hidden");
    syncBack();
    flip();
  }

  window.SBlobby = { render, show };
})();
