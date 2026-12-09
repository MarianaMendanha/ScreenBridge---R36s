/* ScreenBridge: the console's buttons from this device.
 *
 *  - On-screen pad (touch screens; on the PC too if wanted): d-pad, A B X Y,
 *    L1 L2 R2 R1 (as on the console), Select, Start, FN and a virtual analog stick. It lives in
 *    space taken away from the picture (beside it when the screen is wide,
 *    under it when it is tall), never on top of it.
 *  - Keyboard: arrows for the d-pad and RetroArch's usual keys, every one of
 *    them can be changed.
 *  - A controller connected to the PC/iPad (USB, Bluetooth, wireless):
 *    Gamepad API, standard mapping, buttons by their place.
 *
 * Everything becomes {t:"input", kind:"pad", ...}: the console presses its own
 * buttons (server: input/merge.py), so the menu and every game see them.
 */
(function () {
  "use strict";

  const BUTTONS = ["up", "down", "left", "right", "a", "b", "x", "y", "l1", "r1", "l2", "r2", "select", "start", "fn"];
  const STICK_KEYS = ["ls_up", "ls_down", "ls_left", "ls_right"];
  const LABELS = {
    up: "Cima", down: "Baixo", left: "Esquerda", right: "Direita", a: "A", b: "B", x: "X", y: "Y",
    l1: "L1", r1: "R1", l2: "L2", r2: "R2", select: "Select", start: "Start", fn: "FN",
    ls_up: "Analógico ↑", ls_down: "Analógico ↓", ls_left: "Analógico ←", ls_right: "Analógico →",
  };
  // RetroArch's default keyboard layout (what most players already know).
  const DEFAULT_KEYS = {
    ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right",
    KeyX: "a", KeyZ: "b", KeyS: "x", KeyA: "y", KeyQ: "l1", KeyW: "r1", Digit1: "l2", Digit2: "r2",
    Enter: "start", ShiftRight: "select", Backspace: "fn",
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

  function create(o) {
    const { stage, store } = o;
    const coarse = window.matchMedia ? matchMedia("(pointer: coarse)").matches : ("ontouchstart" in window);
    const prefs = {
      show: store.get("pad.show", "auto"),           // auto (touch screens) | on | off
      stick: store.get("pad.stick", true),
      kbd: store.get("pad.kbd", true),
      gp: store.get("pad.gp", true),
      keys: Object.assign({}, store.get("pad.keys", DEFAULT_KEYS)),
    };
    let supported = false;      // the console can press its buttons ("pad" in input modes)
    const held = new Set();     // buttons this device holds down (all sources)
    const sources = {};         // button -> Set of sources holding it (screen, key, gamepad)
    const sticks = { left: { x: 0, y: 0, from: null, timer: null, pending: null, last: 0 },
      right: { x: 0, y: 0, from: null, timer: null, pending: null, last: 0 } };

    // ---- sending -------------------------------------------------------------------
    function press(btn, src, down) {
      const s = sources[btn] || (sources[btn] = new Set());
      const was = s.size > 0;
      if (down) s.add(src); else s.delete(src);
      const now = s.size > 0;
      if (now === was) return;
      if (now) held.add(btn); else held.delete(btn);
      if (o.allowed()) o.send({ kind: "pad", button: btn, action: now ? "down" : "up" });
      const el = root.querySelector(`[data-b="${btn}"]`);
      if (el) el.classList.toggle("on", now);
      if (btn === "up" || btn === "down" || btn === "left" || btn === "right") paintDpad();
    }
    function stick(name, x, y, src) {
      const st = sticks[name];
      if (src !== st.from && st.from && (st.x || st.y) && !(x || y)) return; // another source owns it
      x = Math.max(-1, Math.min(1, x)); y = Math.max(-1, Math.min(1, y));
      if (!(x || y) && !(st.x || st.y)) return;  // already at rest
      st.from = (x || y) ? src : null;
      if (Math.abs(x - st.x) < 0.02 && Math.abs(y - st.y) < 0.02 && (x || y)) return;
      st.x = x; st.y = y;
      const m = { kind: "pad", stick: name, x: Math.round(x * 1000) / 1000, y: Math.round(y * 1000) / 1000 };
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
      for (const b of [...held]) { sources[b] = new Set(["x"]); press(b, "x", false); }
      for (const n of ["left", "right"]) if (sticks[n].x || sticks[n].y) { sticks[n].from = null; stick(n, 0, 0, "all"); }
      keyStick.clear();
      for (const k of stickEls) k.reset();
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
      <button data-b="start" class="pb pill">Start</button>`;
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
        press(b, "screen", true); ripple(el); vibrate();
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
      for (const i of dpad.querySelectorAll("i")) i.classList.toggle("on", held.has(i.dataset.d));
    }
    dpad.addEventListener("pointerdown", (e) => {
      e.preventDefault(); e.stopPropagation();
      if (dpadPid !== null) return;
      dpadPid = e.pointerId;
      try { dpad.setPointerCapture(dpadPid); } catch { /* ok */ }
      dpadSet(dpadAt(e)); ripple(dpad);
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

    // ---- where it goes ----------------------------------------------------------------
    function shown() { return supported && (prefs.show === "on" || (prefs.show === "auto" && coarse)); }
    // Space the picture gives up for the pad (px of the stage), {left, right, bottom}.
    function insets(st) {
      if (!shown() || o.adjusting()) return { left: 0, right: 0, bottom: 0 };
      if (st.width >= st.height) {
        const side = Math.round(Math.max(118, Math.min(230, st.width * 0.2, st.height * 0.48)));
        return { left: side, right: side, bottom: 0 };
      }
      return { left: 0, right: 0, bottom: Math.round(Math.max(210, Math.min(380, st.height * 0.42, st.width * 0.95))) };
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
      for (const el of [stickL, stickR]) el.style.display = prefs.stick ? "" : "none";
      const ins = insets(st);
      const W = st.width, H = st.height;
      img = img || { x: ins.left, y: 0, w: W - ins.left - ins.right, h: H - ins.bottom };
      const B = (n) => $q(`[data-b="${n}"]`);
      const face = $q(".pad-face");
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
        const lx = S * 0.5, rx = W - S * 0.5;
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
      } else {
        // R36S: screen on top; under it L1 L2 · R2 R1, then d-pad and A B X Y side
        // by side, both sticks below them, Select / FN / Start along the bottom.
        const T = Math.min(H - ins.bottom, img.y + img.h) + 8, Bh = H - T;
        const shH = 32, shW = Math.min(W * 0.17, 72), pillH = 28, pillW = Math.min(W * 0.2, 80);
        const room = Bh - (shH + 12) - (pillH + 14);
        let u = Math.min(W * 0.34, room / (prefs.stick ? 1.72 : 1.05));
        u = Math.max(80, u);
        const su = Math.min(u * 0.66, W * 0.24);
        const shY = T + shH / 2;
        const used = shH + 12 + u + (prefs.stick ? 10 + su : 0) + 14 + pillH;
        const extra = Math.max(0, Math.min((Bh - used) / 2, 80));   // centre the rest in the free space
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
      if (!action) return false;
      e.preventDefault();
      if (e.repeat) return true;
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
    let gpRaf = 0, gpTimer = 0;
    const gpPrev = {};
    const GP_PRESS = [...BUTTONS, "l3", "r3"];  // stick clicks: the R36S has them too
    function pollGamepads() {
      gpRaf = 0;
      if (!prefs.gp || !navigator.getGamepads) return;
      const pads = [...navigator.getGamepads()].filter(Boolean);
      if (!pads.length) return;
      const now = {};
      let sx = 0, sy = 0, rx = 0, ry = 0;
      for (const g of pads) {
        g.buttons.forEach((bt, i) => {
          const name = GP_BUTTONS[i];
          if (!name) return;
          if (bt.pressed || bt.value > 0.5) now[name] = true;
        });
        const ax = g.axes[0] || 0, ay = g.axes[1] || 0;
        if (Math.hypot(ax, ay) > DEAD && Math.abs(ax) + Math.abs(ay) > Math.abs(sx) + Math.abs(sy)) { sx = ax; sy = ay; }
        const bx = g.axes[2] || 0, by = g.axes[3] || 0;
        if (Math.hypot(bx, by) > DEAD && Math.abs(bx) + Math.abs(by) > Math.abs(rx) + Math.abs(ry)) { rx = bx; ry = by; }
      }
      for (const b of GP_PRESS) if (!!now[b] !== !!gpPrev[b]) { press(b, "gamepad", !!now[b]); gpPrev[b] = !!now[b]; }
      if (sx || sy || sticks.left.from === "gamepad") stick("left", sx, sy, "gamepad");
      if (rx || ry || sticks.right.from === "gamepad") stick("right", rx, ry, "gamepad");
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
      const pads = navigator.getGamepads ? [...navigator.getGamepads()].filter(Boolean) : [];
      const text = !navigator.getGamepads ? "Este navegador não lê controles." :
        pads.length ? "Conectado: " + pads.map((g) => g.id.replace(/\s*\(.*$/, "")).join(", ") + "." :
          "Nenhum controle encontrado. Ligue o controle e aperte um botão.";
      el.textContent = text;
      const ctl = document.getElementById("ctl-gp-status");
      if (ctl) ctl.textContent = text;
    }
    window.addEventListener("gamepadconnected", () => { gpStatus(); if (!gpRaf) gpRaf = requestAnimationFrame(pollGamepads); });
    window.addEventListener("gamepaddisconnected", () => {
      gpStatus();
      for (const b of GP_PRESS) if (gpPrev[b]) { press(b, "gamepad", false); gpPrev[b] = false; }
      for (const n of ["left", "right"]) if (sticks[n].from === "gamepad") stick(n, 0, 0, "gamepad");
    });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && !gpRaf) gpRaf = requestAnimationFrame(pollGamepads); });

    // ---- settings ----------------------------------------------------------------------------
    function renderKeys() {
      const list = document.getElementById("pad-keys");
      if (!list) return;
      const byAction = {};
      for (const [k, a] of Object.entries(prefs.keys)) byAction[a] = k;
      list.innerHTML = "";
      for (const action of [...BUTTONS, ...STICK_KEYS]) {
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
      bind("in-pad-stick", "stick");
      bind("in-pad-kbd", "kbd");
      bind("in-pad-gp", "gp", () => { if (prefs.gp && !gpRaf) gpRaf = requestAnimationFrame(pollGamepads); gpStatus(); });
      const reset = document.getElementById("pad-keys-reset");
      if (reset) reset.addEventListener("click", () => { prefs.keys = Object.assign({}, DEFAULT_KEYS); store.set("pad.keys", prefs.keys); capture = null; renderKeys(); });
      renderKeys();
      gpStatus();
    }

    return {
      insets, place, key, releaseAll, bindSettings, gpStatus, gpBackground,
      setSupported(on) { supported = !!on; if (!on) releaseAll(); },
      get supported() { return supported; },
      get shown() { return shown(); },
      get keyboard() { return prefs.kbd && supported; },
      get capturing() { return !!capture; },
      toggle() {   // toolbar button: show/hide the on-screen pad on this device
        prefs.show = shown() ? "off" : "on";
        store.set("pad.show", prefs.show);
        const sel = document.getElementById("in-pad-show");
        if (sel) sel.value = prefs.show;
        if (prefs.show === "off") releaseAll();
      },
    };
  }

  window.SBPad = { create, DEFAULT_KEYS, keyName };
})();
