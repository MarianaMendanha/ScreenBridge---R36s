/* ScreenBridge: the console's buttons from this device.
 *
 *  - On-screen pad (touch screens; on the PC too if wanted): d-pad, A B X Y,
 *    L1 L2 R2 R1 (as on the console), Select, Start, FN and a virtual analog stick. It lives in
 *    space taken away from the picture (beside it when the screen is wide,
 *    under it when it is tall), never on top of it.
 *    Mode 2 "por áreas" (pad-areas.js): a stick that appears under the left
 *    thumb and A B X Y as big areas on the right; chosen in Controles.
 *  - Keyboard: arrows for the d-pad and RetroArch's usual keys, every one of
 *    them can be changed.
 *  - A controller connected to the PC/iPad (USB, Bluetooth, wireless):
 *    Gamepad API, standard mapping, buttons by their place.
 *
 * Everything becomes {t:"input", kind:"pad", ...}: the console presses its own
 * buttons (server: input/merge.py), so the menu and every game see them.
 *
 * Local multiplayer: each source (on-screen pad, keyboard, every controller)
 * plays as one player. Player 1 is the console's own pad; players 2..4 are
 * extra pads the console creates (server: input/devices.py VirtualPad), and
 * the game sees them as more controllers. Messages then carry "player".
 */
(function () {
  "use strict";

  const BUTTONS = ["up", "down", "left", "right", "a", "b", "x", "y", "l1", "r1", "l2", "r2", "select", "start", "fn"];
  const STICK_KEYS = ["ls_up", "ls_down", "ls_left", "ls_right"];
  const LABELS = {
    up: "Cima", down: "Baixo", left: "Esquerda", right: "Direita", a: "A", b: "B", x: "X", y: "Y",
    l1: "L1", r1: "R1", l2: "L2", r2: "R2", select: "Select", start: "Start", fn: "FN",
    ls_up: "Analógico ↑", ls_down: "Analógico ↓", ls_left: "Analógico ←", ls_right: "Analógico →",
    chat: "Abrir o chat",
  };
  // RetroArch's default keyboard layout (what most players already know).
  const DEFAULT_KEYS = {
    ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right",
    KeyX: "a", KeyZ: "b", KeyS: "x", KeyA: "y", KeyQ: "l1", KeyW: "r1", Digit1: "l2", Digit2: "r2",
    Enter: "start", ShiftRight: "select", Backspace: "fn",
    KeyC: "chat",   // not a console button: opens the chat and the keyboard types there
  };
  // Gamepad API "standard" mapping -> console button, by place (bottom = B on the R36S).
  const GP_BUTTONS = ["b", "a", "y", "x", "l1", "r1", "l2", "r2", "select", "start", "l3", "r3",
    "up", "down", "left", "right", "fn"];
  const DEAD = 0.14;

  function keyName(code) {
    if (!code) return "—";
    const named = { ArrowUp: "↑", ArrowDown: "↓", ArrowLeft: "←", ArrowRight: "→", Enter: "Enter", Space: "Espaço",
      ShiftRight: "Shift dir.", ShiftLeft: "Shift esq.", ControlLeft: "Ctrl esq.", ControlRight: "Ctrl dir.",
      AltLeft: "Alt esq.", AltRight: "Alt dir.", Backspace: "Backspace", Tab: "Tab", Escape: "Esc" };
    if (named[code]) return named[code];
    if (/^Key[A-Z]$/.test(code)) return code.slice(3);
    if (/^Digit\d$/.test(code)) return code.slice(5);
    if (/^Numpad/.test(code)) return "Num " + code.slice(6);
    return code;
  }

  // Keys saved before the chat shortcut existed: give it C, if C is still free.
  function withChat(keys) {
    if (!Object.values(keys).includes("chat") && !keys.KeyC) keys.KeyC = "chat";
    return keys;
  }

  function create(o) {
    const { stage, store } = o;
    const coarse = window.matchMedia ? matchMedia("(pointer: coarse)").matches : ("ontouchstart" in window);
    const prefs = {
      show: store.get("pad.show", "auto"),           // auto (touch screens) | on | off
      stick: store.get("pad.stick", true),
      mode: store.get("pad.mode", "buttons"),        // buttons (mode 1) | areas (mode 2, pad-areas.js)
      areaStick: store.get("pad.areaStick", "stick"),  // mode 2's left thumb: stick | dpad
      kbd: store.get("pad.kbd", true),
      gp: store.get("pad.gp", true),
      keys: withChat(Object.assign({}, store.get("pad.keys", DEFAULT_KEYS))),
      // player of each source: 1..4, 0 = sends nothing; controllers by name (see gpKey)
      players: Object.assign({ screen: 1, key: 1, gp: {} }, store.get("pad.players", {})),
    };
    let supported = false;      // the console can press its buttons ("pad" in input modes)
    let maxPlayers = 1;         // > 1: the console has extra players ("players" in input modes)
    let playersState = null;    // last {t:"players"} from the console: who plays each player
    const held = new Set();     // "player:button" this device holds down (all sources)
    const sources = {};         // "player:button" -> Set of sources holding it (screen, key, gp:…)
    const sticks = {};          // player -> {left, right}
    const lagSamples = [];      // ms from the browser seeing a press to sending it (latency test)

    // ---- players ---------------------------------------------------------------------
    function playerOf(src) {
      if (maxPlayers <= 1) return 1;
      const v = src.startsWith("gp:") ? prefs.players.gp[src.slice(3)] : prefs.players[src];
      const n = v === undefined ? 1 : +v;
      return n >= 0 && n <= maxPlayers ? n : 1;
    }
    function stickOf(p, name) {
      const all = sticks[p] || (sticks[p] = {});
      return all[name] || (all[name] = { x: 0, y: 0, from: null, timer: null, pending: null, last: 0 });
    }
    function padMsg(m, p) { return maxPlayers > 1 && p !== 1 ? { ...m, player: p } : m; }
    function noteLag(t) {
      const v = performance.now() - t;
      if (t > 0 && v >= 0 && v < 1000) { lagSamples.push(v); if (lagSamples.length > 300) lagSamples.shift(); }
    }

    // ---- sending -------------------------------------------------------------------
    function press(btn, src, down) {
      const p = playerOf(src);
      if (!p) return;
      pressAs(p, btn, src, down);
    }
    function pressAs(p, btn, src, down) {
      const k = p + ":" + btn;
      const s = sources[k] || (sources[k] = new Set());
      const was = s.size > 0;
      if (down) s.add(src); else s.delete(src);
      const now = s.size > 0;
      if (now === was) return;
      if (now) held.add(k); else held.delete(k);
      if (o.allowed()) o.send(padMsg({ kind: "pad", button: btn, action: now ? "down" : "up" }, p));
      if (p !== playerOf("screen")) return;
      const el = root.querySelector(`[data-b="${btn}"]`);
      if (el) el.classList.toggle("on", now);
      if (btn === "up" || btn === "down" || btn === "left" || btn === "right") paintDpad();
    }
    function stick(name, x, y, src) {
      const p = playerOf(src);
      if (p) stickAs(p, name, x, y, src);
    }
    function stickAs(p, name, x, y, src) {
      const st = stickOf(p, name);
      if (src !== st.from && st.from && (st.x || st.y) && !(x || y)) return; // another source owns it
      x = Math.max(-1, Math.min(1, x)); y = Math.max(-1, Math.min(1, y));
      if (!(x || y) && !(st.x || st.y)) return;  // already at rest
      st.from = (x || y) ? src : null;
      if (Math.abs(x - st.x) < 0.02 && Math.abs(y - st.y) < 0.02 && (x || y)) return;
      st.x = x; st.y = y;
      const m = padMsg({ kind: "pad", stick: name, x: Math.round(x * 1000) / 1000, y: Math.round(y * 1000) / 1000 }, p);
      const now = performance.now();
      if (!(x || y) || now - st.last > 16) {
        clearTimeout(st.timer); st.timer = null; st.last = now;
        if (o.allowed()) o.send(m);
      } else {
        st.pending = m;
        if (!st.timer) st.timer = setTimeout(() => { st.timer = null; st.last = performance.now(); if (o.allowed()) o.send(st.pending); }, 16);
      }
    }
    function releaseAll() {
      for (const k of [...held]) {
        const i = k.indexOf(":");
        sources[k] = new Set(["x"]);
        pressAs(+k.slice(0, i), k.slice(i + 1), "x", false);
      }
      for (const p of Object.keys(sticks)) {
        for (const n of ["left", "right"]) {
          const st = stickOf(+p, n);
          if (st.x || st.y) { st.from = null; stickAs(+p, n, 0, 0, "all"); }
        }
      }
      keyStick.clear();
      for (const k of stickEls) k.reset();
      if (areas) areas.reset();
    }
    // One source lets go of everything (it is changing player, or went away).
    function releaseSource(src) {
      for (const k of [...held]) {
        if (!sources[k] || !sources[k].has(src)) continue;
        const i = k.indexOf(":");
        pressAs(+k.slice(0, i), k.slice(i + 1), src, false);
      }
      for (const p of Object.keys(sticks)) {
        for (const n of ["left", "right"]) if (stickOf(+p, n).from === src) stickAs(+p, n, 0, 0, src);
      }
      if (src === "key") keyStick.clear();
      if (src === "screen") { for (const k of stickEls) k.reset(); if (areas) areas.reset(); }
    }

    // ---- on-screen pad ------------------------------------------------------------------
    const root = document.createElement("div");
    root.id = "pad";
    root.className = "pad hidden";
    root.innerHTML = `
      <div class="pad-dpad" data-c="dpad"><i data-d="up"></i><i data-d="right"></i><i data-d="down"></i><i data-d="left"></i><b></b></div>
      <div class="pad-stick" data-s="left"><span class="knob"></span></div>
      <div class="pad-stick" data-s="right"><span class="knob"></span></div>
      <div class="pad-face" data-c="face">
        <button data-b="x" class="pb face">X</button><button data-b="a" class="pb face">A</button>
        <button data-b="b" class="pb face">B</button><button data-b="y" class="pb face">Y</button>
      </div>
      <button data-b="l1" class="pb shoulder">L1</button><button data-b="l2" class="pb shoulder">L2</button>
      <button data-b="r2" class="pb shoulder">R2</button><button data-b="r1" class="pb shoulder">R1</button>
      <button data-b="select" class="pb pill">Select</button><button data-b="fn" class="pb pill small">FN</button>
      <button data-b="start" class="pb pill">Start</button>
      <span class="pad-badge hidden"></span>`;
    stage.appendChild(root);
    const $q = (s) => root.querySelector(s);

    function vibrate() { try { if (navigator.vibrate) navigator.vibrate(8); } catch { /* optional */ } }
    function ripple(el) {
      const r = document.createElement("span");
      r.className = "ripple";
      el.appendChild(r);
      setTimeout(() => r.remove(), 450);
    }

    // buttons: each finger keeps its own button; sliding off releases it
    for (const el of root.querySelectorAll("button.pb")) {
      const b = el.dataset.b;
      let pid = null;
      el.addEventListener("pointerdown", (e) => {
        e.preventDefault(); e.stopPropagation();
        if (pid !== null) return;
        pid = e.pointerId;
        try { el.setPointerCapture(pid); } catch { /* ok */ }
        noteLag(e.timeStamp); press(b, "screen", true); ripple(el); vibrate();
      });
      const up = (e) => { if (e.pointerId !== pid) return; pid = null; press(b, "screen", false); };
      el.addEventListener("pointerup", up);
      el.addEventListener("pointercancel", up);
      el.addEventListener("contextmenu", (e) => e.preventDefault());
    }

    // d-pad: one surface, 8 directions, the finger can roll between them
    const dpad = $q(".pad-dpad");
    let dpadPid = null, dpadDirs = new Set();
    function dpadAt(e) {
      const r = dpad.getBoundingClientRect();
      const dx = (e.clientX - r.left) / r.width - 0.5, dy = (e.clientY - r.top) / r.height - 0.5;
      const d = new Set();
      if (Math.hypot(dx, dy) < 0.1) return d;      // centre: nothing
      const ax = Math.abs(dx), ay = Math.abs(dy);
      if (ax > ay * 0.45) d.add(dx < 0 ? "left" : "right");
      if (ay > ax * 0.45) d.add(dy < 0 ? "up" : "down");
      return d;
    }
    function dpadSet(next) {
      for (const k of dpadDirs) if (!next.has(k)) press(k, "screen", false);
      for (const k of next) if (!dpadDirs.has(k)) { press(k, "screen", true); vibrate(); }
      dpadDirs = next;
    }
    function paintDpad() {
      const p = playerOf("screen");
      for (const i of dpad.querySelectorAll("i")) i.classList.toggle("on", held.has(p + ":" + i.dataset.d));
    }
    dpad.addEventListener("pointerdown", (e) => {
      e.preventDefault(); e.stopPropagation();
      if (dpadPid !== null) return;
      dpadPid = e.pointerId;
      try { dpad.setPointerCapture(dpadPid); } catch { /* ok */ }
      noteLag(e.timeStamp); dpadSet(dpadAt(e)); ripple(dpad);
    });
    dpad.addEventListener("pointermove", (e) => { if (e.pointerId === dpadPid) dpadSet(dpadAt(e)); });
    const dpadUp = (e) => { if (e.pointerId !== dpadPid) return; dpadPid = null; dpadSet(new Set()); };
    dpad.addEventListener("pointerup", dpadUp);
    dpad.addEventListener("pointercancel", dpadUp);

    // analog sticks: drag the knob; letting go springs it back to the middle
    function makeStick(el) {
      const name = el.dataset.s, knob = el.querySelector(".knob");
      let pid = null;
      const at = (e) => {
        const r = el.getBoundingClientRect();
        const rad = r.width / 2;
        let dx = (e.clientX - r.left - rad) / rad, dy = (e.clientY - r.top - rad) / rad;
        const len = Math.hypot(dx, dy);
        if (len > 1) { dx /= len; dy /= len; }
        knob.style.transform = `translate(${dx * rad * 0.62}px, ${dy * rad * 0.62}px)`;
        if (Math.hypot(dx, dy) < DEAD) stick(name, 0, 0, "screen"); else stick(name, dx, dy, "screen");
      };
      const reset = () => { knob.style.transform = ""; el.classList.remove("on"); };
      el.addEventListener("pointerdown", (e) => {
        e.preventDefault(); e.stopPropagation();
        if (pid !== null) return;
        pid = e.pointerId;
        try { el.setPointerCapture(pid); } catch { /* ok */ }
        el.classList.add("on"); vibrate();
        at(e);
      });
      el.addEventListener("pointermove", (e) => { if (e.pointerId === pid) at(e); });
      const end = (e) => { if (e.pointerId !== pid) return; pid = null; reset(); stick(name, 0, 0, "screen"); };
      el.addEventListener("pointerup", end);
      el.addEventListener("pointercancel", end);
      return { el, reset };
    }
    const stickEls = [...root.querySelectorAll(".pad-stick")].map(makeStick);
    const stickL = $q('.pad-stick[data-s="left"]'), stickR = $q('.pad-stick[data-s="right"]');
    root.addEventListener("pointerdown", (e) => { if (e.target === root) e.preventDefault(); });

    // mode 2 "por áreas": its own file; it presses through the same press()/stick()
    const areas = window.SBPadAreas ? window.SBPadAreas.create({
      root, store, noteLag, vibrate,
      press: (b, down) => press(b, "screen", down),
      stick: (x, y) => stick("left", x, y, "screen"),
      stickMode: () => prefs.areaStick,
    }) : null;
    const areasOn = () => !!areas && prefs.mode === "areas";

    // ---- where it goes ----------------------------------------------------------------
    // a phone always shows the on-screen pad (no button to hide it; a saved "off" is ignored)
    const phone = ((coarse || navigator.maxTouchPoints > 0) && Math.min(screen.width, screen.height) < 600) ||
      /iPhone|iPod|Android.+Mobile/.test(navigator.userAgent);
    function shown() { return supported && (phone || prefs.show === "on" || (prefs.show === "auto" && coarse)); }
    // Space the picture gives up for the pad (px of the stage), {left, right, bottom}.
    function insets(st) {
      if (!shown() || o.adjusting()) return { left: 0, right: 0, bottom: 0 };
      if (st.width >= st.height) {
        const side = Math.round(Math.max(118, Math.min(230, st.width * 0.2, st.height * 0.48)));
        return { left: side, right: side + menuReserve(st), bottom: 0 };
      }
      return { left: 0, right: 0, bottom: Math.round(Math.max(210, Math.min(380, st.height * 0.42, st.width * 0.95))) };
    }
    // Sideways phone: the menu is a column at the right edge (style.css "phone-land");
    // the pad's right side moves in so the menu never covers R1, A or the right stick.
    function menuReserve(st) {
      if (!document.body.classList.contains("phone-land")) return 0;
      const bar = document.getElementById("bar");
      if (!bar || st.right == null) return 0;
      const r = bar.getBoundingClientRect();
      return r.width ? Math.max(0, Math.round(st.right - r.left + 6)) : 0;
    }
    let safeProbe = null;
    function safeOverlap() {
      if (!safeProbe) {
        safeProbe = document.createElement("div");
        safeProbe.style.cssText = "position:fixed;left:0;bottom:0;width:1px;height:env(safe-area-inset-bottom,0px);visibility:hidden;pointer-events:none";
        document.body.appendChild(safeProbe);
      }
      const safe = safeProbe.offsetHeight || 0;
      const host = root.parentElement;
      if (!safe || !host) return 0;
      const bottom = host.getBoundingClientRect().bottom;
      return Math.max(0, Math.round(bottom - ((window.SBAppHeight || window.innerHeight) - safe)));
    }
    function put(el, cx, cy, w, h) {
      el.style.width = Math.round(w) + "px"; el.style.height = Math.round(h) + "px";
      el.style.left = Math.round(cx - w / 2) + "px"; el.style.top = Math.round(cy - h / 2) + "px";
    }
    // img: where the picture is on the stage ({x, y, w, h}); the pad lines up with it.
    function place(st, img) {
      const vis = shown() && !o.adjusting();
      root.classList.toggle("hidden", !vis);
      if (!vis) return;
      root.classList.toggle("disabled", !o.allowed());
      root.classList.toggle("mode-areas", areasOn());
      if (!areasOn() && areas && areas.tuning) areas.tune(false);
      for (const el of [stickL, stickR]) el.style.display = prefs.stick ? "" : "none";
      const ins = insets(st);
      const W = st.width;
      // never under the iPhone's home bar: the stage may reach into the bottom safe area
      // (home-screen app); keep every button above it
      const H = st.height - safeOverlap();
      img = img || { x: ins.left, y: 0, w: W - ins.left - ins.right, h: H - ins.bottom };
      const B = (n) => $q(`[data-b="${n}"]`);
      const face = $q(".pad-face");
      const badge = $q(".pad-badge");
      if (areasOn()) {
        areas.place({ W, H, ins, img, B, badge, rightEdge: W - (ins.right - ins.left) });
        return;
      }
      if (ins.left) {
        // R36H: screen in the middle; d-pad over the left stick, A B X Y over the
        // right one, shoulders at the top corners, Select / Start under the sticks.
        const S = ins.left;
        const top = Math.max(8, img.y), bot = Math.min(H - 8, img.y + img.h), span = bot - top;
        const u = Math.max(84, Math.min(S * 0.82, span * (prefs.stick ? 0.4 : 0.5)));
        const su = Math.min(u * 0.74, S * 0.62);
        const shH = 32, shW = Math.min(S * 0.42, 72);
        const pillH = 28, pillW = Math.min(S * 0.48, 78);
        // vertical rhythm: shoulders, d-pad, stick, pills; spread over the picture's height
        const need = shH + 10 + u + (prefs.stick ? 12 + su : 0) + 12 + pillH;
        const y0 = top + Math.max(0, (span - need) / 2);
        let shY = Math.max(shH / 2 + 4, y0 + shH / 2);
        let dY = shY + shH / 2 + 10 + u / 2;
        let sY = dY + u / 2 + 12 + su / 2;
        const pY = Math.min(H - pillH / 2 - 6, (prefs.stick ? sY + su / 2 : dY + u / 2) + 12 + pillH / 2);
        if (prefs.stick) {
          // Select / Start stay; the stick sits right above the d-pad here, so what is
          // above the pills moves up together into the free space at the top
          const lift = Math.max(0, Math.min(16, shY - shH / 2 - top));
          shY -= lift; dY -= lift; sY -= lift;
        }
        // the right-hand buttons end before the folded menu's column (sideways phone)
        const lx = S * 0.5, rx = W - (ins.right - S) - S * 0.5;
        // as on the console: L1 L2 · R2 R1 (L1 and R1 on the outside)
        put(B("l1"), lx - shW * 0.55, shY, shW, shH); put(B("l2"), lx + shW * 0.55, shY, shW, shH);
        put(B("r2"), rx - shW * 0.55, shY, shW, shH); put(B("r1"), rx + shW * 0.55, shY, shW, shH);
        put(dpad, lx, dY, u, u);
        put(face, rx, dY, u, u);
        put(stickL, lx + S * 0.06, sY, su, su);       // a little toward the screen, where the thumb rests
        put(stickR, rx - S * 0.06, sY, su, su);
        put(B("select"), lx, pY, pillW, pillH);
        put(B("start"), rx - 22, pY, pillW, pillH);
        put(B("fn"), Math.min(W - 24, rx + pillW / 2 + 4), pY, 38, pillH);
        put(badge, lx, Math.min(H - 14, pY + pillH / 2 + 18), 52, 24);
      } else {
        // R36S: screen on top; under it L1 L2 · R2 R1, then d-pad and A B X Y side
        // by side, both sticks below them, Select / FN / Start along the bottom.
        const T = Math.min(H - ins.bottom, img.y + img.h) + 8, Bh = H - T;
        const shH = 32, shW = Math.min(W * 0.17, 72), pillH = 28, pillW = Math.min(W * 0.2, 80);
        const room = Bh - (shH + 12) - (pillH + 14);
        let u = Math.min(W * 0.34, room / (prefs.stick ? 1.72 : 1.05));
        u = Math.max(80, u);
        const su = Math.min(u * 0.66, W * 0.24);
        // Home Screen app held upright: the whole block (shoulders to Select / Start) sits in
        // the middle of the space under the picture instead of right under it
        const pwaUp = document.body.classList.contains("pwa") && document.body.classList.contains("phone");
        const usedAll = shH + 12 + u + (prefs.stick ? 10 + su : 0) + 14 + pillH;
        const shift = pwaUp ? Math.max(0, Math.round((Bh - usedAll - 8) / 2) - 18) : 0;
        const shY = T + shift + shH / 2;
        const used = shH + 12 + u + (prefs.stick ? 10 + su : 0) + 14 + pillH;
        const extra = Math.max(0, Math.min((Bh - used - shift) / 2, 18));   // little gap under the shoulders
        const dY = shY + shH / 2 + 12 + extra + u / 2;
        let sY = dY + u / 2 + 10 + su / 2;
        const pY = Math.min(H - pillH / 2 - 8, (prefs.stick ? sY + su / 2 : dY + u / 2) + 14 + pillH / 2);
        // Select / Start stay; the sticks go up between the d-pad and A B X Y (round
        // sticks miss the d-pad's down arm), leaving a clear gap above the pills
        sY -= Math.min(16, su * 0.2);
        put(B("l1"), W * 0.1, shY, shW, shH); put(B("l2"), W * 0.1 + shW + 8, shY, shW, shH);
        put(B("r2"), W * 0.9 - shW - 8, shY, shW, shH); put(B("r1"), W * 0.9, shY, shW, shH);
        put(dpad, W * 0.23, dY, u, u);
        put(face, W * 0.77, dY, u, u);
        put(stickL, W * 0.36, sY, su, su);
        put(stickR, W * 0.64, sY, su, su);
        put(B("select"), W * 0.5 - pillW * 0.8, pY, pillW, pillH);
        put(B("fn"), W * 0.5, pY, 40, pillH);
        put(B("start"), W * 0.5 + pillW * 0.8, pY, pillW, pillH);
        put(badge, W * 0.5, shY, 52, 26);   // between L2 and R2
      }
    }

    // ---- keyboard ------------------------------------------------------------------------
    let capture = null;   // settings row waiting for a key
    const keyStick = new Set();
    function key(e, down) {
      if (capture) {
        if (!down) return true;
        e.preventDefault();
        const action = capture.action;
        if (e.code !== "Escape") {
          for (const k of Object.keys(prefs.keys)) if (prefs.keys[k] === action || k === e.code) delete prefs.keys[k];
          prefs.keys[e.code] = action;
          store.set("pad.keys", prefs.keys);
        }
        capture = null;
        renderKeys();
        return true;
      }
      if (!prefs.kbd || !supported) return false;
      const action = prefs.keys[e.code];
      if (!action || action === "chat") return false;
      e.preventDefault();
      if (e.repeat) return true;
      if (down) noteLag(e.timeStamp);
      if (STICK_KEYS.includes(action)) {
        (down ? keyStick.add(action) : keyStick.delete(action));
        const x = (keyStick.has("ls_right") ? 1 : 0) - (keyStick.has("ls_left") ? 1 : 0);
        const y = (keyStick.has("ls_down") ? 1 : 0) - (keyStick.has("ls_up") ? 1 : 0);
        const n = x && y ? Math.SQRT1_2 : 1;
        stick("left", x * n, y * n, "key");
      } else press(action, "key", down);
      return true;
    }
    window.addEventListener("blur", releaseAll);

    // ---- external controller (Gamepad API) ----------------------------------------------
    // Each controller is its own source ("gp:<name>#<n>"), so two controllers on one PC
    // can be two players. On the same player they share the buttons; a stick follows
    // whoever moved it first.
    let gpRaf = 0, gpTimer = 0;
    const gpPrev = {};           // source -> {button: true}
    const gpByIndex = {};        // Gamepad.index -> source (for the disconnect event)
    const GP_PRESS = [...BUTTONS, "l3", "r3"];  // stick clicks: the R36S has them too
    function gpName(g) { return g.id.replace(/\s*\(.*$/, "").trim() || "Controle"; }
    function connectedPads() {
      const pads = navigator.getGamepads ? [...navigator.getGamepads()].filter(Boolean) : [];
      const seen = {};
      return pads.map((g) => {
        const name = gpName(g);
        const n = seen[name] = (seen[name] || 0) + 1;
        return { g, key: n > 1 ? `${name} #${n}` : name, name: n > 1 ? `${name} (${n}º)` : name };
      });
    }
    function pollGamepads() {
      gpRaf = 0;
      if (!prefs.gp || !navigator.getGamepads) return;
      const pads = connectedPads();
      if (!pads.length) return;
      for (const { g, key } of pads) {
        const src = "gp:" + key;
        gpByIndex[g.index] = src;
        const prev = gpPrev[src] || (gpPrev[src] = {});
        const now = {};
        g.buttons.forEach((bt, i) => {
          const name = GP_BUTTONS[i];
          if (name && (bt.pressed || bt.value > 0.5)) now[name] = true;
        });
        for (const b of GP_PRESS) {
          if (!!now[b] === !!prev[b]) continue;
          if (now[b] && g.timestamp) noteLag(g.timestamp);
          press(b, src, !!now[b]); prev[b] = !!now[b];
        }
        const p = playerOf(src);
        if (!p) continue;
        const ax = g.axes[0] || 0, ay = g.axes[1] || 0, bx = g.axes[2] || 0, by = g.axes[3] || 0;
        const on = (x, y) => Math.hypot(x, y) > DEAD;
        if (on(ax, ay)) stick("left", ax, ay, src); else if (stickOf(p, "left").from === src) stick("left", 0, 0, src);
        if (on(bx, by)) stick("right", bx, by, src); else if (stickOf(p, "right").from === src) stick("right", 0, 0, src);
      }
      if (!document.hidden && !gpTimer) gpRaf = requestAnimationFrame(pollGamepads);
    }
    // Controller-only mode: the window may be in the background while you look at the
    // console's own screen, where animation frames stop. A timer keeps reading it.
    function gpBackground(on) {
      clearInterval(gpTimer); gpTimer = 0;
      if (on) gpTimer = setInterval(() => { cancelAnimationFrame(gpRaf); pollGamepads(); }, 8);
      else if (!gpRaf) gpRaf = requestAnimationFrame(pollGamepads);
    }
    function gpStatus() {
      const el = document.getElementById("pad-gp-status");
      if (!el) return;
      const pads = connectedPads();
      const who = (src) => maxPlayers > 1 ? ` (${playerLabel(playerOf(src))})` : "";
      const text = !navigator.getGamepads ? "Este navegador não lê controles." :
        pads.length ? "Conectado: " + pads.map((x) => x.name + who("gp:" + x.key)).join(", ") + "." :
          "Nenhum controle encontrado. Ligue o controle e aperte um botão.";
      el.textContent = text;
      const ctl = document.getElementById("ctl-gp-status");
      if (ctl) ctl.textContent = text;
    }
    // who a just-connected controller plays as (for the page's "controle conectado" notice)
    function gpInfo(g) {
      const x = connectedPads().find((p) => p.g.index === g.index);
      if (!x) return null;
      const p = playerOf("gp:" + x.key);
      return { name: x.name, player: p, label: p ? "P" + p : "desligado" };
    }
    window.addEventListener("gamepadconnected", (e) => {
      if (o.onGamepad && prefs.gp) o.onGamepad(true, gpInfo(e.gamepad) || { name: gpName(e.gamepad), label: "" });
      gpStatus(); renderPlayers(); announce();
      if (!gpRaf) gpRaf = requestAnimationFrame(pollGamepads);
    });
    window.addEventListener("gamepaddisconnected", (e) => {
      const src = gpByIndex[e.gamepad.index];
      if (src) { releaseSource(src); delete gpPrev[src]; delete gpByIndex[e.gamepad.index]; }
      if (o.onGamepad && prefs.gp) o.onGamepad(false, { name: gpName(e.gamepad), label: "" });
      gpStatus(); renderPlayers(); announce();
    });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && !gpRaf) gpRaf = requestAnimationFrame(pollGamepads); });

    // ---- settings ----------------------------------------------------------------------------
    function renderKeys() {
      const list = document.getElementById("pad-keys");
      if (!list) return;
      const byAction = {};
      for (const [k, a] of Object.entries(prefs.keys)) byAction[a] = k;
      list.innerHTML = "";
      for (const action of [...BUTTONS, ...STICK_KEYS, "chat"]) {
        const row = document.createElement("div");
        row.className = "keyrow";
        const waiting = capture && capture.action === action;
        row.innerHTML = `<span>${LABELS[action]}</span><button class="btn small keycap${waiting ? " wait" : ""}">${waiting ? "Aperte uma tecla…" : keyName(byAction[action])}</button>`;
        row.querySelector("button").addEventListener("click", (ev) => {
          ev.preventDefault();
          capture = { action };
          renderKeys();
        });
        list.appendChild(row);
      }
    }
    // ---- players (local multiplayer) -----------------------------------------------------
    function playerLabel(p) { return p ? "P" + p : "desligado"; }
    function deviceLabel() {
      const ua = navigator.userAgent || "";
      if (/iPad|Macintosh.*Mobile/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "iPad";
      if (/iPhone|Android.*Mobile|Mobile/.test(ua)) return "Celular";
      return "PC";
    }
    // Sources this page uses now, each with its name in the list.
    function activeSources() {
      const out = [];
      if (shown()) out.push({ src: "screen", name: "Botões na tela" });
      if (prefs.kbd) out.push({ src: "key", name: "Teclado" });
      if (prefs.gp) for (const x of connectedPads()) out.push({ src: "gp:" + x.key, name: x.name });
      return out;
    }
    // Tell the console which players this page plays: it creates their pads now,
    // before the game opens (the game only gets the controllers it sees at launch).
    function announce() {
      if (maxPlayers <= 1 || !o.control) return;
      const use = [...new Set(activeSources().map((x) => playerOf(x.src)).filter((p) => p > 0))];
      const parts = activeSources().filter((x) => playerOf(x.src) > 1).map((x) => x.name);
      o.control({ t: "players", use, label: deviceLabel() + (parts.length ? " · " + parts.join(", ") : "") });
    }
    function setPlayer(src, p) {
      releaseSource(src);
      if (src.startsWith("gp:")) prefs.players.gp[src.slice(3)] = p; else prefs.players[src] = p;
      store.set("pad.players", prefs.players);
      renderPlayers(); gpStatus(); paintBadge(); announce();
    }
    function paintBadge() {
      const b = root.querySelector(".pad-badge");
      const p = playerOf("screen");
      b.textContent = playerLabel(p).toUpperCase();
      b.classList.toggle("hidden", maxPlayers <= 1 || p === 1);
    }
    function renderPlayers() {
      const box = document.getElementById("pad-players");
      if (!box) return;
      box.classList.toggle("hidden", maxPlayers <= 1);
      if (maxPlayers <= 1) return;
      const list = document.getElementById("pad-players-list");
      list.innerHTML = "";
      for (const { src, name } of activeSources()) {
        const row = document.createElement("label");
        row.className = "field playerrow";
        const sel = document.createElement("select");
        for (let p = 1; p <= maxPlayers; p++) sel.add(new Option(p === 1 ? "P1 (o do console)" : "P" + p, String(p)));
        sel.add(new Option("Desligado", "0"));
        sel.value = String(playerOf(src));
        sel.addEventListener("change", () => setPlayer(src, +sel.value));
        const span = document.createElement("span");
        span.textContent = name;
        row.append(span, sel);
        list.appendChild(row);
      }
      const who = document.getElementById("pad-players-who");
      if (who) {
        const st = playersState;
        const lines = [];
        for (let p = 1; p <= maxPlayers; p++) {
          const names = st && st.who && st.who[String(p)] ? st.who[String(p)] : [];
          const pad = !st || (st.pads || []).includes(p);
          if (p === 1) lines.push("P1: console" + (names.length ? " + " + names.join(", ") : ""));
          else if (names.length || pad) lines.push(`P${p}: ` + (names.length ? names.join(", ") : "ninguém agora (o controle continua ligado no console)"));
        }
        const errs = st && st.errors ? Object.values(st.errors) : [];
        who.textContent = lines.join(" · ") + (errs.length ? " · Erro: " + errs.join("; ") : "");
      }
    }
    function setPlayers(n) {
      const was = maxPlayers;
      maxPlayers = Math.max(1, Math.min(4, +n || 1));
      if (was !== maxPlayers) releaseAll();
      renderPlayers(); paintBadge(); gpStatus(); announce();
    }
    function onPlayers(m) { playersState = m; renderPlayers(); }

    // Latency test of this page's controls: echo messages over the same connection as the
    // buttons (app.js), plus how long the browser took to hand us each press.
    function pct(a, q) { if (!a.length) return null; const s = [...a].sort((x, y) => x - y); return s[Math.min(s.length - 1, Math.floor(q * s.length))]; }
    function runLatencyTest() {
      const out = document.getElementById("pad-lat-result");
      const btn = document.getElementById("pad-lat-test");
      if (!o.latencyTest || !out) return;
      btn.disabled = true;
      out.textContent = "Medindo por 10 s… aperte alguns botões do controle que vai jogar.";
      lagSamples.length = 0;
      o.latencyTest(10000, (r) => {
        btn.disabled = false;
        if (!r || !r.rtt.length) { out.textContent = "Não foi possível medir (sem conexão com o console)."; return; }
        const net50 = pct(r.rtt, 0.5) / 2, net95 = pct(r.rtt, 0.95) / 2, netMax = Math.max(...r.rtt) / 2;
        const lag95 = pct(lagSamples, 0.95);
        const total95 = net95 + (lag95 || 0);
        const spikes = r.rtt.filter((v) => v / 2 > 80).length / r.sent;
        const lost = 1 - r.rtt.length / r.sent;
        let verdict;
        if (total95 > 35 || spikes > 0.01 || lost > 0.01) verdict = "Atraso alto: não vale a pena jogar por aqui.";
        else if (total95 > 20) verdict = "Dá para jogar, com um pouco de atraso (bom para jogos mais calmos).";
        else verdict = "Bom: o atraso é perto de 1 quadro.";
        const f = (v) => (v === null ? "–" : v.toFixed(1) + " ms");
        out.textContent = `${verdict} Rede (ida): ${f(net50)} típico, ${f(net95)} no pior 5%, ${f(netMax)} máximo` +
          `${lost > 0 ? `, ${(lost * 100).toFixed(1)}% perdidos` : ""}. Navegador: ${lagSamples.length ? f(lag95) + " no pior 5%" : "aperte botões durante o teste para medir"}.` +
          ` Total estimado: ${f(total95)}.`;
      });
    }

    function bindSettings(onChange) {
      const sel = document.getElementById("in-pad-show");
      if (sel) {
        sel.value = prefs.show;
        sel.addEventListener("change", () => { prefs.show = sel.value; store.set("pad.show", prefs.show); onChange(); });
      }
      const bind = (id, k, after) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.checked = prefs[k];
        el.addEventListener("change", () => { prefs[k] = el.checked; store.set("pad." + k, prefs[k]); if (!prefs[k]) releaseAll(); if (after) after(); onChange(); });
      };
      if (sel) sel.addEventListener("change", () => { renderPlayers(); announce(); });
      bind("in-pad-stick", "stick");
      const mode = document.getElementById("in-pad-mode");
      const modeRows = () => {
        const a = prefs.mode === "areas";
        const opts = document.getElementById("pad-areas-opts");
        if (opts) opts.classList.toggle("hidden", !a);
        const st = document.getElementById("in-pad-stick");
        if (st && st.closest("label")) st.closest("label").classList.toggle("hidden", a);
      };
      if (mode) {
        mode.value = areas && prefs.mode === "areas" ? "areas" : "buttons";
        if (!areas) mode.disabled = true;
        mode.addEventListener("change", () => {
          releaseSource("screen");
          prefs.mode = mode.value; store.set("pad.mode", prefs.mode);
          modeRows(); onChange();
        });
      }
      const aStick = document.getElementById("in-pad-areastick");
      if (aStick) {
        aStick.value = prefs.areaStick;
        aStick.addEventListener("change", () => { releaseSource("screen"); prefs.areaStick = aStick.value; store.set("pad.areaStick", prefs.areaStick); });
      }
      const tuneBtn = document.getElementById("pad-areas-tune");
      if (tuneBtn) tuneBtn.addEventListener("click", () => {
        const msg = document.getElementById("pad-areas-msg");
        if (!areasOn() || !shown()) { if (msg) msg.textContent = "Os botões na tela precisam estar aparecendo (conectado a um console)."; return; }
        if (msg) msg.textContent = "";
        const panel = document.getElementById("panel");
        if (panel) panel.classList.add("hidden");
        releaseSource("screen");
        areas.tune(true);
      });
      modeRows();
      bind("in-pad-kbd", "kbd", () => { renderPlayers(); announce(); });
      bind("in-pad-gp", "gp", () => { if (prefs.gp && !gpRaf) gpRaf = requestAnimationFrame(pollGamepads); gpStatus(); renderPlayers(); announce(); });
      const lat = document.getElementById("pad-lat-test");
      if (lat) lat.addEventListener("click", runLatencyTest);
      const reset = document.getElementById("pad-keys-reset");
      if (reset) reset.addEventListener("click", () => { prefs.keys = Object.assign({}, DEFAULT_KEYS); store.set("pad.keys", prefs.keys); capture = null; renderKeys(); });
      renderKeys();
      gpStatus();
    }

    return {
      insets, place, key, releaseAll,
      tuneAreas(on) { if (areas) areas.tune(on && areasOn()); },
      get mode() { return areasOn() ? "areas" : "buttons"; }, bindSettings, gpStatus, gpBackground, setPlayers, onPlayers, announce,
      setSupported(on) { supported = !!on; if (!on) releaseAll(); },
      get supported() { return supported; },
      get shown() { return shown(); },
      get keyboard() { return prefs.kbd && supported; },
      get capturing() { return !!capture; },
      get chatKey() { return Object.keys(prefs.keys).find((k) => prefs.keys[k] === "chat") || ""; },
      isChatKey(e) { return prefs.keys[e.code] === "chat" && !e.ctrlKey && !e.altKey && !e.metaKey; },
      toggle() {   // toolbar button: show/hide the on-screen pad on this device
        prefs.show = shown() ? "off" : "on";
        store.set("pad.show", prefs.show);
        const sel = document.getElementById("in-pad-show");
        if (sel) sel.value = prefs.show;
        if (prefs.show === "off") releaseAll();
        renderPlayers(); announce();
      },
    };
  }

  window.SBPad = { create, DEFAULT_KEYS, keyName };
})();
