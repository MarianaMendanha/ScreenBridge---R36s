/* ScreenBridge: the console's buttons from this device.
 *
 *  - On-screen pad (touch screens; on the PC too if wanted): d-pad, A B X Y,
 *    L1 L2 R1 R2, Select, Start, FN and a virtual analog stick. It lives in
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
    let stickState = { x: 0, y: 0 }, stickFrom = null;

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
    let stickTimer = null, stickPending = null, stickLast = 0;
    function stick(x, y, src) {
      if (src !== stickFrom && stickFrom && (stickState.x || stickState.y) && !(x || y)) return; // another source owns it
      stickFrom = (x || y) ? src : null;
      x = Math.max(-1, Math.min(1, x)); y = Math.max(-1, Math.min(1, y));
      if (!(x || y) && !(stickState.x || stickState.y)) return;  // already at rest
      if (Math.abs(x - stickState.x) < 0.02 && Math.abs(y - stickState.y) < 0.02 && (x || y)) return;
      stickState = { x, y };
      const m = { kind: "pad", stick: "left", x: Math.round(x * 1000) / 1000, y: Math.round(y * 1000) / 1000 };
      const now = performance.now();
      if (!(x || y) || now - stickLast > 16) {
        clearTimeout(stickTimer); stickTimer = null; stickLast = now;
        if (o.allowed()) o.send(m);
      } else {
        stickPending = m;
        if (!stickTimer) stickTimer = setTimeout(() => { stickTimer = null; stickLast = performance.now(); if (o.allowed()) o.send(stickPending); }, 16);
      }
    }
    function releaseAll() {
      for (const b of [...held]) { sources[b] = new Set(["x"]); press(b, "x", false); }
      if (stickState.x || stickState.y) { stickFrom = null; stick(0, 0, "all"); }
      keyStick.clear();
      resetStickKnob();
    }

    // ---- on-screen pad ------------------------------------------------------------------
    const root = document.createElement("div");
    root.id = "pad";
    root.className = "pad hidden";
    root.innerHTML = `
      <div class="pad-dpad" data-c="dpad"><i data-d="up"></i><i data-d="right"></i><i data-d="down"></i><i data-d="left"></i><b></b></div>
      <div class="pad-stick" data-c="stick"><span class="knob"></span></div>
      <div class="pad-face" data-c="face">
        <button data-b="x" class="pb face">X</button><button data-b="a" class="pb face">A</button>
        <button data-b="b" class="pb face">B</button><button data-b="y" class="pb face">Y</button>
      </div>
      <button data-b="l2" class="pb shoulder">L2</button><button data-b="l1" class="pb shoulder">L1</button>
      <button data-b="r1" class="pb shoulder">R1</button><button data-b="r2" class="pb shoulder">R2</button>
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

    // analog stick: drag the knob; letting go springs it back to the middle
    const stickEl = $q(".pad-stick"), knob = $q(".pad-stick .knob");
    let stickPid = null;
    function stickAt(e) {
      const r = stickEl.getBoundingClientRect();
      const rad = r.width / 2;
      let dx = (e.clientX - r.left - rad) / rad, dy = (e.clientY - r.top - rad) / rad;
      const len = Math.hypot(dx, dy);
      if (len > 1) { dx /= len; dy /= len; }
      knob.style.transform = `translate(${dx * rad * 0.62}px, ${dy * rad * 0.62}px)`;
      const live = Math.hypot(dx, dy) < DEAD ? [0, 0] : [dx, dy];
      stick(live[0], live[1], "screen");
    }
    function resetStickKnob() { knob.style.transform = ""; stickEl.classList.remove("on"); }
    stickEl.addEventListener("pointerdown", (e) => {
      e.preventDefault(); e.stopPropagation();
      if (stickPid !== null) return;
      stickPid = e.pointerId;
      try { stickEl.setPointerCapture(stickPid); } catch { /* ok */ }
      stickEl.classList.add("on"); vibrate();
      stickAt(e);
    });
    stickEl.addEventListener("pointermove", (e) => { if (e.pointerId === stickPid) stickAt(e); });
    const stickUp = (e) => { if (e.pointerId !== stickPid) return; stickPid = null; resetStickKnob(); stick(0, 0, "screen"); };
    stickEl.addEventListener("pointerup", stickUp);
    stickEl.addEventListener("pointercancel", stickUp);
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
    function place(st) {
      const vis = shown() && !o.adjusting();
      root.classList.toggle("hidden", !vis);
      if (!vis) return;
      root.classList.toggle("disabled", !o.allowed());
      stickEl.style.display = prefs.stick ? "" : "none";
      const ins = insets(st);
      const W = st.width, H = st.height;
      const sh = (el, cx, cy, w) => put(el, cx, cy, w, Math.max(30, Math.min(40, w * 0.55)));
      if (ins.left) {                                   // beside the picture
        const S = ins.left, u = Math.min(S * 0.86, H * (prefs.stick ? 0.34 : 0.42));
        const cy = H * (prefs.stick ? 0.36 : 0.48);
        const shY = Math.max(22, cy - u / 2 - 34), sw = Math.min(S * 0.42, 74);
        sh($q('[data-b="l2"]'), S * 0.27, shY, sw); sh($q('[data-b="l1"]'), S * 0.73, shY, sw);
        sh($q('[data-b="r1"]'), W - S * 0.73, shY, sw); sh($q('[data-b="r2"]'), W - S * 0.27, shY, sw);
        put(dpad, S / 2, cy, u, u);
        put($q(".pad-face"), W - S / 2, cy, u, u);
        const su = u * 0.8;
        put(stickEl, S / 2, Math.min(H - 64 - su / 2, cy + u / 2 + 14 + su / 2), su, su);
        const pw = Math.min(S * 0.5, 84), py = H - 26;
        put($q('[data-b="select"]'), S / 2, py, pw, 30);
        put($q('[data-b="start"]'), W - S / 2 - pw * 0.32, py, pw, 30);
        put($q('[data-b="fn"]'), W - S / 2 + pw * 0.62, py, 40, 30);
      } else {                                          // under the picture
        const B = ins.bottom, top = H - B;
        const u = Math.min(W * 0.32, (B - 60) * (prefs.stick ? 0.62 : 0.8));
        const cy = top + 50 + u / 2, sw = Math.min(W * 0.17, 74);
        sh($q('[data-b="l2"]'), W * 0.1, top + 22, sw); sh($q('[data-b="l1"]'), W * 0.28, top + 22, sw);
        sh($q('[data-b="r1"]'), W * 0.72, top + 22, sw); sh($q('[data-b="r2"]'), W * 0.9, top + 22, sw);
        put(dpad, W * 0.2, cy, u, u);
        put($q(".pad-face"), W * 0.8, cy, u, u);
        const su = Math.min(u * 0.78, B - (cy - top) - u / 2 - 16);
        put(stickEl, W * 0.2 + u * 0.55, Math.min(H - su / 2 - 8, cy + u / 2 + su / 2 + 4), su, su);
        const pw = Math.min(W * 0.16, 84);
        put($q('[data-b="select"]'), W * 0.5, cy - 26, pw, 30);
        put($q('[data-b="start"]'), W * 0.5, cy + 14, pw, 30);
        put($q('[data-b="fn"]'), W * 0.5, cy + 54, 44, 30);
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
        stick(x * n, y * n, "key");
      } else press(action, "key", down);
      return true;
    }
    window.addEventListener("blur", releaseAll);

    // ---- external controller (Gamepad API) ----------------------------------------------
    let gpRaf = 0;
    const gpPrev = {};
    function pollGamepads() {
      gpRaf = 0;
      if (!prefs.gp || !navigator.getGamepads) return;
      const pads = [...navigator.getGamepads()].filter(Boolean);
      if (!pads.length) return;
      const now = {};
      let sx = 0, sy = 0;
      for (const g of pads) {
        g.buttons.forEach((bt, i) => {
          const name = GP_BUTTONS[i];
          if (!name || name === "l3" || name === "r3") return;
          if (bt.pressed || bt.value > 0.5) now[name] = true;
        });
        const ax = g.axes[0] || 0, ay = g.axes[1] || 0;
        if (Math.hypot(ax, ay) > DEAD && Math.abs(ax) + Math.abs(ay) > Math.abs(sx) + Math.abs(sy)) { sx = ax; sy = ay; }
      }
      for (const b of BUTTONS) if (!!now[b] !== !!gpPrev[b]) { press(b, "gamepad", !!now[b]); gpPrev[b] = !!now[b]; }
      if (sx || sy || stickFrom === "gamepad") stick(sx, sy, "gamepad");
      if (!document.hidden) gpRaf = requestAnimationFrame(pollGamepads);
    }
    function gpStatus() {
      const el = document.getElementById("pad-gp-status");
      if (!el) return;
      const pads = navigator.getGamepads ? [...navigator.getGamepads()].filter(Boolean) : [];
      el.textContent = !navigator.getGamepads ? "Este navegador não lê controles." :
        pads.length ? "Conectado: " + pads.map((g) => g.id.replace(/\s*\(.*$/, "")).join(", ") + "." :
          "Nenhum controle encontrado. Ligue o controle e aperte um botão.";
    }
    window.addEventListener("gamepadconnected", () => { gpStatus(); if (!gpRaf) gpRaf = requestAnimationFrame(pollGamepads); });
    window.addEventListener("gamepaddisconnected", () => {
      gpStatus();
      for (const b of BUTTONS) if (gpPrev[b]) { press(b, "gamepad", false); gpPrev[b] = false; }
      if (stickFrom === "gamepad") stick(0, 0, "gamepad");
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
      insets, place, key, releaseAll, bindSettings, gpStatus,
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
