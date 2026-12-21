/* ScreenBridge: on-screen controls, mode 2 "por áreas" (pad.js chooses it).
 *
 *  - Left half: no fixed stick. The analog stick appears where the left thumb
 *    lands and goes away when it lifts (it can send the left stick or the d-pad).
 *  - Right half: A B X Y are four big see-through areas around a centre, in the
 *    Nintendo places of mode 1 (A right, B bottom, X top, Y left). Each finger
 *    keeps one button; sliding the thumb into another area swaps the button.
 *  - L1 L2 / R2 R1 are wide bands along the top, Select / FN / Start small pills
 *    below the areas (they are mode 1's own buttons, moved and restyled).
 *  - "Ajustar áreas": drag the centre and the four lines to where the thumb rests
 *    (the order A B Y X never changes); a tap lights the area it would press.
 *    Saved per device (localStorage) and per way of holding it.
 *
 * Presses go through pad.js (o.press / o.stick), so players, the badge and the
 * console side are the same as in mode 1.
 */
(function () {
  "use strict";

  // The four lines are angles (degrees, screen axes: 0 = right, 90 = down).
  // a[i] is the line *before* SECTORS[i] going clockwise. By default they run from the
  // centre to the box's corners (A right, B bottom, Y left, X top); the centre is in the
  // middle, or nearer the right edge when the box is wide (iPad held upright), where the
  // thumb rests.
  const SECTORS = ["b", "y", "x", "a"];
  const GAP = 30;          // smallest area, in degrees
  const DEAD = 0.14;       // stick dead zone (as in mode 1)
  const DPAD_DEAD = 0.35;  // the d-pad output needs a clearer push
  const HOLD_R = 14;       // px: a finger this close to the centre keeps its button

  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const rad = (d) => d * Math.PI / 180;
  const deg = (r) => r * 180 / Math.PI;
  function standard(w, h) {
    w = w || 1; h = h || 1;
    const cx = Math.max(0.5, 1 - 130 / w), px = cx * w, py = h / 2;
    const c = { cx, cy: 0.5, a: [deg(Math.atan2(h - py, w - px)), deg(Math.atan2(h - py, -px)),
      deg(Math.atan2(-py, -px)) + 360, deg(Math.atan2(-py, w - px)) + 360] };
    if (valid(c)) return c;
    const t = clamp(deg(Math.atan2(h, w)), 20, 70);
    return { cx: 0.5, cy: 0.5, a: [t, 180 - t, 180 + t, 360 - t] };
  }

  function valid(c) {
    if (!c || !Array.isArray(c.a) || c.a.length !== 4 || !c.a.every(Number.isFinite)) return false;
    if (!Number.isFinite(c.cx) || !Number.isFinite(c.cy)) return false;
    for (let i = 1; i < 4; i++) if (c.a[i] - c.a[i - 1] < GAP) return false;
    return c.a[3] - c.a[0] <= 360 - GAP;
  }
  function copy(c) { return { cx: c.cx, cy: c.cy, a: c.a.slice() }; }

  // which button a point (px of the area box) falls in
  function sectorAt(c, x, y, w, h) {
    let t = deg(Math.atan2(y - c.cy * h, x - c.cx * w)) - c.a[0];
    t = ((t % 360) + 360) % 360;
    for (let i = 1; i < 4; i++) if (t < c.a[i] - c.a[0]) return SECTORS[i - 1];
    return SECTORS[3];
  }
  // where a ray from the centre leaves the box
  function rayEnd(px, py, ang, w, h) {
    const dx = Math.cos(rad(ang)), dy = Math.sin(rad(ang));
    let t = Infinity;
    if (dx > 1e-9) t = Math.min(t, (w - px) / dx); else if (dx < -1e-9) t = Math.min(t, -px / dx);
    if (dy > 1e-9) t = Math.min(t, (h - py) / dy); else if (dy < -1e-9) t = Math.min(t, -py / dy);
    return { x: px + dx * t, y: py + dy * t, len: t };
  }
  // the area of sector i as a polygon (the centre, the box's corners in between, the two line ends)
  function polygon(c, i, w, h) {
    const px = c.cx * w, py = c.cy * h;
    const a1 = c.a[i], a2 = i < 3 ? c.a[i + 1] : c.a[0] + 360;
    const pts = [[px, py]];
    const e1 = rayEnd(px, py, a1, w, h);
    pts.push([e1.x, e1.y]);
    const corners = [[w, h], [0, h], [0, 0], [w, 0]].map(([x, y]) => {
      let ang = deg(Math.atan2(y - py, x - px));
      while (ang < a1) ang += 360;
      return { x, y, ang };
    }).filter((k) => k.ang < a2).sort((p, q) => p.ang - q.ang);
    for (const k of corners) pts.push([k.x, k.y]);
    const e2 = rayEnd(px, py, a2, w, h);
    pts.push([e2.x, e2.y]);
    return pts;
  }
  function centroid(pts) {
    let A = 0, x = 0, y = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x0, y0] = pts[i], [x1, y1] = pts[(i + 1) % pts.length];
      const k = x0 * y1 - x1 * y0;
      A += k; x += (x0 + x1) * k; y += (y0 + y1) * k;
    }
    if (Math.abs(A) < 1e-6) return pts[0];
    return [x / (3 * A), y / (3 * A)];
  }
  // stick -> 8-way d-pad (same rule as mode 1's d-pad)
  function dirsOf(x, y) {
    const d = new Set();
    if (Math.hypot(x, y) < DPAD_DEAD) return d;
    const ax = Math.abs(x), ay = Math.abs(y);
    if (ax > ay * 0.45) d.add(x < 0 ? "left" : "right");
    if (ay > ax * 0.45) d.add(y < 0 ? "up" : "down");
    return d;
  }

  function create(o) {
    const { root, store } = o;
    const SVG = "http://www.w3.org/2000/svg";
    let orient = "portrait";
    const cfgs = {};               // orientation -> the areas set by hand (null: standard)
    let auto = standard(1, 1);     // the standard areas for the box's size now
    function custom() {
      if (!(orient in cfgs)) {
        const c = store.get("pad.areas." + orient, null);
        cfgs[orient] = valid(c) ? copy(c) : null;
      }
      return cfgs[orient];
    }
    function cfg() { return custom() || auto; }
    function editable() { if (!custom()) cfgs[orient] = copy(auto); return cfgs[orient]; }
    function save() { if (custom()) store.set("pad.areas." + orient, custom()); }

    // ---- elements ---------------------------------------------------------------------
    const stickZone = document.createElement("div");
    stickZone.className = "pa pa-stickzone";
    stickZone.innerHTML = `<span class="pa-hint">analógico</span><div class="pa-base hidden"><span class="knob"></span></div>`;
    const base = stickZone.querySelector(".pa-base"), knob = base.querySelector(".knob");
    const face = document.createElement("div");
    face.className = "pa pa-face";
    const svg = document.createElementNS(SVG, "svg");
    face.appendChild(svg);
    const bar = document.createElement("div");
    bar.className = "pa pa-tunebar glass";
    bar.innerHTML = `<span>Arraste o centro e as linhas até onde o polegar descansa. Toque para ver qual botão aperta.</span>
      <div class="pa-tunebtns"><button class="btn small" data-t="reset">Voltar ao padrão</button><button class="btn small primary" data-t="done">Pronto</button></div>`;
    root.append(stickZone, face, bar);

    let W = 0, H = 0;              // size of the face box (px)
    let tuning = false;
    const lit = {};                // button -> fingers on it (areas' own highlight)
    let shapes = {};               // button -> {poly, text}

    function render() {
      const c = cfg();
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.setAttribute("width", W); svg.setAttribute("height", H);
      svg.innerHTML = "";
      shapes = {};
      const fs = Math.round(clamp(Math.min(W, H) * 0.16, 18, 34));
      for (let i = 0; i < 4; i++) {
        const b = SECTORS[i];
        const pts = polygon(c, i, W, H);
        const p = document.createElementNS(SVG, "polygon");
        p.setAttribute("points", pts.map((q) => q[0].toFixed(1) + "," + q[1].toFixed(1)).join(" "));
        p.setAttribute("class", "pa-area" + (lit[b] ? " on" : ""));
        p.dataset.a = b;
        const [tx, ty] = centroid(pts);
        const t = document.createElementNS(SVG, "text");
        t.setAttribute("x", tx.toFixed(1)); t.setAttribute("y", ty.toFixed(1));
        t.setAttribute("class", "pa-letter" + (lit[b] ? " on" : ""));
        t.setAttribute("font-size", fs);
        t.textContent = b.toUpperCase();
        svg.append(p, t);
        shapes[b] = { p, t };
      }
      if (!tuning) return;
      // the lines and their handles, the centre on top
      const px = c.cx * W, py = c.cy * H;
      for (let i = 0; i < 4; i++) {
        const e = rayEnd(px, py, c.a[i], W, H);
        const l = document.createElementNS(SVG, "line");
        l.setAttribute("x1", px); l.setAttribute("y1", py); l.setAttribute("x2", e.x); l.setAttribute("y2", e.y);
        l.setAttribute("class", "pa-line");
        const hp = handlePos(i);
        const k = document.createElementNS(SVG, "circle");
        k.setAttribute("cx", hp.x); k.setAttribute("cy", hp.y); k.setAttribute("r", 11);
        k.setAttribute("class", "pa-handle");
        svg.append(l, k);
      }
      const k = document.createElementNS(SVG, "circle");
      k.setAttribute("cx", px); k.setAttribute("cy", py); k.setAttribute("r", 15);
      k.setAttribute("class", "pa-handle pa-centre");
      svg.append(k);
    }
    function handlePos(i) {
      const c = cfg(), px = c.cx * W, py = c.cy * H;
      const e = rayEnd(px, py, c.a[i], W, H);
      const d = Math.max(30, e.len * 0.7);
      return { x: px + Math.cos(rad(c.a[i])) * Math.min(d, e.len - 8), y: py + Math.sin(rad(c.a[i])) * Math.min(d, e.len - 8) };
    }
    function light(b, on) {
      lit[b] = Math.max(0, (lit[b] || 0) + (on ? 1 : -1));
      const s = shapes[b];
      if (!s) return;
      s.p.classList.toggle("on", lit[b] > 0); s.t.classList.toggle("on", lit[b] > 0);
      if (on) { s.p.classList.remove("flash"); s.p.getBoundingClientRect(); s.p.classList.add("flash"); }  // restart the glow
    }

    // ---- A B X Y: one button per finger, sliding swaps it ------------------------------
    const fingers = new Map();     // pointerId -> {b, drag}
    const count = {};              // button -> fingers holding it (sent once per button)
    function hold(b, on) {
      const n = count[b] || 0;
      count[b] = Math.max(0, n + (on ? 1 : -1));
      if (!tuning && ((on && n === 0) || (!on && n === 1))) o.press(b, on);
      light(b, on);
      if (on) o.vibrate();
    }
    function local(e) {
      const r = face.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }
    face.addEventListener("pointerdown", (e) => {
      e.preventDefault(); e.stopPropagation();
      try { face.setPointerCapture(e.pointerId); } catch { /* ok */ }
      const p = local(e);
      if (tuning) {
        const c = cfg();
        if (Math.hypot(p.x - c.cx * W, p.y - c.cy * H) < 30) { fingers.set(e.pointerId, { drag: "c" }); return; }
        for (let i = 0; i < 4; i++) {
          const hp = handlePos(i);
          if (Math.hypot(p.x - hp.x, p.y - hp.y) < 28) { fingers.set(e.pointerId, { drag: i }); return; }
        }
      }
      const b = sectorAt(cfg(), p.x, p.y, W, H);
      fingers.set(e.pointerId, { b });
      if (!tuning) o.noteLag(e.timeStamp);
      hold(b, true);
    });
    face.addEventListener("pointermove", (e) => {
      const f = fingers.get(e.pointerId);
      if (!f) return;
      const p = local(e), c = f.drag !== undefined ? editable() : cfg();
      if (f.drag === "c") {
        c.cx = clamp(p.x / W, 0.12, 0.88); c.cy = clamp(p.y / H, 0.12, 0.88);
        render(); return;
      }
      if (typeof f.drag === "number") {
        const i = f.drag;
        const prev = i > 0 ? c.a[i - 1] : c.a[3] - 360, next = i < 3 ? c.a[i + 1] : c.a[0] + 360;
        let ang = deg(Math.atan2(p.y - c.cy * H, p.x - c.cx * W));
        while (ang < prev) ang += 360;
        while (ang >= prev + 360) ang -= 360;
        // past the neighbour: stop at whichever side is nearer
        if (ang > next - GAP) ang = ang - (next - GAP) < (prev + 360 + GAP) - ang ? next - GAP : prev + GAP;
        c.a[i] = Math.max(prev + GAP, ang);
        render(); return;
      }
      if (Math.hypot(p.x - c.cx * W, p.y - c.cy * H) < HOLD_R) return;
      const b = sectorAt(c, p.x, p.y, W, H);
      if (b === f.b) return;
      hold(f.b, false); f.b = b; hold(b, true);
    });
    const faceUp = (e) => {
      const f = fingers.get(e.pointerId);
      if (!f) return;
      fingers.delete(e.pointerId);
      if (f.b) hold(f.b, false);
      else save();
    };
    face.addEventListener("pointerup", faceUp);
    face.addEventListener("pointercancel", faceUp);
    face.addEventListener("contextmenu", (e) => e.preventDefault());

    // ---- the stick that appears under the thumb ----------------------------------------
    let sPid = null, sx = 0, sy = 0, R = 60, dirs = new Set();
    function out(x, y) {
      if (tuning) return;
      if (o.stickMode() === "dpad") {
        const next = dirsOf(x, y);
        for (const k of dirs) if (!next.has(k)) o.press(k, false);
        for (const k of next) if (!dirs.has(k)) { o.press(k, true); o.vibrate(); }
        dirs = next;
      } else if (Math.hypot(x, y) < DEAD) o.stick(0, 0); else o.stick(x, y);
    }
    function stickAt(e) {
      const r = stickZone.getBoundingClientRect();
      let dx = (e.clientX - r.left - sx) / R, dy = (e.clientY - r.top - sy) / R;
      const len = Math.hypot(dx, dy);
      if (len > 1) { dx /= len; dy /= len; }
      knob.style.transform = `translate(${dx * R * 0.62}px, ${dy * R * 0.62}px)`;
      out(dx, dy);
    }
    stickZone.addEventListener("pointerdown", (e) => {
      e.preventDefault(); e.stopPropagation();
      if (sPid !== null) return;
      sPid = e.pointerId;
      try { stickZone.setPointerCapture(sPid); } catch { /* ok */ }
      const r = stickZone.getBoundingClientRect();
      R = clamp(Math.min(r.width, r.height) * 0.3, 40, 72);
      // centred on the thumb, even at the edge (the ring may then reach past the half):
      // where the thumb lands is always "stick in the middle"
      sx = e.clientX - r.left; sy = e.clientY - r.top;
      put(base, sx, sy, R * 2, R * 2);
      base.classList.remove("hidden"); stickZone.classList.add("on");
      if (!tuning) o.noteLag(e.timeStamp);
      o.vibrate();
      stickAt(e);
    });
    stickZone.addEventListener("pointermove", (e) => { if (e.pointerId === sPid) stickAt(e); });
    const stickUp = (e) => {
      if (e.pointerId !== sPid) return;
      sPid = null;
      knob.style.transform = "";
      base.classList.add("hidden"); stickZone.classList.remove("on");
      out(0, 0);
    };
    stickZone.addEventListener("pointerup", stickUp);
    stickZone.addEventListener("pointercancel", stickUp);
    stickZone.addEventListener("contextmenu", (e) => e.preventDefault());

    // ---- tuning ------------------------------------------------------------------------
    bar.addEventListener("pointerdown", (e) => e.stopPropagation());
    bar.addEventListener("click", (e) => {
      const t = e.target.closest("[data-t]");
      if (!t) return;
      if (t.dataset.t === "reset") { cfgs[orient] = null; store.set("pad.areas." + orient, null); render(); }
      else tune(false);
    });
    function tune(on) {
      if (tuning === !!on) return;
      reset();
      tuning = !!on;
      root.classList.toggle("pa-tuning", tuning);
      render();
      if (o.onTune) o.onTune(tuning);
    }

    // pad.js let go of everything (it already sent the ups): forget what is held here
    function reset() {
      fingers.clear(); for (const k of Object.keys(count)) count[k] = 0;
      for (const k of Object.keys(lit)) lit[k] = 0;
      for (const s of Object.values(shapes)) { s.p.classList.remove("on"); s.t.classList.remove("on"); }
      if (sPid !== null) { sPid = null; knob.style.transform = ""; base.classList.add("hidden"); stickZone.classList.remove("on"); }
      dirs = new Set();
    }

    // ---- layout ---------------------------------------------------------------------------
    function put(el, cx, cy, w, h) {
      el.style.width = Math.round(w) + "px"; el.style.height = Math.round(h) + "px";
      el.style.left = Math.round(cx - w / 2) + "px"; el.style.top = Math.round(cy - h / 2) + "px";
    }
    function box(el, x, y, w, h) { put(el, x + w / 2, y + h / 2, w, h); }
    // g: {W, H, ins, img, rightEdge, B(name), badge}; the space is the one mode 1 uses
    function place(g) {
      const { ins, B } = g;
      const shH = 38, pillH = 28, gap = 8;
      let L, Rr;   // the two halves: {x, y, w, h}
      if (ins.left) {
        orient = "landscape";
        const S = ins.left;
        const rx = g.rightEdge - S;             // the right side's strip (before a folded menu)
        const top = 6, bot = g.H - 6;
        const pad = 6, half = (S - 2 * pad - gap) / 2;
        // shoulders: L1 outside, L2 inside · R2 inside, R1 outside (as on the console)
        box(B("l1"), pad, top, half, shH); box(B("l2"), pad + half + gap, top, half, shH);
        box(B("r2"), rx + pad, top, half, shH); box(B("r1"), rx + pad + half + gap, top, half, shH);
        const zTop = top + shH + gap, zBot = bot - pillH - gap;
        L = { x: pad, y: zTop, w: S - 2 * pad, h: zBot - zTop };
        // A B X Y take the same height as the stick's box (a phone on its side). Only a much
        // taller column (iPad on its side) keeps a reachable height, at the bottom where the
        // hands hold it, so its areas do not become thin strips the thumb cannot reach.
        const fh = Math.min(zBot - zTop, Math.max(360, (S - 2 * pad) * 2.4));
        Rr = { x: rx + pad, y: zBot - fh, w: S - 2 * pad, h: fh };
        const pillW = Math.min(S * 0.48, 78), pY = bot - pillH / 2;
        put(B("select"), S / 2, pY, pillW, pillH);
        put(B("start"), rx + S / 2 - 22, pY, pillW, pillH);
        put(B("fn"), Math.min(g.W - 24, rx + S / 2 - 22 + pillW / 2 + 24), pY, 38, pillH);
        put(g.badge, S / 2, zBot - 16, 52, 24);
      } else {
        orient = "portrait";
        const T = Math.min(g.H - ins.bottom, g.img.y + g.img.h) + 8, bot = g.H - 8;
        const pad = 8, mid = g.W / 2;
        const shW = (mid - pad - gap / 2 - gap) / 2;
        box(B("l1"), pad, T, shW, shH); box(B("l2"), pad + shW + gap, T, shW, shH);
        box(B("r2"), mid + gap / 2, T, shW, shH); box(B("r1"), mid + gap / 2 + shW + gap, T, shW, shH);
        const zTop = T + shH + gap, zBot = bot - pillH - gap;
        L = { x: pad, y: zTop, w: mid - pad - gap / 2, h: zBot - zTop };
        Rr = { x: mid + gap / 2, y: zTop, w: mid - pad - gap / 2, h: zBot - zTop };
        const pillW = Math.min(g.W * 0.2, 80), pY = bot - pillH / 2;
        put(B("select"), mid - pillW * 0.8, pY, pillW, pillH);
        put(B("fn"), mid, pY, 40, pillH);
        put(B("start"), mid + pillW * 0.8, pY, pillW, pillH);
        put(g.badge, mid, T + shH / 2, 52, 26);
      }
      box(stickZone, L.x, L.y, L.w, Math.max(40, L.h));
      box(face, Rr.x, Rr.y, Rr.w, Math.max(40, Rr.h));
      const nw = Math.round(Rr.w), nh = Math.round(Math.max(40, Rr.h));
      if (nw !== W || nh !== H || !svg.firstChild) { W = nw; H = nh; auto = standard(W, H); render(); }
    }
    // switching orientation shows that orientation's own areas
    let lastOrient = null;
    function placeAll(g) {
      place(g);
      if (orient !== lastOrient) { lastOrient = orient; render(); }
    }

    return {
      place: placeAll, reset, tune,
      get tuning() { return tuning; },
      // for tests and the settings' hint
      sectorAt: (x, y) => sectorAt(cfg(), x, y, W, H),
    };
  }

  window.SBPadAreas = { create, standard, sectorAt, polygon, valid };
})();
