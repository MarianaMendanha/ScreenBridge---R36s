/* ScreenBridge web client — runs on iPad Safari, desktop browsers and inside
 * the Windows desktop app (which serves this same page from a local launcher).
 *
 * Latency notes:
 *  - Every frame is an independent JPEG decoded natively by the browser
 *    (createImageBitmap, off the main thread where supported).
 *  - We draw immediately (no requestAnimationFrame wait) and then ack, which
 *    lets the server capture the next frame. Frames that decode out of order
 *    are dropped, never queued.
 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const canvas = $("screen");
  const ctx = canvas.getContext("2d", { alpha: false, desynchronized: true });
  const qs = new URLSearchParams(location.search);

  // ---- persisted preferences (per browser) -------------------------------
  const store = {
    get(k, d) { try { const v = localStorage.getItem("sb." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("sb." + k, JSON.stringify(v)); } catch { /* private mode */ } },
  };
  const prefs = {
    look: store.get("look", store.get("pixel", false) ? "pixel" : "sharp"), hud: store.get("hud", false),
    autoplay: store.get("autoplay", true), autofs: store.get("autofs", false), ambient: store.get("ambient", true),
    smooth: store.get("smooth", true), deblock: store.get("deblock", true), rtc: store.get("rtc2", false),
    appearance: store.get("appearance", "dark"), accent: store.get("accent", "ametista"), keep: store.get("keep", false),
    // false = follow the theme chosen on the console (until a theme is picked here)
    ownTheme: store.get("appearance", null) !== null || store.get("accent", null) !== null,
  };
  // Opened from the iPad home screen / installed as a PC app: no browser UI.
  const standalone = matchMedia("(display-mode: fullscreen), (display-mode: standalone)").matches || navigator.standalone === true;
  // Home-screen install (not the PC's fullscreen): the black bars belong only here.
  if (matchMedia("(display-mode: standalone)").matches || navigator.standalone === true) document.body.classList.add("pwa");
  // iPhone/iPad home-screen app: the page's height is the window's, measured (iOS's
  // 100dvh/100vh can disagree with it there).
  if (document.body.classList.contains("pwa") && (navigator.standalone === true || /iPhone|iPad/.test(navigator.userAgent))) {
    const fitApp = () => {
      const vv = window.visualViewport;
      const win = Math.round(Math.max(innerHeight, vv ? vv.height : 0));
      // iPhone, iOS 27.2 (WebKit bug 301994): with the translucent status bar the window is
      // shorter than the screen by the status bar's height and everything past it is cut, so
      // sizing the page to the screen (0.2.41) only hid the bottom buttons under the band.
      // The app now asks for the opaque black status bar (index.html): iOS puts the window
      // under it and the window's height is the real one. Follow the window.
      const px = win;
      document.documentElement.style.setProperty("--app-h", px + "px");
      window.SBAppHeight = px;
    };
    fitApp();
    addEventListener("resize", fitApp);
    addEventListener("orientationchange", () => setTimeout(fitApp, 300));
  }
  // Screen diagnosis (?diag=1, or tap the logo 5 times): the sizes iOS reports, to find
  // where a band at the edge comes from. Tap the box to close it.
  function showDiag() {
    const probe = (css) => {
      const d = document.createElement("div");
      d.style.cssText = "position:fixed;left:0;top:0;width:1px;visibility:hidden;pointer-events:none;" + css;
      document.body.appendChild(d);
      const h = d.getBoundingClientRect().height; d.remove(); return Math.round(h * 10) / 10;
    };
    // Safari 26+ freezes the "OS 18_7" in its user agent; Version/ has the real one
    const ua = navigator.userAgent, ios = /iPhone|iPad|iPod/.test(ua) && ((ua.match(/Version\/(\d+[.\d]*)/) || [])[1] || (ua.match(/OS (\d+[_\d]*)/) || [])[1]);
    const cs = (el) => getComputedStyle(el).backgroundColor;
    const vv = window.visualViewport;
    const rows = [
      ["Detectado como", window.SBDevice ? SBDevice.kind + " (" + SBDevice.why + ")" : "?"],
      ["botão dos controles", document.getElementById("btn-pad").classList.contains("hidden") ? "escondido" : "visível"],
      ["iOS", ios ? ios.replace(/_/g, ".") : "não é iOS"],
      ["app da Tela de Início", String(navigator.standalone === true || matchMedia("(display-mode: standalone)").matches)],
      ["janela (inner)", innerWidth + " × " + innerHeight],
      ["visualViewport", vv ? Math.round(vv.width) + " × " + Math.round(vv.height) + " (topo " + Math.round(vv.offsetTop) + ")" : "—"],
      ["tela (screen)", screen.width + " × " + screen.height + " @" + devicePixelRatio + "x"],
      ["altura usada (--app-h)", getComputedStyle(document.documentElement).getPropertyValue("--app-h") || "—"],
      ["safe-area topo/dir/baixo/esq", ["top", "right", "bottom", "left"].map((k) => probe("height:env(safe-area-inset-" + k + ",0px)")).join(" / ")],
      ["100vh / dvh / lvh / svh", ["vh", "dvh", "lvh", "svh"].map((u) => probe("height:100" + u)).join(" / ")],
      ["html / body (altura)", Math.round(document.documentElement.getBoundingClientRect().height) + " / " + Math.round(document.body.getBoundingClientRect().height)],
      ["cor html / body", cs(document.documentElement) + " / " + cs(document.body)],
      ["status bar meta", (document.querySelector('meta[name="apple-mobile-web-app-status-bar-style"]') || {}).content || "—"],
    ];
    let box = document.getElementById("diag-box");
    if (!box) {
      box = document.createElement("div"); box.id = "diag-box";
      box.style.cssText = "position:fixed;left:8px;right:8px;top:calc(8px + env(safe-area-inset-top));z-index:9999;background:rgba(0,0,0,.88);color:#fff;font:12px/1.45 ui-monospace,Menlo,monospace;padding:10px 12px;border-radius:12px;white-space:pre-wrap;user-select:text;-webkit-user-select:text";
      box.addEventListener("click", () => box.remove());
      document.body.appendChild(box);
    }
    box.textContent = "Diagnóstico da tela (toque para fechar)\n" + rows.map(([k, v]) => k + ": " + v).join("\n") + "\n" + ua;
  }
  if (/[?&]diag=1/.test(location.search)) setTimeout(showDiag, 600);
  {
    let taps = 0, last = 0;
    document.addEventListener("click", (e) => {
      if (!(e.target.closest && e.target.closest(".logo, .brand, #idle svg"))) return;
      const now = Date.now(); taps = now - last < 600 ? taps + 1 : 1; last = now;
      if (taps >= 5) { taps = 0; showDiag(); }
    }, true);
  }
  // A phone (touch, small screen in both directions): never the immersive "fullscreen" mode,
  // not even from the home screen. The normal bar fits (no fullscreen button there).
  // a phone: a touch screen whose short side is under 600 px (screen, not the window: an
  // iPhone held sideways has a wide window), or anything that says it is an iPhone / Android phone
  const touch = matchMedia("(pointer: coarse)").matches || navigator.maxTouchPoints > 0;
  const shortSide = Math.min(screen.width, screen.height);
  const phoneUA = /iPhone|iPod|Android.+Mobile/.test(navigator.userAgent);
  const phone = (touch && shortSide < 600) || phoneUA;
  window.SBDevice = { kind: phone ? "celular" : touch ? "tablet" : "PC",
    why: "toque: " + (touch ? "sim" : "não") + ", lado menor da tela: " + shortSide + " px" + (phoneUA ? ", diz ser celular" : "") };
  if (phone) document.body.classList.add("phone");
  // sideways phone: the bar folds into a corner button (style.css "phone-land")
  if (phone) {
    const land = matchMedia("(orientation: landscape)");
    const setLand = () => {
      document.body.classList.toggle("phone-land", land.matches);
      if (!land.matches) document.body.classList.remove("bar-open");
      setTimeout(() => window.dispatchEvent(new Event("resize")), 30);
    };
    land.addEventListener ? land.addEventListener("change", setLand) : land.addListener(setLand);
    setLand();
  }
  {
    document.addEventListener("click", (e) => {
      if (!document.body.classList.contains("phone-land")) return;
      const bar = document.getElementById("bar");
      if (e.target.closest && e.target.closest("#bar .brand")) { document.body.classList.toggle("bar-open"); return; }
      if (!bar.contains(e.target)) document.body.classList.remove("bar-open");
    }, true);
  }

  // ---- state ---------------------------------------------------------------
  let launcher = false;
  let host = qs.get("host") || "";
  let token = qs.get("token") || store.get("token", "");
  let ws = null, info = null, playing = false, wantPlay = prefs.autoplay;
  let reconnectTimer = null, backoff = 500;
  // This page's id: when it reconnects, the console drops the old link of the same page
  // (one left hanging by a pulled cable would otherwise keep being sent frames).
  const sessionId = Math.random().toString(36).slice(2) + Date.now().toString(36);
  let lastDrawn = -1, rotation = 0;
  let logW = 640, logH = 480, k = 1; // canvas = logical (rotated frame) size × k
  let drawn = 0, fpsShown = 0, lastFpsT = performance.now();
  let rtt = null, pingId = 0, pings = {};
  let stats = {};
  let wakeLock = null;
  let hasFrame = false, msg = ["Procurando o console…", ""];
  let lastImg = null; // newest drawn frame

  // ---- UI helpers ------------------------------------------------------------
  function setStatus(state, text) { $("status").dataset.state = state; $("status-text").textContent = text; }
  // A message for the user: shown on the wallpaper screen, or as a small glass
  // toast over the last image when "keep the last image" is on.
  function overlay(title, sub) {
    msg = title ? [title, sub || ""] : null;
    if (!title) $("overlay").classList.add("hidden");
    else { $("overlay-title").textContent = title; $("overlay-sub").textContent = sub || ""; $("overlay").classList.remove("hidden"); }
    updateView();
  }
  // Image or wallpaper? The image shows while frames arrive; when stopped or
  // disconnected it stays only if the user chose to keep the last image.
  function updateView() {
    const showImage = hasFrame && (playing || prefs.keep);
    document.body.classList.toggle("idle", !showImage);
    if (!showImage) document.body.classList.remove("adjusting"); // nothing to adjust
    if (!showImage) {
      $("idle-title").textContent = msg ? msg[0] : (playing ? "Aguardando imagem…" : "Pronto");
      $("idle-sub").textContent = msg ? msg[1] : "";
    }
    const connected = ws && ws.readyState === 1;
    const [icon, label] = !connected ? ["i-search", launcher ? "Escolher console" : "Reconectar"]
      : playing ? ["i-stop", "Parar"] : ["i-play", "Iniciar"];
    $("idle-main").innerHTML = `<svg><use href="#${icon}"/></svg><span>${label}</span>`;
  }
  const adjusting = () => document.body.classList.contains("adjusting");
  function setPlaying(p) {
    playing = p;
    $("mini-play").innerHTML = `<svg><use href="#${p ? "i-stop" : "i-play"}"/></svg>`;
    $("btn-play").innerHTML = `<svg><use href="#${p ? "i-stop" : "i-play"}"/></svg><span>${p ? "Parar" : "Iniciar"}</span>`;
    $("btn-play").classList.toggle("primary", !p);
    if (p) requestWakeLock(); else releaseWakeLock();
    updateView();
  }

  // ---- themes ------------------------------------------------------------------
  const ACCENTS = { grafite: "Grafite", rubi: "Rubi", ametista: "Ametista", safira: "Safira", esmeralda: "Esmeralda" };
  const darkQuery = matchMedia("(prefers-color-scheme: light)");
  function applyTheme() {
    const theme = prefs.appearance === "auto" ? (darkQuery.matches ? "light" : "dark") : prefs.appearance;
    const root = document.documentElement;
    root.dataset.theme = theme; root.dataset.accent = prefs.accent;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = getComputedStyle(root).getPropertyValue("--bg").trim() || "#0b0b0f";
    for (const b of document.querySelectorAll("#seg-appearance button")) b.classList.toggle("on", b.dataset.v === prefs.appearance);
    for (const b of document.querySelectorAll("[data-accent-pick]")) b.classList.toggle("on", b.dataset.accentPick === prefs.accent);
  }
  function setTheme(appearance, accent) {
    prefs.ownTheme = true;
    store.set("appearance", appearance || prefs.appearance);
    store.set("accent", accent || prefs.accent);
    if (appearance) prefs.appearance = appearance;
    if (accent) prefs.accent = accent;
    applyTheme();
    $("theme-follow").classList.remove("hidden");
  }
  // Theme chosen on the console (screenbridge.conf [ui]); used until one is picked here.
  let consoleUi = null;
  function onConsoleUi(ui) {
    if (!ui) return;
    consoleUi = ui;
    const sel = $("cfg-theme");
    if (sel.options.length) sel.value = `${ui.theme}:${ui.appearance}`;
    if (prefs.ownTheme) return;
    prefs.appearance = ui.appearance; prefs.accent = ui.theme;
    applyTheme();
  }
  function followConsoleTheme() {
    prefs.ownTheme = false;
    try { localStorage.removeItem("sb.appearance"); localStorage.removeItem("sb.accent"); } catch { /* ignore */ }
    $("theme-follow").classList.add("hidden");
    if (consoleUi) onConsoleUi(consoleUi); else applyTheme();
  }
  // Swatches show each colour as it looks in the current mode.
  const SWATCH = {
    grafite: ["#8e8e96", "#2c2c33"], rubi: ["#ff5c7a", "#c3123f"], ametista: ["#b794ff", "#6d28d9"],
    safira: ["#5aa9ff", "#1d4ed8"], esmeralda: ["#3ee0a8", "#047857"],
  };
  function buildThemePickers() {
    const sw = $("swatches"), dots = $("idle-themes");
    for (const [k, name] of Object.entries(ACCENTS)) {
      const [a, b] = SWATCH[k], bg = `linear-gradient(135deg, ${a}, ${b})`;
      const el = document.createElement("button");
      el.className = "swatch"; el.dataset.accentPick = k; el.title = name;
      el.innerHTML = `<i style="background:${bg}"></i>${name}`;
      el.addEventListener("click", () => setTheme(null, k));
      sw.appendChild(el);
      const d = document.createElement("button");
      d.dataset.accentPick = k; d.title = name; d.setAttribute("aria-label", name); d.style.background = bg;
      d.addEventListener("click", () => setTheme(null, k));
      dots.appendChild(d);
    }
    const mode = document.createElement("button");
    mode.className = "mode"; mode.title = "Claro / escuro"; mode.textContent = "◐";
    mode.addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
    dots.appendChild(mode);
    for (const b of document.querySelectorAll("#seg-appearance button")) b.addEventListener("click", () => setTheme(b.dataset.v));
    darkQuery.addEventListener && darkQuery.addEventListener("change", () => { if (prefs.appearance === "auto") applyTheme(); });
    $("theme-follow").classList.toggle("hidden", !prefs.ownTheme);
    $("theme-follow").addEventListener("click", followConsoleTheme);
    $("in-keep").checked = prefs.keep;
    $("in-keep").addEventListener("change", () => { prefs.keep = $("in-keep").checked; store.set("keep", prefs.keep); updateView(); });
    applyTheme();
  }

  // A tap or click on the picture is always a tap on the console's screen.
  // A guest does not get that: their controls are the pad, not the owner's screen.
  let touchOk = true;
  function showTouch(modes) {
    touchOk = !modes || modes.includes("touch");
  }

  // ---- the console's buttons from here (pad.js): on-screen pad, keyboard, gamepad ----
  const pad = window.SBPad ? window.SBPad.create({
    stage: $("stage"), store, adjusting,
    allowed: () => !!((playing || ctlOnly) && ws && ws.readyState === 1),
    send: (m) => send({ t: "input", ...m }),
    control: (m) => send(m),
    latencyTest,
    // a Bluetooth / USB controller on this phone or PC: say so, and which player it is
    onGamepad: (on, g) => {
      document.body.classList.toggle("gp-on", !!(navigator.getGamepads && [...navigator.getGamepads()].some(Boolean)));
      if (on) toast("🎮 Controle conectado: " + g.name + (g.label ? " · joga como " + g.label : ""));
      else toast("Controle desconectado: " + g.name);
    },
  }) : null;
  function syncPad() {
    const ok = !!(pad && pad.supported);
    for (const id of ["btn-pad", "mini-pad"]) {
      $(id).classList.toggle("hidden", !ok || phone);   // a phone always shows the pad
      $(id).classList.toggle("off", !(ok && pad.shown));
      $(id).title = ok && pad.shown ? "Botões na tela: ligados (clique para esconder)" : "Botões na tela: desligados (clique para mostrar)";
    }
    $("sec-pad").classList.toggle("hidden", !ok);
    $("idle-ctl").classList.toggle("hidden", !ok);
    layout();
  }
  if (pad) pad.bindSettings(syncPad);

  // ---- image view: fit, size, position and rotation ----------------------------
  // Kept separately for a tall screen (iPad standing, "portrait") and a wide one
  // ("landscape"), so each way of holding the iPad remembers its own layout.
  //  fit: contain = whole image · cover = fill, crop edges · stretch = fill,
  //       distort · integer = sharpest integer scale
  //  zoom: size on top of the fit (1 = 100%) · x, y: offset (fraction of the stage)
  //  rot: "auto" (console's panel rotation) or 0/90/180/270
  const FITS = ["contain", "cover", "stretch", "integer"];
  const viewDefault = () => ({ fit: store.get("fit", "contain"), rot: store.get("rotation", "auto"), zoom: 1, x: 0, y: 0 });
  const views = {};
  for (const k of ["portrait", "landscape"]) {
    const v = Object.assign(viewDefault(), store.get("view." + k, {}));
    if (!FITS.includes(v.fit)) v.fit = "contain";
    views[k] = v;
  }
  const orient = () => (window.innerHeight > window.innerWidth ? "portrait" : "landscape");
  const view = () => views[orient()];
  const saveView = () => store.set("view." + orient(), view());

  function fitSize(st, v) {
    const cw = logW, ch = logH;
    if (v.fit === "stretch") return [st.width, st.height];
    let s = v.fit === "cover" ? Math.max(st.width / cw, st.height / ch) : Math.min(st.width / cw, st.height / ch);
    if (v.fit === "integer" && s >= 1) s = Math.floor(s);
    return [cw * s, ch * s];
  }
  function layout() {
    const full = $("stage").getBoundingClientRect();
    if (!full.width || !full.height) return;
    // the on-screen pad takes its space beside or under the picture, never on it
    const ins = pad ? pad.insets(full) : { left: 0, right: 0, bottom: 0 };
    const st = { width: full.width - ins.left - ins.right, height: full.height - ins.bottom };
    const v = view();
    let [w, h] = fitSize(st, v);
    w *= v.zoom; h *= v.zoom;
    // keep at least a quarter of the image (or of the screen) visible
    const lx = Math.max(0, (st.width + w) / 2 - Math.min(w, st.width) / 4) / st.width;
    const ly = Math.max(0, (st.height + h) / 2 - Math.min(h, st.height) / 4) / st.height;
    v.x = Math.max(-lx, Math.min(lx, v.x)); v.y = Math.max(-ly, Math.min(ly, v.y));
    canvas.style.width = Math.round(w) + "px";
    canvas.style.height = Math.round(h) + "px";
    // with the pad under it (tall screen) the picture sits at the top, like the R36S screen
    const left = Math.round(ins.left + (st.width - w) / 2 + v.x * st.width);
    const top = Math.round((ins.bottom ? Math.min(0, (st.height - h) / 2) : (st.height - h) / 2) + v.y * st.height);
    canvas.style.left = left + "px";
    canvas.style.top = top + "px";
    if (pad) pad.place(full, { x: left, y: top, w, h });
    placeAmbient(full, left, top, w, h);
  }

  // ---- fullscreen "ambient": the game's colours carry on around the picture -------------
  // A 32 px copy of the frame, blurred, ~8 times a second, in a band of fixed width all round
  // the picture: solid at the picture's edges, fading in straight lines (the screen's shape) to
  // black. It follows the picture wherever it is and however big (the size is the user's); a
  // band that runs past the stage's edge is simply cut there. PC and iPad in fullscreen only.
  // var: layout() may run before these lines do (no temporal dead zone then)
  var amb = $("ambient"), ambC = $("ambient-c"), ambCtx = ambC && ambC.getContext("2d", { alpha: false });
  var ambOn = false, ambLast = 0;
  function syncAmbient() {
    ambOn = !!prefs.ambient && document.body.classList.contains("immersive") && !phone;
    document.body.classList.toggle("ambient", ambOn);
    if (ambOn) { ambLast = 0; layout(); paintAmbient(); }
  }
  function placeAmbient(st, x, y, w, h) {
    if (!ambOn || !w || !h) return;
    const G = Math.round(Math.min(st.width, st.height) * 0.3);   // the band: same on every side
    const k = Math.max((w + 2 * G) / w, (h + 2 * G) / h);         // the copy covers the band
    const aw = w * k, ah = h * k;
    Object.assign(ambC.style, { left: (x + w / 2 - aw / 2) + "px", top: (y + h / 2 - ah / 2) + "px",
      width: aw + "px", height: ah + "px" });
    // stops in px from the stage's corner; a stop off the stage is fine (the band spills out)
    const fade = (dir, a0, a1) => {
      const px = (v) => Math.round(v) + "px";
      return `linear-gradient(${dir}, transparent ${px(a0 - G)}, rgba(0,0,0,.12) ${px(a0 - G * .65)}, ` +
        `rgba(0,0,0,.45) ${px(a0 - G * .3)}, #000 ${px(a0)}, #000 ${px(a1)}, ` +
        `rgba(0,0,0,.45) ${px(a1 + G * .3)}, rgba(0,0,0,.12) ${px(a1 + G * .65)}, transparent ${px(a1 + G)})`;
    };
    amb.style.setProperty("--amb-mx", fade("to right", x, x + w));
    amb.style.setProperty("--amb-my", fade("to bottom", y, y + h));
    amb.style.setProperty("--amb-blur", Math.round(G * 0.16) + "px");
  }
  function paintAmbient() {
    if (!ambOn || !canvas.width) return;
    const now = performance.now();
    if (now - ambLast < 120) return;
    ambLast = now;
    const ah = Math.max(8, Math.min(64, Math.round(32 * canvas.height / canvas.width)));
    if (ambC.width !== 32 || ambC.height !== ah) { ambC.width = 32; ambC.height = ah; }
    try { ambCtx.drawImage(canvas, 0, 0, 32, ah); } catch { /* nothing drawn yet */ }
  }

  // Re-fit whenever the stage changes size (toolbar shown/hidden, iPad rotated,
  // Safari bars): fitting only on frame-size changes left the image cut off.
  if (window.ResizeObserver) new ResizeObserver(() => layout()).observe($("stage"));

  function effectiveRotation() {
    const r = view().rot;
    if (r !== "auto") return parseInt(r, 10) || 0;
    return info && info.display ? info.display.rotation || 0 : 0;
  }
  // canvas transform that draws an image rotated by `rot` into a cw×ch canvas
  function rotTransform(rot, cw, ch) {
    if (rot === 90) ctx.setTransform(0, 1, -1, 0, cw, 0);
    else if (rot === 180) ctx.setTransform(-1, 0, 0, -1, cw, ch);
    else if (rot === 270) ctx.setTransform(0, -1, 1, 0, 0, ch);
    else ctx.setTransform(1, 0, 0, 1, 0, 0);
  }
  // Re-rotate what is already on screen (paused stream / kept image), so a
  // rotation change shows at once instead of on the next frame.
  function applyRotation() {
    const rot = effectiveRotation();
    if (rot !== rotation) {
      const d = (rot - rotation + 360) % 360;
      const tmp = document.createElement("canvas");
      tmp.width = canvas.width; tmp.height = canvas.height;
      tmp.getContext("2d").drawImage(canvas, 0, 0);
      canvas.width = d % 180 ? tmp.height : tmp.width; canvas.height = d % 180 ? tmp.width : tmp.height;
      if (d % 180) [logW, logH] = [logH, logW];
      rotTransform(d, canvas.width, canvas.height);
      ctx.drawImage(tmp, 0, 0);
      rotation = rot;
    }
    layout();
  }

  // ---- connection ----------------------------------------------------------------
  function wsUrl() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const q = [];
    if (token) q.push("token=" + encodeURIComponent(token));
    if (pinKey()) q.push("key=" + encodeURIComponent(pinKey()));
    if (guestKey()) q.push("gkey=" + encodeURIComponent(guestKey()));
    return `${proto}//${host}/ws` + (q.length ? "?" + q.join("&") : "");
  }

  // ---- PIN: the console may ask for it; typed once per device, then a key is kept --------------
  let askingPin = false;
  function pinKey() { return host ? store.get("pinkey:" + host, "") : ""; }
  // Online room (room.js): a guest's key, kept once the room PIN was typed
  function guestKey() { return host ? store.get("gkey:" + host, "") : ""; }
  let guest = false, leftRoom = false, stopped = false;
  function deviceName() {
    const ua = navigator.userAgent;
    if (/iPad|Macintosh/.test(ua) && navigator.maxTouchPoints > 1) return "iPad";
    for (const [re, n] of [[/iPhone/, "iPhone"], [/Android/, "Android"], [/Windows/, "Windows"], [/Mac/, "Mac"], [/Linux/, "Linux"]])
      if (re.test(ua)) return n;
    return "aparelho";
  }
  function showPin(m) {
    askingPin = true;
    setPlaying(false);
    setStatus("wait", "PIN do console");
    const err = m.error === "wrong" ? `PIN errado. ${m.left} tentativa(s) antes de uma pausa.` :
      m.wait ? `Muitas tentativas. Tente de novo em ${m.wait} s.` : "";
    $("pin-err").textContent = err;
    $("pin").classList.remove("hidden");
    $("pin-in").value = "";
    $("pin-in").focus();
  }
  function hidePin() { askingPin = false; $("pin").classList.add("hidden"); $("join").classList.add("hidden"); }
  $("pin-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const pin = $("pin-in").value.replace(/\D/g, "");
    if (pin.length !== 4) { $("pin-err").textContent = "O PIN tem 4 números."; return; }
    $("pin-err").textContent = "Conferindo…";
    send({ t: "pair", pin, device: deviceName() });
  });
  $("pin-in").addEventListener("input", () => {
    const v = $("pin-in").value.replace(/\D/g, "").slice(0, 4);
    if (v !== $("pin-in").value) $("pin-in").value = v;
    if (v.length === 4) $("pin-form").requestSubmit();
  });

  function connect() {
    clearTimeout(reconnectTimer);
    if (ws) { ws.onclose = null; ws.close(); ws = null; }
    if (!host) { setStatus("idle", "Sem console"); overlay("Nenhum console selecionado", launcher ? "Abra as configurações e escolha o R36S." : ""); return; }
    setStatus("wait", "Conectando…");
    overlay("Conectando a " + host + "…", "");
    let sock;
    try { sock = new WebSocket(wsUrl()); } catch (e) { scheduleReconnect(); return; }
    sock.binaryType = "arraybuffer";
    ws = sock;
    sock.onopen = () => {
      backoff = 500;
      lastDrawn = -1; lastQueued = -1; compSeq = -1; flushQueue(); // a restarted server numbers frames from 0 again
      audioSent = null;  // a new connection knows nothing of what we asked before
      send({ t: "hello", client: launcher ? "desktop" : "web", sid: sessionId });
      setStatus("ok", "Conectado");
      if (launcher) store.set("lastHost", host);
      renderDevices();
      if (wantPlay) start();
      else overlay("Conectado", "Toque em Iniciar para ver a tela do console.");
    };
    sock.onmessage = (ev) => {
      if (typeof ev.data === "string") onJson(JSON.parse(ev.data));
      else onFrame(ev.data);
    };
    sock.onclose = () => {
      if (ws !== sock) return;
      ws = null; setPlaying(false); rtcClose(); if (pad) pad.releaseAll();
      if (window.SBlive) window.SBlive.stop();
      if (leftRoom) { setStatus("bad", "Fora da sala"); return; }  // disconnected by the owner, or left: no reconnecting
      if (stopped) { setStatus("bad", "Desconectado"); return; }  // the console dropped this device
      setStatus("bad", "Desconectado");
      overlay("Conexão perdida", "Tentando reconectar…");
      scheduleReconnect();
    };
  }
  // A guest sees the picture and plays its own pad; the console's setup is not theirs to touch.
  function setGuest(on) {
    guest = on;
    document.body.classList.toggle("guest", on);
    if (on) {
      releaseAll();  // a guest does not poke the owner's screen
      $("btn-saves").classList.add("hidden");
      for (const id of ["sec-console", "sec-devices", "pad-players"]) $(id).classList.add("hidden");
    }
  }
  function scheduleReconnect() {
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, backoff);
    backoff = Math.min(5000, backoff * 2);
  }
  function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }

  // Controller only: no picture (the console captures nothing), the buttons of this
  // device's controller/keyboard still go to the console. You look at its own screen.
  let ctlOnly = false;
  function setCtlOnly(on) {
    if (on === ctlOnly) return;
    ctlOnly = on;
    if (pad) pad.gpBackground(on);
    if (on) {
      if (playing) stop();
      $("ctl-only").classList.remove("hidden");
      if (pad) pad.gpStatus();
      overlay(null);
    } else {
      if (pad) pad.releaseAll();
      $("ctl-only").classList.add("hidden");
    }
    $("in-ctl-only").checked = on;
  }
  function start() { if (ctlOnly) setCtlOnly(false); wantPlay = true; if (askingPin) return; /* starts once the PIN is typed */ audioUnlock(); send({ t: "start" }); updateAudio(); setPlaying(true); overlay(hasFrame ? null : "Aguardando imagem…", hasFrame ? "" : "O console está preparando a captura."); }
  function stop() { wantPlay = false; updateAudio(); send({ t: "stop" }); setPlaying(false); flushQueue(); overlay("Transmissão pausada", "Toque em Iniciar para continuar."); }

  function onJson(m) {
    if (m.t === "pin") { showPin(m); return; }
    if (m.t === "room_join") {  // a guest (public link) has to type the room PIN, nickname and picture
      askingPin = true; setPlaying(false); setStatus("wait", "Entrar na sala");
      if (window.SBroom) window.SBroom.showJoin(m);
      return;
    }
    if (m.t === "room_joined") { store.set("gkey:" + host, m.key); return; }
    if (m.t === "bye") {  // Aparelhos on the console: this device was disconnected
      stopped = true; wantPlay = false;
      overlay("O console desconectou este aparelho", "Para voltar, abra a página de novo.");
      setStatus("bad", "Desconectado");
      return;
    }
    if (m.t === "room_bye") {
      leftRoom = true; wantPlay = false; store.set("gkey:" + host, "");
      overlay(m.why === "kicked" ? "Você foi desconectado da sala" : "Você saiu da sala", "Para voltar, abra o link do convite de novo.");
      if (window.SBroom) window.SBroom.onMessage(m);
      return;
    }
    if (m.t === "room" && window.SBlive) window.SBlive.onRoom(m);
    if (m.t === "room" || m.t === "room_net" || m.t === "room_closed" || m.t === "room_invite" || m.t === "chat" || m.t === "chat_history" || m.t === "chat_wait") { if (window.SBroom) window.SBroom.onMessage(m); return; }
    if (m.t === "game_pause") {   // a game marked "Pausar o ScreenBridge" runs on the console
      toast(m.game ? `Imagem e som pausados: o console está rodando ${m.game}. Voltam sozinhos quando o jogo fechar. Os controles continuam funcionando.`
                   : "O jogo fechou: imagem e som de volta.");
      return;
    }
    if (m.t === "paired") { store.set("pinkey:" + host, m.key); return; }
    if (m.t === "hello") {
      if (askingPin) { hidePin(); setStatus("ok", "Conectado"); if (wantPlay) start(); else overlay("Conectado", "Toque em Iniciar para ver a tela do console."); }
      info = m;
      setGuest(m.role === "guest");
      if (window.SBroom) window.SBroom.onHello(m);
      $("device-name").textContent = `${m.name} · ${m.capture && m.capture.backend ? m.capture.backend : "aguardando"}${m.link ? " · " + m.link.label : ""}`;
      $("conn-link").textContent = m.link ? `Esta tela está ligada por: ${m.link.label}` : "";
      $("version").textContent = `Servidor ScreenBridge ${m.version} em ${m.hostname}`;
      showTouch(m.input && m.input.modes);
      if (pad) {
        pad.setSupported(!!(m.input && m.input.modes && m.input.modes.includes("pad")));
        pad.setPlayers(m.input && m.input.modes && m.input.modes.includes("players") ? m.input.max_players : 1);
        syncPad();
      }
      onCable = !!(m.link && CABLE_LINKS.includes(m.link.kind));
      rtcAvailable = !!m.webrtc; rtcMaybeStart(); renderRtc();
      // Always shown (0.2.41): without parecord on the console it stays locked, with the reason.
      $("in-audio").disabled = !m.audio;
      if (!m.audio) $("in-audio").value = "console";
      $("audio-missing").classList.toggle("hidden", !!m.audio);
      if (window.SBsaves) window.SBsaves.available(!!m.saves);
      applySettingsToUI(m.settings);
      if (m.capture_error) overlay("Erro de captura", m.capture_error);
      applyRotation();
      $("ipad-hint").textContent = m.urls && m.urls.length ? `No iPad, abra no Safari: ${m.urls[0]}` : "";
      if (!guest) loadConfig();
      onConsoleUi(m.ui);
    } else if (m.t === "ui") {
      onConsoleUi(m);
    } else if (m.t === "settings") {
      applySettingsToUI(m);
    } else if (m.t === "stats") {
      stats = m; renderStats(); renderRtc();
      if (m.error && lastDrawn < 0) overlay("Erro de captura", m.error);
    } else if (m.t === "players") {
      if (pad) pad.onPlayers(m);
    } else if (m.t === "pong") {
      if (typeof m.id === "string" && m.id[0] === "L") { latPong(m.id); return; }
      const t0 = pings[m.id]; delete pings[m.id];
      if (t0 !== undefined) { const r = performance.now() - t0; rtt = rtt === null ? r : rtt * 0.7 + r * 0.3; }
    } else if (m.t === "rtc_offer") {
      rtcOffer(m.sdp);
    } else if (m.t === "rtc_state") {
      rtcState(m.state, m.why);
    } else if (m.t === "restarting") {
      overlay("Aplicando configurações…", "O console está reiniciando o ScreenBridge.");
    } else if (m.t === "error") {
      overlay("Erro no console", m.msg);
    }
  }

  // ---- WebRTC ("com WebRTC" console package) ------------------------------------------
  // Frames come over a data channel that never waits for a lost packet: a frame
  // lost on the Wi-Fi is skipped instead of holding up the ones behind it.
  // Everything else (and every fallback) stays on the WebSocket.
  // Over a cable (USB or network) nothing gets lost, so that advantage is gone,
  // while the console spends 20-40% of a core encrypting the data channel
  // (measured with Mario Galaxy, 0.2.17). There the frames stay on the WebSocket.
  const CABLE_LINKS = ["usb", "ethernet"];
  let rtcAvailable = false, pc = null, dc = null, rtcTimer = null, rtcNote = "", onCable = false;
  function rtcMaybeStart() {
    if (!rtcAvailable || !prefs.rtc || onCable || pc || typeof RTCPeerConnection !== "function" || !ws || ws.readyState !== 1) return;
    rtcNote = "conectando…"; renderRtc();
    send({ t: "rtc_start" });
    clearTimeout(rtcTimer);
    rtcTimer = setTimeout(() => { if (!dc || dc.readyState !== "open") { rtcClose("não conectou (a rede não deixou)"); send({ t: "rtc_stop" }); } }, 8000);
  }
  async function rtcOffer(sdp) {
    rtcClose(rtcNote, true);
    pc = new RTCPeerConnection({ iceServers: [] });
    const mine = pc;
    pc.ondatachannel = (e) => {
      dc = e.channel; dc.binaryType = "arraybuffer";
      dc.onmessage = (ev) => { if (typeof ev.data !== "string") onFrame(ev.data); };
      dc.onclose = () => { if (pc === mine) rtcClose("fechou"); };
    };
    pc.onicecandidate = (e) => { if (e.candidate && e.candidate.candidate) send({ t: "rtc_cand", cand: e.candidate.candidate, mid: e.candidate.sdpMid }); };
    try {
      await pc.setRemoteDescription({ type: "offer", sdp });
      const ans = await pc.createAnswer();
      await pc.setLocalDescription(ans);
      if (pc === mine) send({ t: "rtc_answer", sdp: pc.localDescription.sdp });
    } catch (e) {
      rtcClose("erro: " + (e && e.message || e)); send({ t: "rtc_stop" });
    }
  }
  function rtcState(state, why) {
    if (state === "open") { clearTimeout(rtcTimer); rtcNote = ""; }
    else if (state === "closed" || state === "failed") rtcClose(why || state);
    renderRtc();
  }
  function rtcClose(why, keepTimer) {
    if (!keepTimer) clearTimeout(rtcTimer);
    if (dc) { dc.onclose = null; dc.onmessage = null; try { dc.close(); } catch { } }
    if (pc) { try { pc.close(); } catch { } }
    pc = null; dc = null;
    rtcNote = why || "";
    renderRtc();
  }
  function renderRtc() {
    const el = $("rtc-status");
    if (!el) return;
    $("row-rtc").classList.toggle("hidden", !rtcAvailable);
    const on = stats.channel === "webrtc";
    el.textContent = !prefs.rtc ? "Desligado: imagens pelo WebSocket." : on ? "Em uso: as imagens chegam por WebRTC." :
      onCable ? "Pelo cabo as imagens vão pelo WebSocket (mesmo atraso, menos trabalho para o console). No Wi‑Fi, o WebRTC volta a valer." :
      "Imagens pelo WebSocket" + (rtcNote ? " (WebRTC " + rtcNote + ")." : ".");
  }

  // ---- frames --------------------------------------------------------------------
  const decode = typeof createImageBitmap === "function"
    ? (blob) => createImageBitmap(blob)
    : (blob) => new Promise((res, rej) => { const img = new Image(); const u = URL.createObjectURL(blob);
        img.onload = () => { URL.revokeObjectURL(u); res(img); }; img.onerror = rej; img.src = u; });

  // Frames are a whole JPEG (kind 1) or "patches" (kind 2): only the strips of
  // the screen that changed, to draw over the picture we already have (`comp`).
  // Decoding runs in parallel; frames are applied strictly in arrival order.
  const BASE_ALL = 0xFFFFFFFF;
  let comp = null, compCtx = null, compSeq = -1, chain = Promise.resolve();
  function compSize(w, h) {
    if (!comp) {
      comp = typeof OffscreenCanvas === "function" ? new OffscreenCanvas(w, h) : document.createElement("canvas");
      compCtx = comp.getContext("2d", { alpha: false });
    }
    if (comp.width !== w || comp.height !== h) { comp.width = w; comp.height = h; }
  }
  function onFrame(buf) {
    const dv = new DataView(buf);
    if (dv.getUint8(0) !== 0x53) return;
    const kind = dv.getUint8(1);
    if (kind === 3) { onAudio(dv, buf); return; }
    const seq = dv.getUint32(4, true), tc = dv.getFloat64(8, true);
    const w = dv.getUint16(24, true), h = dv.getUint16(26, true);
    const t0 = performance.now();
    let job;
    if (kind === 2) {
      const base = dv.getUint32(28, true), n = dv.getUint16(32, true);
      let off = 34 + n * 8;
      const parts = [];
      for (let i = 0; i < n; i++) {
        const e = 34 + i * 8, y = dv.getUint16(e, true), len = dv.getUint32(e + 4, true);
        parts.push(decode(new Blob([new Uint8Array(buf, off, len)], { type: "image/jpeg" })).then((img) => ({ y, img })));
        off += len;
      }
      job = Promise.all(parts).then((p) => ({ base, parts: p }));
    } else {
      job = decode(new Blob([new Uint8Array(buf, 28)], { type: "image/jpeg" })).then((img) => ({ img }));
    }
    const done = job.then((f) => apply(f, seq, tc, w, h, performance.now() - t0));
    chain = chain.then(() => done).catch(() => send({ t: "ack", seq, tc, ok: false }));
  }
  // Through Cloudflare (live.js) the frames come from the room's one stream: no acks to the
  // console, and a missed patch waits for the next whole picture (at most ~2 s).
  let liveOn = false;
  function apply(f, seq, tc, w, h, decodeMs) {
    const ack = (ok) => { if (!liveOn) send({ t: "ack", seq, tc, decode_ms: +decodeMs.toFixed(2), ok }); };
    if (seq <= compSeq) { release(f); ack(true); return; } // older than what we show (WebRTC may reorder)
    let img;
    if (f.img) {
      img = f.img;
      compSize(w, h); compCtx.drawImage(img, 0, 0); // base for the next patches
    } else {
      if (f.base !== BASE_ALL && (compSeq < f.base || !comp || comp.width !== w || comp.height !== h)) {
        release(f); ack(false); if (!liveOn) send({ t: "refresh" }); return; // missed a frame: ask for the whole picture
      }
      compSize(w, h);
      for (const p of f.parts) { compCtx.drawImage(p.img, 0, p.y); if (p.img.close) p.img.close(); }
      img = comp; // snapshot below when frames wait in the smooth-motion queue
    }
    compSeq = seq;
    ack(true);
    if (seq <= lastQueued) { if (img !== comp && img.close) img.close(); return; }
    lastQueued = seq;
    if (img === comp && prefs.smooth && typeof createImageBitmap === "function") {
      return createImageBitmap(comp).then((snap) => pace(snap, w, h, seq, tc));
    }
    if (prefs.smooth) pace(img, w, h, seq, tc);
    else present(img, w, h, seq);
  }
  function release(f) {
    if (f.img && f.img.close) f.img.close();
    if (f.parts) for (const p of f.parts) if (p.img.close) p.img.close();
  }
  let lastQueued = -1;
  function present(img, w, h, seq) {
    if (seq <= lastDrawn) { if (img.close) img.close(); return; }
    lastDrawn = seq;
    draw(img, w, h);
    if (lastImg && lastImg !== img && lastImg.close) lastImg.close();
    lastImg = img; lastW = w; lastH = h;
  }
  let lastW = 0, lastH = 0;
  function redraw() { try { draw(lastImg, lastW, lastH); } catch { /* image already released */ } }

  // ---- smooth motion ("Movimento: Suave") ---------------------------------------
  // Wi-Fi delivers frames in clumps: drawn on arrival, motion stutters even at a
  // steady capture rate. Each frame is shown at (its capture time + a delay that
  // just covers the recent network/decode jitter), so frames come out as evenly
  // spaced as the console captured them. Costs only that small delay (usually
  // 10-40 ms), nothing on the console.
  const queue = [];
  const delays = [];
  let target = null, rafPending = false;
  function pace(img, w, h, seq, tc) {
    const d = performance.now() - tc; // client clock - server clock + network/decode delay
    delays.push(d); if (delays.length > 90) delays.shift();
    const sorted = delays.slice().sort((a, b) => a - b);
    const base = sorted[0], p90 = sorted[Math.floor(sorted.length * 0.9)];
    const want = base + Math.min(120, p90 - base) + 3;
    // follow the jitter up quickly, come back down slowly (no wobbling)
    target = target === null || Math.abs(want - target) > 400 ? want : target + (want - target) * (want > target ? 0.25 : 0.03);
    queue.push({ img, w, h, seq, due: tc + target });
    while (queue.length > 6) { const old = queue.shift(); if (old.img.close) old.img.close(); }
    if (!rafPending) { rafPending = true; requestAnimationFrame(tick); }
  }
  function tick() {
    rafPending = false;
    const now = performance.now() + 4; // half a 120 Hz refresh: show on the nearest vsync
    let pick = -1;
    for (let i = 0; i < queue.length; i++) if (queue[i].due <= now) pick = i;
    if (pick >= 0) {
      const f = queue.splice(0, pick + 1);
      for (let i = 0; i < f.length - 1; i++) if (f[i].img.close) f[i].img.close(); // late: skip
      const last = f[f.length - 1];
      present(last.img, last.w, last.h, last.seq);
    }
    if (queue.length && !rafPending) { rafPending = true; requestAnimationFrame(tick); }
  }
  function flushQueue() {
    while (queue.length) { const f = queue.shift(); if (f.img.close) f.img.close(); }
    delays.length = 0; target = null;
  }

  // "Nítida": enlarge by a whole factor without smoothing (sharp edges, no
  // shimmer), so the browser only blurs the small remaining scale step.
  // The GPU filters (gl.js) render at about the size shown on screen too.
  const FILTERS = new Set(["xbr", "fsr", "ia"]);
  function sharpFactor(lw) {
    if (prefs.look !== "sharp" && !FILTERS.has(prefs.look)) return 1;
    const shown = parseFloat(canvas.style.width) || $("stage").clientWidth || lw;
    return Math.max(1, Math.min(4, Math.ceil(shown * (window.devicePixelRatio || 1) / lw - 0.05)));
  }

  // ---- "Ampliação" on this device's GPU (gl.js) ------------------------------------
  let renderer, renderMs = [], toastTimer = null;
  function toast(text) {
    const t = $("toast"); t.textContent = text; t.classList.remove("hidden");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), 5000);
  }
  function getRenderer() {
    if (renderer === undefined) renderer = window.SBRender ? window.SBRender.create() : null;
    return renderer;
  }
  function filterFallback(why) {
    const to = prefs.look === "ia" && renderer && renderer.supports("fsr") ? "fsr" : "sharp";
    toast(why + (to === "fsr" ? " Voltei para 3D (FSR)." : " Voltei para Nítida."));
    setLook(to);
  }
  // Enhanced copy of the frame, or the frame itself (filter off / still loading).
  function enhance(img, w, h, kk) {
    if (!FILTERS.has(prefs.look)) return img;
    const r = getRenderer();
    if (!r || !r.supports(prefs.look)) { filterFallback("Este aparelho não tem o recurso de vídeo (WebGL 2) que esse modo precisa."); return img; }
    const t0 = performance.now();
    let out = null;
    try {
      out = r.render(img, w, h, w * kk, h * kk, { mode: prefs.look, deblock: prefs.deblock, sharpen: 0.6 });
    } catch (e) {
      console.warn("ScreenBridge render:", e);
      filterFallback("Esse modo de ampliação falhou neste aparelho.");
      return img;
    }
    if (r.lastError) { r.lastError = null; filterFallback("Esse modo de ampliação não carregou neste aparelho."); return img; }
    if (out && prefs.look === "ia") {
      // too heavy for this GPU: the page starts waiting on it, frames pile up
      renderMs.push(performance.now() - t0);
      if (renderMs.length > 45) renderMs.shift();
      if (renderMs.length === 45 && renderMs.reduce((a, b) => a + b, 0) / 45 > 28) { renderMs = []; filterFallback("A IA ficou pesada demais para este aparelho."); }
    }
    return out || img;
  }
  function draw(img, w, h) {
    const rot = effectiveRotation();
    const lw = rot % 180 ? h : w, lh = rot % 180 ? w : h;
    const kk = sharpFactor(lw);
    if (canvas.width !== lw * kk || canvas.height !== lh * kk || rot !== rotation) {
      canvas.width = lw * kk; canvas.height = lh * kk; rotation = rot;
      if (lw !== logW || lh !== logH) { logW = lw; logH = lh; layout(); }
    }
    k = kk;
    const src = enhance(img, w, h, kk);
    rotTransform(rot, canvas.width, canvas.height);
    ctx.imageSmoothingEnabled = prefs.look === "smooth" || (FILTERS.has(prefs.look) && src === img);
    ctx.drawImage(src, 0, 0, w * k, h * k);
    paintAmbient();
    drawn++;
    if (!hasFrame) hasFrame = true;
    if (playing && (msg || document.body.classList.contains("idle"))) overlay(null);
  }

  // ---- metrics ----------------------------------------------------------------------
  setInterval(() => {
    const now = performance.now();
    fpsShown = drawn * 1000 / (now - lastFpsT); drawn = 0; lastFpsT = now;
    $("chip-fps").textContent = playing ? fpsShown.toFixed(0) : "–";
    const lat = latency();
    $("chip-lat").textContent = playing && lat !== null ? lat.toFixed(0) : "–";
    if (ws && ws.readyState === 1) { pings[++pingId] = performance.now(); send({ t: "ping", id: pingId }); }
    renderStats();
  }, 1000);

  // Controls latency test (pad.js): echo messages ~60 times a second over the same
  // connection the buttons use; the console answers each at once ("pong").
  let latRun = null;
  function latencyTest(ms, done) {
    if (latRun || !ws || ws.readyState !== 1) { done(null); return; }
    const run = latRun = { sent: 0, t0: {}, rtt: [] };
    const timer = setInterval(() => {
      if (!ws || ws.readyState !== 1) return;
      const id = "L" + (++run.sent);
      run.t0[id] = performance.now();
      send({ t: "ping", id });
    }, 16);
    setTimeout(() => {
      clearInterval(timer);
      setTimeout(() => { latRun = null; done({ sent: run.sent, rtt: run.rtt }); }, 1000);  // late answers count
    }, ms);
  }
  function latPong(id) {
    if (!latRun || latRun.t0[id] === undefined) return;
    latRun.rtt.push(performance.now() - latRun.t0[id]);
    delete latRun.t0[id];
  }

  function latency() {
    // e2e = server capture -> our ack arriving back at the server.
    // Subtract half the round-trip to estimate capture -> on our screen.
    if (!stats.e2e_ms) return null;
    return Math.max(0, stats.e2e_ms - (rtt || 0) / 2);
  }

  function renderStats() {
    const f = (v, d = 1, u = "") => (v === undefined || v === null ? "–" : (+v).toFixed(d) + u);
    const rows = [
      ["Latência estimada", f(latency(), 0, " ms")],
      ["Ida e volta na rede (RTT)", f(rtt, 1, " ms")],
      ["FPS exibido", f(fpsShown, 0)],
      ["FPS enviado / capturado", `${f(stats.sent_fps, 0)} / ${f(stats.capture_fps, 0)}`],
      ["Captura no console", f(stats.capture_ms, 2, " ms")],
      ["Codificação JPEG", f(stats.encode_ms, 2, " ms")],
      ["Decodificação aqui", f(stats.client_decode_ms, 2, " ms")],
      ["Tamanho do quadro", f(stats.frame_kb, 1, " KB")],
      ["Parte da tela reenviada", f(stats.area_pct, 0, "%")],
      ["Banda", f(stats.kbps / 1000, 2, " Mbit/s")],
      ["CPU do ScreenBridge", f(stats.server_cpu, 0, "% de 1 núcleo")],
      ["CPU total do console", f(stats.system_cpu, 0, "%")],
      ["Temperatura", f(stats.temp_c, 0, " °C")],
      ["Bateria", f(stats.battery, 0, "%")],
      ["Quadros iguais ignorados", f(stats.skipped_unchanged, 0)],
      ["Captura / encoder", `${stats.backend || "–"} / ${stats.encoder || "–"}`],
      ["Canal das imagens", stats.channel === "webrtc" ? "WebRTC" : stats.channel ? "WebSocket" : "–"],
    ];
    $("stats-table").innerHTML = rows.map(([k, v]) => `<tr><td>${k}</td><td>${v}</td></tr>`).join("");
    const hud = $("hud");
    hud.classList.toggle("hidden", !prefs.hud || !playing);
    if (prefs.hud) hud.textContent =
      `lat ${f(latency(), 0)}ms  rtt ${f(rtt, 0)}ms  fps ${f(fpsShown, 0)}\n` +
      `cap ${f(stats.capture_ms, 1)}ms enc ${f(stats.encode_ms, 1)}ms dec ${f(stats.client_decode_ms, 1)}ms\n` +
      `ritmo ${stats.paced || "–"}  cópias refeitas ${stats.torn_retries ?? "–"}  buffer ${target === null || !delays.length ? "–" : f(target - Math.min(...delays), 0) + "ms"}\n` +
      `${f(stats.frame_kb, 0)}KB  ${f(stats.kbps / 1000, 1)}Mb/s  cpu ${f(stats.server_cpu, 0)}%/${f(stats.system_cpu, 0)}%  ${f(stats.temp_c, 0)}°C`;
  }

  // ---- settings ------------------------------------------------------------------------
  function applySettingsToUI(s) {
    if (!s) return;
    $("in-quality").value = s.quality; $("out-quality").textContent = s.quality;
    $("in-subsampling").value = s.subsampling === "444" ? "444" : "420";
    if (typeof s.delta === "boolean") $("in-delta").checked = s.delta;
    $("in-fps").value = String(s.fps);
    $("in-scale").value = String(s.scale);
    $("in-inflight").value = String(Math.min(3, s.max_inflight));
    if (s.audio) { audioMode = s.audio; $("in-audio").value = info && !info.audio ? "console" : s.audio; updateAudio(); }
    showProfile();
  }
  // "Qualidade da imagem": three ready mixes of the four fine settings, explained in plain words.
  // Frame sizes measured on the R36S with an N64 game (see docs/releases); they move with the game.
  const PROFILES = {
    max: { quality: 85, subsampling: "444", scale: 1, fps: 30,
      hint: "A imagem mais nítida. Ideal no cabo ou na rede de casa. Pela internet (4G, Sala online) cada imagem fica grande e a tela de quem está longe trava e atrasa." },
    default: { quality: 80, subsampling: "420", scale: 1, fps: 30,
      hint: "O ajuste de fábrica. Imagem boa na rede de casa. Pela internet ainda pode travar se a conexão de quem está longe for fraca." },
    internet: { quality: 70, subsampling: "420", scale: 1, fps: 30,
      hint: "Recomendada para jogar com alguém pela internet: imagens com cerca de metade do tamanho da Máxima, então chegam mais rápido. Na tela do celular quase não se nota diferença; num PC ou iPad grande as cores ficam um pouco menos limpas." },
    light: { quality: 60, subsampling: "420", scale: 0.5, fps: 30,
      hint: "Para internet fraca. Imagens bem pequenas (cerca de 1/6 da Máxima), então chega mais fluida e com menos atraso, mas fica visivelmente borrada em tela grande." },
  };
  const CUSTOM_HINT = "Ajuste próprio, feito no Ajuste fino. Escolha uma das opções para voltar a um ajuste pronto.";
  function currentProfile() {
    const q = +$("in-quality").value, sub = $("in-subsampling").value, sc = +$("in-scale").value, fps = +$("in-fps").value;
    for (const [k, p] of Object.entries(PROFILES))
      if (p.quality === q && p.subsampling === sub && p.scale === sc && p.fps === fps) return k;
    return "custom";
  }
  function showProfile() {
    const k = currentProfile();
    $("in-profile").value = k;
    $("in-profile").querySelector('option[value="custom"]').hidden = k !== "custom";
    $("profile-hint").textContent = k === "custom" ? CUSTOM_HINT : PROFILES[k].hint;
    if (k === "custom") $("img-advanced").open = true;
  }
  function useProfile(k) {
    const p = PROFILES[k];
    if (!p) return;
    $("in-quality").value = p.quality; $("out-quality").textContent = p.quality;
    $("in-subsampling").value = p.subsampling;
    $("in-scale").value = String(p.scale);
    $("in-fps").value = String(p.fps);
    showProfile();
    pushSettings();
  }
  function pushSettings() {
    send({ t: "settings", quality: +$("in-quality").value, fps: +$("in-fps").value,
      scale: +$("in-scale").value, max_inflight: +$("in-inflight").value, subsampling: $("in-subsampling").value,
      delta: $("in-delta").checked, audio: $("in-audio").disabled ? audioMode : $("in-audio").value });
  }
  // ---- console sound (server audio.py): Opus via WebCodecs, else raw PCM ----
  let actx = null, playhead = 0, adec = null, audioMode = "console", audioCodec = null, audioSent = null;
  let opusIn = 0, opusOut = 0, audioWarned = false;
  // Browsers start sound only inside a tap or click. On the iPhone a touch's pointerdown does
  // not count (only touchend / pointerup / click do), and Web Audio follows the silent switch
  // unless the page says it plays media (audioSession "playback", Safari 16.4+).
  function audioUnlock() {
    const C = window.AudioContext || window.webkitAudioContext;
    if (!C) return;
    try { if (navigator.audioSession && navigator.audioSession.type !== "playback") navigator.audioSession.type = "playback"; } catch { }
    if (!actx) { try { actx = new C({ sampleRate: 48000, latencyHint: "interactive" }); } catch { actx = new C(); } }
    if (actx.state !== "running") {
      actx.resume().catch(() => { });
      try {  // a one-sample silent sound inside the gesture: what iOS needs to really start
        const src = actx.createBufferSource(); src.buffer = actx.createBuffer(1, 1, actx.sampleRate);
        src.connect(actx.destination); src.start(0);
      } catch { }
    }
  }
  async function pickCodec() {
    if (audioCodec) return audioCodec;
    audioCodec = "pcm";
    try {
      if (typeof AudioDecoder === "function" &&
          (await AudioDecoder.isConfigSupported({ codec: "opus", sampleRate: 48000, numberOfChannels: 2 })).supported) audioCodec = "opus";
    } catch { }
    return audioCodec;
  }
  async function updateAudio() {
    const want = !!(info && info.audio) && audioMode !== "console" && wantPlay;
    const codec = want ? await pickCodec() : null;
    if (codec === audioSent) return;
    audioSent = codec;
    send({ t: "audio", codec });
    if (!codec && adec) { try { adec.close(); } catch { } adec = null; }
  }
  function playBuffer(ab) {
    const now = actx.currentTime;
    if (playhead < now + 0.02 || playhead > now + 0.25) playhead = now + 0.06;  // keep ~60 ms queued
    const src = actx.createBufferSource(); src.buffer = ab; src.connect(actx.destination);
    src.start(playhead); playhead += ab.duration;
  }
  function onAudio(dv, buf) {
    if (!actx || actx.state !== "running") {
      if (!audioWarned) { audioWarned = true; toast("Toque na tela para ligar o som"); }
      return;
    }
    const codec = dv.getUint16(2, true), ch = dv.getUint16(24, true), n = dv.getUint16(26, true);
    const data = new Uint8Array(buf, 28);
    if (codec === 2) {
      const pcm = new Int16Array(buf.slice(28)), ab = actx.createBuffer(ch, n, 48000);
      for (let c = 0; c < ch; c++) { const out = ab.getChannelData(c); for (let i = 0; i < n; i++) out[i] = pcm[i * ch + c] / 32768; }
      playBuffer(ab);
    } else if (codec === 1) {
      if (!adec) {
        adec = new AudioDecoder({
          output: (d) => {
            opusOut++;
            const ab = actx.createBuffer(d.numberOfChannels, d.numberOfFrames, d.sampleRate);
            for (let c = 0; c < d.numberOfChannels; c++) d.copyTo(ab.getChannelData(c), { planeIndex: c, format: "f32-planar" });
            d.close(); playBuffer(ab);
          },
          error: () => { adec = null; audioCodec = "pcm"; audioSent = null; updateAudio(); },
        });
        adec.configure({ codec: "opus", sampleRate: 48000, numberOfChannels: 2 });
      }
      adec.decode(new EncodedAudioChunk({ type: "key", timestamp: dv.getUint32(4, true) * 20000, data }));
      // a decoder that says it knows Opus but gives nothing back (seen on Safari): raw PCM instead
      if (++opusIn === 50 && opusOut === 0) {
        try { adec.close(); } catch { }
        adec = null; audioCodec = "pcm"; audioSent = null; updateAudio();
      }
    }
  }
  $("in-audio").addEventListener("change", () => { audioUnlock(); audioMode = $("in-audio").value; updateAudio(); });
  for (const ev of ["pointerdown", "pointerup", "touchend", "click", "keydown"]) document.addEventListener(ev, audioUnlock, { passive: true, capture: true });
  $("in-quality").addEventListener("input", () => { $("out-quality").textContent = $("in-quality").value; });
  for (const id of ["in-quality", "in-fps", "in-scale", "in-inflight", "in-subsampling", "in-delta", "in-audio"]) $(id).addEventListener("change", pushSettings);
  for (const id of ["in-quality", "in-fps", "in-scale", "in-subsampling"]) $(id).addEventListener("change", showProfile);
  $("in-profile").addEventListener("change", () => useProfile($("in-profile").value));
  showProfile();
  const LOOK_HINTS = {
    sharp: "Nítida amplia a imagem do console sem borrar e realça um pouco as cores.",
    smooth: "Suave amplia com borda macia (pode borrar um pouco).",
    pixel: "Pixels quadrados mostra cada pixel do console como um quadrado.",
    xbr: "Pixel art redesenha as bordas em escada como linhas lisas, sem misturar as cores. Melhor em jogos 2D (GBA, SNES, sprites).",
    fsr: "3D amplia seguindo as bordas e dá um reforço de nitidez. Melhor em jogos 3D (DS, PSP, N64).",
    ia: "IA reconstrói o traço de jogos com cara de desenho. Usa bastante a placa de vídeo deste aparelho: se ficar pesado, o app volta sozinho para 3D.",
  };
  function applyLook() {
    canvas.classList.toggle("pixel", prefs.look === "pixel");
    canvas.classList.toggle("sharp", prefs.look === "sharp");
    $("in-look").value = prefs.look;
    $("row-deblock").classList.toggle("hidden", !FILTERS.has(prefs.look));
    $("look-hint").textContent = (LOOK_HINTS[prefs.look] || "") + (FILTERS.has(prefs.look) ? " Roda só neste aparelho: o console não faz nada a mais." : "");
    renderMs = [];
    if (lastImg && hasFrame) redraw();
  }
  function setLook(v) { prefs.look = v; store.set("look", v); applyLook(); }
  if (!LOOK_HINTS[prefs.look]) prefs.look = "sharp";
  applyLook();
  $("in-look").addEventListener("change", () => setLook($("in-look").value));
  $("in-rtc").checked = prefs.rtc;
  $("in-rtc").addEventListener("change", () => {
    prefs.rtc = $("in-rtc").checked; store.set("rtc2", prefs.rtc);
    if (prefs.rtc) rtcMaybeStart(); else { rtcClose(); send({ t: "rtc_stop" }); }
  });
  $("in-deblock").checked = prefs.deblock;
  $("in-deblock").addEventListener("change", () => { prefs.deblock = $("in-deblock").checked; store.set("deblock", prefs.deblock); if (lastImg && hasFrame) redraw(); });
  $("in-smooth").value = prefs.smooth ? "smooth" : "fast";
  $("in-smooth").addEventListener("change", () => {
    prefs.smooth = $("in-smooth").value === "smooth"; store.set("smooth", prefs.smooth);
    if (!prefs.smooth) { const f = queue.pop(); flushQueue(); if (f) present(f.img, f.w, f.h, f.seq); }
  });
  $("in-hud").checked = prefs.hud;
  $("in-hud").addEventListener("change", () => { prefs.hud = $("in-hud").checked; store.set("hud", prefs.hud); renderStats(); });
  for (const id of ["btn-pad", "mini-pad"]) $(id).addEventListener("click", () => {
    if (pad) { pad.toggle(); syncPad(); }
  });
  $("in-autofs").checked = prefs.autofs;
  $("in-autofs").addEventListener("change", () => { prefs.autofs = $("in-autofs").checked; store.set("autofs", prefs.autofs); });
  $("in-ambient").checked = prefs.ambient;
  $("in-ambient").addEventListener("change", () => {
    prefs.ambient = $("in-ambient").checked; store.set("ambient", prefs.ambient); syncAmbient();
  });
  $("btn-play").addEventListener("click", () => {
    if (playing) stop();
    else { start(); if (prefs.autofs && !isFullscreen()) toggleFullscreen(); }
  });
  $("mini-play").addEventListener("click", () => (playing ? stop() : start()));
  $("in-ctl-only").addEventListener("change", () => setCtlOnly($("in-ctl-only").checked));
  $("ctl-only-pic").addEventListener("click", () => start());
  $("idle-ctl").addEventListener("click", () => setCtlOnly(true));
  $("ctl-only-exit").addEventListener("click", () => setCtlOnly(false));
  $("mini-settings").addEventListener("click", () => $("panel").classList.toggle("hidden"));
  $("mini-exit").addEventListener("click", () => { if (isFullscreen()) toggleFullscreen(); else setImmersive(false); });
  $("btn-settings").addEventListener("click", () => { $("panel").classList.toggle("hidden"); $("saves-panel").classList.add("hidden"); $("chat-panel").classList.add("hidden"); $("room-panel").classList.add("hidden"); });
  $("idle-settings").addEventListener("click", () => $("panel").classList.toggle("hidden"));
  $("idle-main").addEventListener("click", () => {
    if (!(ws && ws.readyState === 1)) { if (launcher) { setTab("console"); $("panel").classList.remove("hidden"); scan(); } else connect(); }
    else if (playing) stop();
    else { start(); if (prefs.autofs && !isFullscreen()) toggleFullscreen(); }
  });
  $("btn-close").addEventListener("click", () => $("panel").classList.add("hidden"));

  // ---- settings tabs: one block at a time ----------------------------------------------
  // A section belongs to a tab by data-tab; sections hidden for other reasons (no console
  // menu, no pad…) stay hidden, and a tab with nothing to show hides itself.
  let tab = store.get("tab", "tela");
  const tabBtns = [...document.querySelectorAll("#panel-tabs .tab")];
  const tabSecs = [...document.querySelectorAll("#panel-body > section[data-tab]")];
  function tabHas(name) { return tabSecs.some((s) => s.dataset.tab === name && !s.classList.contains("hidden")); }
  function setTab(name, remember = true) {
    if (!tabHas(name)) name = (tabBtns.find((b) => tabHas(b.dataset.tab)) || tabBtns[0]).dataset.tab;
    if (remember) { tab = name; store.set("tab", name); }
    for (const b of tabBtns) {
      b.classList.toggle("hidden", !tabHas(b.dataset.tab));
      b.classList.toggle("on", b.dataset.tab === name);
      b.setAttribute("aria-selected", b.dataset.tab === name ? "true" : "false");
    }
    for (const s of tabSecs) s.classList.toggle("off-tab", s.dataset.tab !== name);
    if (remember) $("panel-body").scrollTop = 0;
  }
  for (const b of tabBtns) b.addEventListener("click", () => setTab(b.dataset.tab));
  // sections appear/disappear as the console answers: keep the tab bar in step
  let tabSync = 0;
  function syncTabs() { if (!tabSync) tabSync = requestAnimationFrame(() => { tabSync = 0; setTab(tab, false); }); }
  for (const s of tabSecs) new MutationObserver(syncTabs).observe(s, { attributes: true, attributeFilter: ["class"] });
  setTab(tab, false);
  $("btn-full").addEventListener("click", toggleFullscreen);
  // Immersive = only the game on screen (+ a control strip that fades in on
  // activity). Used in real fullscreen, in the installed app and as a fallback
  // where the Fullscreen API is missing (iPhone, some iPad versions).
  function isFullscreen() { return !!(document.fullscreenElement || document.webkitFullscreenElement); }
  function setImmersive(on) {
    document.body.classList.toggle("immersive", on);
    $("panel").classList.add("hidden");
    $("room-panel").classList.add("hidden");
    if (on) pokeMini();
    syncAmbient();
    setTimeout(layout, 60);
  }
  function toggleFullscreen() {
    const el = document.documentElement;
    if (isFullscreen()) { (document.exitFullscreen || document.webkitExitFullscreen).call(document); return; }
    const req = el.requestFullscreen || el.webkitRequestFullscreen;
    if (req) {
      try {
        const r = req.call(el, { navigationUI: "hide" });
        if (r && r.catch) r.catch(() => setImmersive(!document.body.classList.contains("immersive")));
      } catch { setImmersive(!document.body.classList.contains("immersive")); }
    } else setImmersive(!document.body.classList.contains("immersive"));
  }
  function onFsChange() { setImmersive(isFullscreen() || (standalone && !phone)); }
  document.addEventListener("fullscreenchange", onFsChange);
  document.addEventListener("webkitfullscreenchange", onFsChange);
  let miniTimer = null;
  function pokeMini() {
    if (!document.body.classList.contains("immersive")) return;
    document.body.classList.add("show-mini");
    clearTimeout(miniTimer);
    miniTimer = setTimeout(() => document.body.classList.remove("show-mini"), 2500);
  }
  document.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") pokeMini(); });
  document.addEventListener("pointerdown", pokeMini);
  window.addEventListener("resize", () => setTimeout(() => { applyRotation(); syncAdjust(); }, 50));
  document.addEventListener("keyup", (e) => { if (pad && !(e.target.tagName === "INPUT" || e.target.tagName === "SELECT")) pad.key(e, false); });
  document.addEventListener("keydown", (e) => {
    if (pad && pad.capturing) { pad.key(e, true); return; }   // choosing a key in the settings
    if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
    // chat shortcut: the keyboard stops being a controller and types in the chat until Enter/Esc
    if (pad && pad.isChatKey(e) && !e.repeat && window.SBroom) { e.preventDefault(); pad.releaseAll(); SBroom.typeChat(); return; }
    if (pad && (playing || ctlOnly) && pad.key(e, true)) return;  // a key of the console's buttons
    if (e.key === "f" || e.key === "F" || e.key === "F11") { e.preventDefault(); toggleFullscreen(); }
    else if (e.key === "s" || e.key === "S") $("panel").classList.toggle("hidden");
    else if (e.key === "Escape" && document.body.classList.contains("immersive")) document.body.classList.remove("immersive");
  });

  // Pause streaming while the tab is hidden: saves console CPU and battery.
  document.addEventListener("visibilitychange", () => {
    if (ctlOnly) return;  // controller only: keeps working in the background
    if (document.hidden) { if (playing) { send({ t: "stop" }); setPlaying(false); wantPlay = true; } }
    else if (wantPlay && ws && ws.readyState === 1) start();
  });
  async function requestWakeLock() {
    try { if ("wakeLock" in navigator && !wakeLock) wakeLock = await navigator.wakeLock.request("screen"); } catch { /* optional */ }
  }
  function releaseWakeLock() { if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; } }

  // ---- input -------------------------------------------------------------------------------
  // Map a client point to framebuffer-normalised coordinates (undo view rotation).
  function toFb(clientX, clientY) {
    const r = canvas.getBoundingClientRect();
    const u = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
    const v = Math.min(1, Math.max(0, (clientY - r.top) / r.height));
    let p;
    switch (rotation) {
      case 90: p = [v, 1 - u]; break;
      case 180: p = [1 - u, 1 - v]; break;
      case 270: p = [1 - v, u]; break;
      default: p = [u, v];
    }
    return p;
  }
  const round4 = (x) => Math.round(x * 10000) / 10000;
  function sendInput(m) { if (!guest && touchOk && playing) send({ t: "input", ...m }); }

  // Throttle high-rate moves to ~125 Hz, always delivering the latest point.
  let moveTimer = null, pendingMove = null, lastMoveT = 0;
  function sendMove(m) {
    const now = performance.now();
    if (now - lastMoveT >= 8) { lastMoveT = now; sendInput(m); pendingMove = null; return; }
    pendingMove = m;
    if (!moveTimer) moveTimer = setTimeout(() => { moveTimer = null; if (pendingMove) { lastMoveT = performance.now(); sendInput(pendingMove); pendingMove = null; } }, 8);
  }

  let active = null; // {id} of the finger/mouse button that is down
  function releaseAll() {
    if (!active) return;
    sendInput({ kind: "touch", action: "up", x: 0, y: 0 });
    active = null;
  }

  canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  canvas.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    if (adjusting()) return; // handled by the stage (move/resize the image)
    if (active && active.id !== e.pointerId) return; // single touch point
    if (e.pointerType === "mouse" && e.button !== 0) return;
    canvas.setPointerCapture(e.pointerId);
    const [x, y] = toFb(e.clientX, e.clientY);
    active = { id: e.pointerId };
    sendInput({ kind: "touch", action: "down", x: round4(x), y: round4(y) });
  });
  canvas.addEventListener("pointermove", (e) => {
    if (adjusting() || !active || active.id !== e.pointerId) return;
    const evs = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
    const last = evs.length ? evs[evs.length - 1] : e;
    const [x, y] = toFb(last.clientX, last.clientY);
    sendMove({ kind: "touch", action: "move", x: round4(x), y: round4(y) });
  });
  function pointerEnd(e) {
    if (!active || active.id !== e.pointerId) return;
    const [x, y] = toFb(e.clientX, e.clientY);
    sendInput({ kind: "touch", action: "up", x: round4(x), y: round4(y) });
    active = null;
  }
  canvas.addEventListener("pointerup", pointerEnd);
  canvas.addEventListener("pointercancel", pointerEnd);
  canvas.addEventListener("wheel", (e) => e.preventDefault(), { passive: false });
  // Block page gestures everywhere outside the settings list: no scrolling,
  // rubber-band, pinch-zoom or double-tap zoom while playing on the iPad.
  const scrollable = (t) => t.closest && t.closest(".panel-body, input[type=range], select, body.phone-land #bar");
  document.addEventListener("gesturestart", (e) => e.preventDefault());
  document.addEventListener("touchmove", (e) => { if (!scrollable(e.target) || e.touches.length > 1) e.preventDefault(); }, { passive: false });
  document.addEventListener("dblclick", (e) => e.preventDefault());
  // A back swipe in the browser (iPad edge gesture) must not leave the app
  // mid-game: keep one history entry of our own and swallow the "back".
  if (!standalone && history.pushState) {
    history.replaceState({ sb: 0 }, "");
    history.pushState({ sb: 1 }, "");
    window.addEventListener("popstate", () => {
      history.pushState({ sb: 1 }, "");
      if (adjusting()) setAdjust(false);
      else if (!$("panel").classList.contains("hidden")) $("panel").classList.add("hidden");
      else pokeMini();
    });
  }

  // ---- "Ajustar imagem": drag to move, pinch / wheel to resize, rotate --------
  function syncAdjust() {
    if (!adjusting()) return;
    const v = view(), z = Math.round(v.zoom * 100);
    for (const b of document.querySelectorAll("#seg-fit button")) b.classList.toggle("on", b.dataset.v === v.fit);
    $("adj-rot").textContent = (v.rot === "auto" ? "Auto · " : "") + effectiveRotation() + "°";
    $("adj-zoom").value = String(z);
    $("out-zoom").textContent = z + "%";
    $("adj-orient").textContent = orient() === "portrait" ? "Salvo para a tela em pé" : "Salvo para a tela deitada";
  }
  function setAdjust(on) {
    if (on && document.body.classList.contains("idle")) return;
    document.body.classList.toggle("adjusting", on);
    $("panel").classList.add("hidden");
    if (on) { releaseAll(); if (pad) pad.releaseAll(); syncAdjust(); }
    layout();
  }
  function changeView(patch) {
    Object.assign(view(), patch);
    applyRotation(); saveView(); syncAdjust();
  }
  for (const b of document.querySelectorAll("#seg-fit button")) b.addEventListener("click", () => changeView({ fit: b.dataset.v, zoom: 1, x: 0, y: 0 }));
  $("adj-rot-l").addEventListener("click", () => changeView({ rot: (effectiveRotation() + 270) % 360 }));
  $("adj-rot-r").addEventListener("click", () => changeView({ rot: (effectiveRotation() + 90) % 360 }));
  $("adj-zoom").addEventListener("input", () => changeView({ zoom: +$("adj-zoom").value / 100 }));
  $("adj-reset").addEventListener("click", () => changeView({ fit: "contain", rot: "auto", zoom: 1, x: 0, y: 0 }));
  $("adj-done").addEventListener("click", () => setAdjust(false));
  for (const id of ["btn-adjust", "mini-adjust", "panel-adjust"]) $(id).addEventListener("click", () => setAdjust(!adjusting()));

  const clampZoom = (z) => Math.max(0.3, Math.min(4, z));
  const pts = new Map(); // pointerId -> {x, y}
  let gesture = null, lastTap = 0;
  const stage = $("stage");
  const onSheet = (e) => e.target.closest && e.target.closest("#adjust");
  function gestureStart() {
    const v = view(), p = [...pts.values()];
    gesture = {
      st: stage.getBoundingClientRect(), zoom: v.zoom, x: v.x, y: v.y,
      mid: p.length > 1 ? [(p[0].x + p[1].x) / 2, (p[0].y + p[1].y) / 2] : [p[0].x, p[0].y],
      dist: p.length > 1 ? Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y) : 0,
    };
  }
  stage.addEventListener("pointerdown", (e) => {
    if (!adjusting() || onSheet(e)) return;
    e.preventDefault();
    if (stage.setPointerCapture) try { stage.setPointerCapture(e.pointerId); } catch { /* synthetic */ }
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 1) { // double tap = back to the centre at 100%
      const now = performance.now();
      if (now - lastTap < 300) { lastTap = 0; pts.clear(); gesture = null; changeView({ zoom: 1, x: 0, y: 0 }); return; }
      lastTap = now;
    }
    gestureStart();
  });
  stage.addEventListener("pointermove", (e) => {
    if (!adjusting() || !gesture || !pts.has(e.pointerId)) return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const p = [...pts.values()], g = gesture, v = view();
    const mid = p.length > 1 ? [(p[0].x + p[1].x) / 2, (p[0].y + p[1].y) / 2] : [p[0].x, p[0].y];
    if (Math.hypot(mid[0] - g.mid[0], mid[1] - g.mid[1]) > 8) lastTap = 0;
    if (p.length > 1 && g.dist > 0) v.zoom = clampZoom(g.zoom * Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y) / g.dist);
    v.x = g.x + (mid[0] - g.mid[0]) / g.st.width;
    v.y = g.y + (mid[1] - g.mid[1]) / g.st.height;
    layout(); syncAdjust();
  });
  function gestureEnd(e) {
    if (!pts.delete(e.pointerId)) return;
    saveView();
    if (pts.size) gestureStart(); else gesture = null;
  }
  stage.addEventListener("pointerup", gestureEnd);
  stage.addEventListener("pointercancel", gestureEnd);
  stage.addEventListener("wheel", (e) => {
    if (!adjusting() || onSheet(e)) return;
    e.preventDefault();
    const v = view();
    v.zoom = clampZoom(v.zoom * Math.exp(-e.deltaY * 0.0015));
    layout(); saveView(); syncAdjust();
  }, { passive: false });

  // ---- console configuration (server /api/config) ------------------------------------------
  function apiUrl(path) { return `${location.protocol === "https:" ? "https:" : "http:"}//${host}${path}`; }
  async function api(path, body) {
    const r = await fetch(apiUrl(path), {
      method: body ? "POST" : "GET", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-ScreenBridge-Token": token || "", "X-ScreenBridge-Key": pinKey() },
      body: body ? JSON.stringify(body) : undefined,
    });
    const j = await r.json();
    if (!j.ok) throw new Error(j.error || j.message || r.status);
    return j;
  }
  window.SB = { send, store, host: () => host, isGuest: () => guest, leave() { leftRoom = true; },
    frame: (buf) => onFrame(buf), setLive(on) { liveOn = !!on; if (!on) compSeq = -1; },
    openPanel(name) { setTab(name); $("panel").classList.remove("hidden"); $("saves-panel").classList.add("hidden"); $("chat-panel").classList.add("hidden"); $("room-panel").classList.add("hidden"); },
    toast: (t) => toast(t), name: () => (info && info.name) || "R36S",
    chatKey: () => (pad && pad.keyboard && pad.chatKey ? window.SBPad.keyName(pad.chatKey) : ""),
    releaseKeys: () => { if (pad) pad.releaseAll(); } };
  window.SBapi = { url: apiUrl, headers: () => ({ "X-ScreenBridge-Token": token || "", "X-ScreenBridge-Key": pinKey() }),
    launcher: () => launcher, get: (p) => api(p), post: (p, b) => api(p, b) };
  function cfgStatus(msg) { $("cfg-status").textContent = msg || ""; }
  function fillSelect(sel, options, value, customLabel) {
    sel.innerHTML = "";
    for (const [k, label] of Object.entries(options)) {
      const o = document.createElement("option"); o.value = k; o.textContent = label; sel.appendChild(o);
    }
    if (!(value in options)) { const o = document.createElement("option"); o.value = value; o.textContent = customLabel || "Personalizado"; sel.appendChild(o); }
    sel.value = value;
  }
  async function loadConfig(doneMsg) {
    try {
      const c = await api("/api/config");
      fillSelect($("cfg-preset"), c.presets, c.profile.preset);
      if (c.themes && c.ui) {
        const opts = {};
        for (const [ap, apLabel] of Object.entries(c.appearances)) for (const [t, tLabel] of Object.entries(c.themes)) opts[`${t}:${ap}`] = `${tLabel} · ${apLabel}`;
        fillSelect($("cfg-theme"), opts, `${c.ui.theme}:${c.ui.appearance}`);
      }
      $("cfg-autostart").checked = !!c.autostart;
      loadPin();
      $("cfg-autostart").disabled = !(c.platform && c.platform.systemd);
      $("cfg-raw").value = c.raw;
      $("cfg-path").textContent = `${c.path} · ${c.platform ? c.platform.name : ""}`;
      $("sec-console").classList.remove("hidden");
      loadConnection();
      loadMyPic();
      if (doneMsg) cfgStatus(doneMsg);
    } catch (e) { $("sec-console").classList.add("hidden"); }
  }
  // ---- "Minha foto": the profile picture friends see (cut square, 160 px, sent once) ---------
  async function loadMyPic() {
    try {
      const r = await api("/api/friends/avatar");
      const img = $("me-pic");
      if (r.png) img.src = "data:image/png;base64," + r.png;
      else if (r.ref && r.ref.startsWith("preset:")) img.src = "avatars/" + r.ref.slice(7) + ".png";
      else img.removeAttribute("src");
      $("me-pic-clear").classList.toggle("hidden", !r.ref);
    } catch (e) { $("me-pic-box").classList.add("hidden"); }
  }
  function squarePic(file) {
    return new Promise((ok, no) => {
      const url = URL.createObjectURL(file);
      const im = new Image();
      im.onload = () => {
        const S = 160, side = Math.min(im.naturalWidth, im.naturalHeight);
        const cv = document.createElement("canvas"); cv.width = cv.height = S;
        cv.getContext("2d").drawImage(im, (im.naturalWidth - side) / 2, (im.naturalHeight - side) / 2, side, side, 0, 0, S, S);
        URL.revokeObjectURL(url);
        let data = cv.toDataURL("image/png");
        if (data.length > 120000) data = cv.toDataURL("image/jpeg", 0.85);   // photos: smaller as JPEG
        ok(data.split(",")[1]);
      };
      im.onerror = () => { URL.revokeObjectURL(url); no(new Error("imagem")); };
      im.src = url;
    });
  }
  $("me-pic-file").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!f) return;
    try {
      await api("/api/friends/avatar", { png: await squarePic(f) });
      toast("Foto trocada. Seus amigos já veem.");
      loadMyPic();
    } catch (err) { toast("Não deu para usar essa imagem"); }
  });
  $("me-pic-clear").addEventListener("click", async () => {
    try { await api("/api/friends/avatar", { clear: true }); loadMyPic(); } catch (err) {}
  });
  async function cfgApply(body, okMsg) {
    cfgStatus("Aplicando…");
    try {
      const r = await api("/api/config", body);
      cfgStatus(r.restart ? "Reiniciando o servidor…" : okMsg || "Aplicado.");
      setTimeout(() => loadConfig(r.restart ? "Pronto. Configuração aplicada." : ""), r.restart ? 2500 : 200);
    } catch (e) { cfgStatus("Erro: " + e.message); }
  }
  // ---- connection: Wi-Fi (default), network cable, USB cable (console menu only) ----------
  const BADGES = { active: "Em uso", chosen: "Escolhido", ready: "Pronto", possible: "Possível", unavailable: "Indisponível" };
  function renderConnection(c) {
    const list = $("conn-list");
    list.innerHTML = "";
    for (const o of c.options || []) {
      const row = document.createElement("div");
      row.className = "conn-opt " + o.state;
      const top = document.createElement("div"); top.className = "conn-top";
      const name = document.createElement("b"); name.textContent = o.label;
      const badge = document.createElement("span"); badge.className = "badge " + o.state; badge.textContent = BADGES[o.state] || o.state;
      top.append(name, badge);
      const detail = document.createElement("div"); detail.className = "muted small"; detail.textContent = o.detail;
      row.append(top, detail);
      if (!["active", "chosen", "unavailable"].includes(o.state)) {
        if (o.id === "usb" || o.id === "hotspot") {
          const n = document.createElement("div"); n.className = "small";
          n.textContent = o.id === "usb" ? "Ative no console: menu do ScreenBridge → Conexão → Cabo USB."
            : "Ative no console: menu do ScreenBridge → Conexão → Rede do console. Ele mostra um QR code para o iPad/celular entrar na rede.";
          row.append(n);
        } else {
          const b = document.createElement("button"); b.className = "btn"; b.textContent = "Usar " + o.label;
          b.addEventListener("click", () => setConnection(o.id));
          row.append(b);
        }
      }
      list.append(row);
    }
    if (c.message) { const p = document.createElement("p"); p.className = "hint"; p.textContent = c.message; list.append(p); }
  }
  async function loadConnection() {
    try { renderConnection(await api("/api/connection")); } catch { $("conn-list").textContent = ""; }
  }
  async function setConnection(mode) {
    cfgStatus("Aplicando…");
    try { const r = await api("/api/connection", { mode }); cfgStatus(r.message); renderConnection({ ...r, message: r.status_message }); }
    catch (e) { cfgStatus("Erro: " + e.message); }
  }
  $("cfg-preset").addEventListener("change", () => cfgApply({ preset: $("cfg-preset").value }, "Perfil aplicado."));
  $("cfg-theme").addEventListener("change", () => {
    const [theme, appearance] = $("cfg-theme").value.split(":");
    cfgApply({ set: { ui: { theme, appearance } } }, "Tema do console aplicado.");
  });
  async function loadPin() {
    try {
      const p = await api("/api/pairing");
      $("cfg-pin").checked = !!p.enabled;
      $("cfg-pin-row").classList.toggle("hidden", !p.enabled);
      $("cfg-pin-hint").textContent = p.enabled
        ? `Ligado: o PIN aparece no console (Ports › ScreenBridge). ${p.devices} aparelho(s) já entraram com ele.`
        : "Ligado, cada PC/iPad novo digita uma vez o PIN que aparece no console (Ports › ScreenBridge). Este aparelho continua entrando.";
    } catch (e) { /* older console: no PIN */ $("cfg-pin").closest("label").classList.add("hidden"); }
  }
  async function pinApply(body, okMsg) {
    cfgStatus("Aplicando…");
    try {
      const r = await api("/api/pairing", { ...body, device: deviceName() });
      if (r.key) store.set("pinkey:" + host, r.key);
      cfgStatus(okMsg);
      connect();  // with the new key (the console closed connections without one)
    } catch (e) { cfgStatus("Erro: " + e.message); loadPin(); }
  }
  $("cfg-pin").addEventListener("change", () => {
    const on = $("cfg-pin").checked;
    pinApply({ enabled: on }, on ? "PIN ligado. Veja o número no console: Ports › ScreenBridge." : "PIN desligado.");
  });
  $("cfg-pin-new").addEventListener("click", () => {
    if (!confirm("Trocar o PIN? Todos os outros aparelhos vão precisar digitar o PIN novo.")) return;
    pinApply({ change_pin: true }, "PIN trocado. Veja o novo no console: Ports › ScreenBridge.");
  });
  $("cfg-autostart").addEventListener("change", async () => {
    cfgStatus("…");
    try { const r = await api("/api/autostart", { enabled: $("cfg-autostart").checked }); cfgStatus(r.message); }
    catch (e) { cfgStatus("Erro: " + e.message); loadConfig(); }
  });
  $("cfg-restart").addEventListener("click", async () => { try { await api("/api/restart", {}); cfgStatus("Reiniciando…"); } catch (e) { cfgStatus("Erro: " + e.message); } });
  $("cfg-advanced").addEventListener("click", () => $("cfg-raw-box").classList.toggle("hidden"));
  $("cfg-save").addEventListener("click", async () => {
    $("cfg-raw-status").textContent = "Salvando…";
    try { await api("/api/config", { raw: $("cfg-raw").value }); $("cfg-raw-status").textContent = "Salvo. Reiniciando…"; }
    catch (e) { $("cfg-raw-status").textContent = "Erro: " + e.message; }
  });

  // ---- device discovery (desktop launcher only) ---------------------------------------------
  let devices = [];
  function renderDevices() {
    const list = $("device-list");
    if (!launcher) { $("sec-devices").classList.add("hidden"); return; }
    list.innerHTML = "";
    if (!devices.length) list.innerHTML = '<p class="hint">Nenhum console encontrado ainda.</p>';
    for (const d of devices) {
      const el = document.createElement("div");
      const h = `${d.ip}:${d.port}`;
      el.className = "device" + (h === host ? " active" : "");
      el.innerHTML = `<div><b></b><br><small></small></div><span>${h === host ? "✓" : "Conectar"}</span>`;
      el.querySelector("b").textContent = d.name || d.hostname;
      el.querySelector("small").textContent = `${h} · v${d.version}`;
      el.addEventListener("click", () => { host = h; connect(); });
      list.appendChild(el);
    }
  }
  // "Abrir no iPad/celular por este PC": the launcher relays a port of this PC to the console
  function showShare(st) {
    const b = $("btn-share").querySelector("span");
    if (st && st.on) {
      b.textContent = "Parar de repassar";
      $("share-hint").textContent = `No iPad/celular, abra no Safari ou Chrome: ${st.urls.join("  ou  ")}  ` +
        "(o PC precisa ficar com este app aberto; se o Windows perguntar sobre o firewall, permita em Rede privada).";
    } else {
      b.textContent = "Abrir no iPad/celular por este PC";
    }
  }
  $("btn-share").addEventListener("click", async () => {
    try {
      const on = $("btn-share").querySelector("span").textContent.startsWith("Parar");
      if (!on && !host) { $("share-hint").textContent = "Escolha o console primeiro."; return; }
      const r = await fetch("/api/share", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(on ? { on: false } : { host }) });
      const st = await r.json();
      if (st.error) throw new Error(st.error);
      showShare(st);
    } catch (e) { $("share-hint").textContent = "Não foi possível: " + e.message; }
  });
  async function loadShare() { try { showShare(await (await fetch("/api/share", { cache: "no-store" })).json()); } catch { /* old launcher */ } }

  async function scan() {
    if (!launcher) return;
    $("scan-status").textContent = "Procurando…";
    try {
      const r = await fetch("/api/discover", { cache: "no-store" });
      devices = await r.json();
      $("scan-status").textContent = devices.length ? `${devices.length} encontrado(s)` : "Nada encontrado — digite o IP.";
    } catch { $("scan-status").textContent = "Falha na busca"; }
    renderDevices();
    if (!host && devices.length) { host = `${devices[0].ip}:${devices[0].port}`; connect(); }
  }
  $("btn-scan").addEventListener("click", scan);
  $("btn-connect").addEventListener("click", () => {
    let h = $("host-input").value.trim().replace(/^https?:\/\//, "").replace(/\/.*$/, "");
    if (!h) return;
    if (!/:\d+$/.test(h)) h += ":8090";
    host = h; connect();
  });

  // ---- new version of the PC app (desktop launcher only) ----------------------------------------
  // The launcher checks GitHub's latest.json; the Windows app replaces itself in its own folder
  // and opens again, so the PC never ends up with several versions side by side.
  async function checkPcUpdate() {
    let u;
    try { u = await (await fetch("/api/update", { cache: "no-store" })).json(); } catch { return; /* old launcher */ }
    if (!u || !u.newer) return;
    $("pc-update").classList.remove("hidden");
    $("pc-update-text").textContent = `Nova versão do app do PC: ${u.latest} (esta é a ${u.current}).` +
      (u.can_install ? "" : " Baixe o novo pacote na página da versão.");
    $("pc-update-page").href = u.page;
    $("btn-pc-update").classList.toggle("hidden", !u.can_install);
    toast(`Nova versão do app do PC: ${u.latest}. Atualize em ⚙ › Console.`);
  }
  $("btn-pc-update").addEventListener("click", async () => {
    const b = $("btn-pc-update");
    b.disabled = true;
    $("pc-update-text").textContent = "Baixando e conferindo a nova versão…";
    try {
      const r = await (await fetch("/api/update", { method: "POST" })).json();
      if (!r.ok) throw new Error(r.error || "falhou");
      // the download runs in the app's background; follow it until the app closes to swap
      for (;;) {
        await new Promise((ok) => setTimeout(ok, 1000));
        let u;
        try { u = await (await fetch("/api/update", { cache: "no-store" })).json(); } catch {
          $("pc-update-text").textContent = "Pronto. O app fechou para trocar os arquivos e abre de novo já atualizado.";
          return;
        }
        if (u.error) throw new Error(u.error);
        if (!u.busy) throw new Error("parou sem terminar");
        const pct = u.total ? ` ${Math.floor((u.done / u.total) * 100)}%` : "";
        $("pc-update-text").textContent = u.stage === "baixando"
          ? `Baixando e conferindo a nova versão…${pct}` : "Pronto. O app vai fechar e abrir de novo já atualizado.";
      }
    } catch (e) {
      b.disabled = false;
      $("pc-update-text").textContent = "Não deu para atualizar: " + e.message + ". O app continua na versão atual.";
    }
  });

  // ---- boot ------------------------------------------------------------------------------------
  async function boot() {
    buildThemePickers();
    if (standalone && !phone) setImmersive(true);
    if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("sw.js").catch(() => {});
    try {
      const r = await fetch("/api/launcher", { cache: "no-store" });
      if (r.ok) launcher = true;
    } catch { /* served by the console itself */ }
    if (!launcher && !host) host = location.host;
    if (launcher) {
      loadShare();
      checkPcUpdate();
      setInterval(() => fetch("/api/launcher", { cache: "no-store" }).catch(() => {}), 15000); // "still open" for the launcher
      $("sec-devices").classList.remove("hidden");
      host = host || store.get("lastHost", "");
      if (host) $("host-input").value = host;
      if (!host) { setTab("console"); $("panel").classList.remove("hidden"); }
      scan();
    } else renderDevices();
    if (qs.get("token")) store.set("token", token);
    layout();
    connect();
  }
  boot();
})();
