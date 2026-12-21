/* ScreenBridge online room: invite friends with a link, see who is here.
 *
 * Owner (her PC/phone): settings › Sala turns the public address on (Tailscale
 * Funnel on the console), shows the room PIN and copies an invite message with
 * the link, ready for WhatsApp/Telegram. "Na sala" lists everyone, with a
 * button to disconnect a guest.
 * Guest (opened the link): types the PIN, a nickname and picks a photo or a
 * character (kept on this device), and plays as the next free player.
 */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const SB = window.SB;
  if (!SB) return;
  const store = SB.store;

  // ---- the invite in the address (#sala=TOKEN): kept, then taken out of the address bar ----
  const m = location.hash.match(/sala=([\w-]{8,64})/);
  const fromLink = !!m;   // false: the invite kept on this device from an earlier link
  if (m) {
    store.set("invite", m[1]);
    try { history.replaceState(null, "", location.pathname + location.search); } catch { /* old browser */ }
  }

  // ---- profile: nickname + photo or character, kept on this device ------------------------
  const CHARS = ["🐱", "🐶", "🦊", "🐼", "🐸", "🐵", "🦄", "🐙", "👾", "🤖", "👻", "🍄"];
  const COLORS = ["ametista", "rubi", "safira", "esmeralda", "ambar", "grafite"];
  const profile = Object.assign({ nick: "", avatar: null }, store.get("profile", {}));
  if (!profile.avatar) profile.avatar = { emoji: CHARS[Math.floor(Math.random() * CHARS.length)], color: COLORS[Math.floor(Math.random() * 4)] };
  function saveProfile() { store.set("profile", profile); }

  function paintAvatar(el, av, nick) {
    el.textContent = "";
    el.style.backgroundImage = "";
    el.dataset.color = (av && av.color) || "grafite";
    if (av && av.img) { el.style.backgroundImage = `url("${av.img}")`; el.classList.add("photo"); return; }
    el.classList.remove("photo");
    el.textContent = (av && av.emoji) || ((nick || "?").trim()[0] || "?").toUpperCase();
  }

  // Character grid + "Foto". A photo opens the framer (drag + size) and is kept as a small JPEG.
  function buildPicker(box, onPick) {
    box.textContent = "";
    for (const ch of CHARS) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "avatar"; b.textContent = ch; b.dataset.color = profile.avatar.color || "ametista";
      b.addEventListener("click", () => onPick({ emoji: ch, color: nextColor(ch) }));
      box.appendChild(b);
    }
    const f = document.createElement("button");
    f.type = "button"; f.className = "avatar photo-btn"; f.textContent = "Foto"; f.title = "Usar uma foto deste aparelho";
    f.addEventListener("click", () => { pickTarget = onPick; $("avatar-file").click(); });
    box.appendChild(f);
  }
  function nextColor(ch) { return COLORS[(CHARS.indexOf(ch) + 2) % 4]; }
  let pickTarget = null;
  const VIEW = 240;
  let cropSrc = null, cropS = 1, cropX = 0, cropY = 0, cropMin = 1, cropMax = 1, cropDone = null;
  const cropView = $("avatar-view");
  const cropCtx = cropView.getContext("2d");

  function cropCover() { return VIEW / Math.min(cropSrc.width, cropSrc.height); }
  function cropContain() { return VIEW / Math.hypot(cropSrc.width, cropSrc.height); }
  function cropSlider(scale) {
    if (cropMax <= cropMin) return 0;
    return Math.round((scale - cropMin) / (cropMax - cropMin) * 1000);
  }
  function cropClamp() {
    const w = cropSrc.width * cropS, h = cropSrc.height * cropS;
    cropX = Math.min(VIEW / 2, Math.max(VIEW / 2 - w, cropX));
    cropY = Math.min(VIEW / 2, Math.max(VIEW / 2 - h, cropY));
  }
  function cropPaint() {
    cropCtx.fillStyle = "#16161c";
    cropCtx.fillRect(0, 0, VIEW, VIEW);
    cropCtx.drawImage(cropSrc, cropX, cropY, cropSrc.width * cropS, cropSrc.height * cropS);
  }
  function cropScale(next) {
    const cx = VIEW / 2, cy = VIEW / 2;
    const ix = (cx - cropX) / cropS, iy = (cy - cropY) / cropS;
    cropS = Math.min(cropMax, Math.max(cropMin, next));
    cropX = cx - ix * cropS;
    cropY = cy - iy * cropS;
    cropClamp();
    cropPaint();
  }
  function closeCrop() {
    $("avatar-crop").classList.add("hidden");
    cropSrc = null;
    cropDone = null;
  }
  function openCrop(src, done) {
    cropSrc = src;
    cropDone = done;
    cropMin = cropContain();
    cropMax = Math.max(cropCover() * 3, cropMin);
    cropS = Math.min(cropMax, Math.max(cropMin, cropCover()));
    cropX = (VIEW - src.width * cropS) / 2;
    cropY = (VIEW - src.height * cropS) / 2;
    cropClamp();
    $("avatar-zoom").value = String(cropSlider(cropS));
    cropPaint();
    $("avatar-crop").classList.remove("hidden");
  }
  function exportCrop() {
    const out = document.createElement("canvas");
    out.width = out.height = 96;
    const ctx = out.getContext("2d");
    const k = 96 / VIEW;
    ctx.fillStyle = "#16161c";
    ctx.fillRect(0, 0, 96, 96);
    ctx.drawImage(cropSrc, cropX * k, cropY * k, cropSrc.width * cropS * k, cropSrc.height * cropS * k);
    let q = 0.82, url = out.toDataURL("image/jpeg", q);
    while (url.length > 20000 && q > 0.3) { q -= 0.12; url = out.toDataURL("image/jpeg", q); }
    return url;
  }

  $("avatar-zoom").addEventListener("input", () => {
    if (!cropSrc) return;
    cropScale(cropMin + ($("avatar-zoom").value / 1000) * (cropMax - cropMin));
  });
  $("avatar-crop-cancel").addEventListener("click", closeCrop);
  $("avatar-crop-ok").addEventListener("click", () => {
    if (!cropSrc || !cropDone) { closeCrop(); return; }
    const done = cropDone;
    const url = exportCrop();
    closeCrop();
    done({ img: url });
  });
  $("avatar-crop").addEventListener("keydown", (e) => { if (e.key === "Escape") closeCrop(); });
  {
    const stage = $("avatar-stage");
    let drag = null;
    stage.addEventListener("pointerdown", (e) => {
      if (!cropSrc || e.button) return;
      drag = { id: e.pointerId, x: e.clientX, y: e.clientY };
      stage.setPointerCapture(e.pointerId);
    });
    stage.addEventListener("pointermove", (e) => {
      if (!drag || e.pointerId !== drag.id) return;
      cropX += e.clientX - drag.x;
      cropY += e.clientY - drag.y;
      drag.x = e.clientX;
      drag.y = e.clientY;
      cropClamp();
      cropPaint();
    });
    const end = (e) => { if (drag && e.pointerId === drag.id) drag = null; };
    stage.addEventListener("pointerup", end);
    stage.addEventListener("pointercancel", end);
    stage.addEventListener("wheel", (e) => {
      if (!cropSrc) return;
      e.preventDefault();
      cropScale(cropS * (e.deltaY < 0 ? 1.08 : 1 / 1.08));
      $("avatar-zoom").value = String(cropSlider(cropS));
    }, { passive: false });
  }

  $("avatar-file").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file || !pickTarget) return;
    try {
      const bmp = await createImageBitmap(file);
      const fit = Math.min(1, 900 / Math.max(bmp.width, bmp.height));
      const src = document.createElement("canvas");
      src.width = Math.max(1, Math.round(bmp.width * fit));
      src.height = Math.max(1, Math.round(bmp.height * fit));
      src.getContext("2d").drawImage(bmp, 0, 0, src.width, src.height);
      if (bmp.close) bmp.close();
      openCrop(src, pickTarget);
    } catch { SB.toast("Não deu para abrir essa imagem."); }
  });

  function setAvatar(av) {
    profile.avatar = av; saveProfile();
    paintAvatar($("me-avatar"), av, profile.nick); paintAvatar($("join-avatar"), av, profile.nick);
    sendProfile();
  }
  function sendProfile() {
    if (joined || !SB.isGuest()) SB.send({ t: "profile", nick: profile.nick, avatar: profile.avatar });
  }

  // ---- guest: the join form ----------------------------------------------------------------
  let joined = false;
  function showJoin(msg) {
    joined = false;
    $("join").classList.remove("hidden");
    $("join-title").textContent = `Entrar na sala de ${msg.name || "R36S"}`;
    paintAvatar($("join-avatar"), profile.avatar, profile.nick);
    buildPicker($("join-picker"), setAvatar);
    if (!$("join-nick").value) $("join-nick").value = profile.nick || "";
    const err = msg.error === "wrong" ? `PIN errado. ${msg.left} tentativa(s) antes de uma pausa.`
      : msg.error === "wait" || msg.wait ? `Muitas tentativas. Tente de novo em ${msg.wait} s.`
      : msg.error === "invite" ? (fromLink ? "Este convite venceu ou não vale mais. Peça um link novo."
        : "O convite guardado neste aparelho já venceu. Abra o link novo inteiro (com #sala=…) ou leia o QR da Sala online no console.")
      : msg.error === "full" || msg.full ? "A sala está cheia agora. Tente daqui a pouco."
      : msg.error === "nick" ? "Escreva um apelido." : "";
    $("join-err").textContent = err;
    if (msg.error === "invite") store.set("invite", "");   // a dead invite is not tried again
    if (msg.error === "wrong") { $("join-pin").value = ""; $("join-pin").focus(); }
    else if (!$("join-nick").value) $("join-nick").focus();
    if (!store.get("invite", "")) $("join-err").textContent = err || "Abra o link do convite que mandaram para você.";
  }
  $("join-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const nick = $("join-nick").value.trim().slice(0, 20);
    const pin = $("join-pin").value.replace(/\D/g, "");
    if (!nick) { $("join-err").textContent = "Escreva um apelido."; $("join-nick").focus(); return; }
    if (pin.length !== 4) { $("join-err").textContent = "O PIN tem 4 números."; $("join-pin").focus(); return; }
    profile.nick = nick; saveProfile();
    $("join-err").textContent = "Conferindo…";
    SB.send({ t: "room_join", invite: store.get("invite", ""), pin, nick, avatar: profile.avatar });
  });
  $("join-pin").addEventListener("input", () => {
    const v = $("join-pin").value.replace(/\D/g, "").slice(0, 4);
    if (v !== $("join-pin").value) $("join-pin").value = v;
  });
  $("join-avatar").addEventListener("click", () => $("join-picker").classList.toggle("hidden"));

  // ---- everyone: own profile in settings › Sala ---------------------------------------------
  $("me-nick").value = profile.nick;
  paintAvatar($("me-avatar"), profile.avatar, profile.nick);
  let nickTimer = 0;
  $("me-nick").addEventListener("input", () => {
    profile.nick = $("me-nick").value.trim().slice(0, 20); saveProfile();
    paintAvatar($("me-avatar"), profile.avatar, profile.nick);
    clearTimeout(nickTimer); nickTimer = setTimeout(sendProfile, 600);
  });
  $("me-avatar").addEventListener("click", () => {
    const p = $("me-picker");
    if (p.classList.contains("hidden")) buildPicker(p, (av) => { setAvatar(av); p.classList.add("hidden"); });
    p.classList.toggle("hidden");
  });

  function onHello(h) {
    const on = !!(h.room && h.room.guests);
    $("btn-room").classList.toggle("hidden", !on);
    $("btn-chat").classList.toggle("hidden", !on);
    for (const id of ["sec-room-me", "sec-room-people"]) $(id).classList.toggle("hidden", !on);
    $("sec-room-host").classList.toggle("hidden", !on || h.role === "guest");
    $("room-leave-row").classList.toggle("hidden", h.role !== "guest");
    if (h.role === "guest") {
      joined = true;
      $("join").classList.add("hidden");
      myPlayer = h.player || 0;
      $("me-nick").value = profile.nick;
      paintAvatar($("me-avatar"), profile.avatar, profile.nick);
      sendProfile();
      if (!greeted) { greeted = true; SB.toast(myPlayer ? `Você entrou na sala como P${myPlayer}. Bom jogo!` : "Você entrou na sala para assistir."); }
    } else if (on) {
      sendProfile();
      if (!$("room-panel").classList.contains("hidden")) SB.send({ t: "room_status" });
    }
  }
  let myPlayer = 0, greeted = false;

  // ---- owner: public address, PIN, invite --------------------------------------------------
  let net = null, inviteBusy = false;
  // Tailscale not ready: install / start / sign in from here (the console shows the same as a QR)
  let tsPoll = 0;
  function renderTs(n) {
    const st = n.state || "ready", box = $("room-ts");
    const ready = st === "ready" || n.manual;
    box.classList.toggle("hidden", ready);
    $("room-host-main").classList.toggle("dim", !ready);
    clearTimeout(tsPoll);
    if (ready) return;
    $("room-ts-title").textContent = { missing: "Tailscale não instalado", off: "Tailscale desligado" }[st] || "Tailscale sem login";
    const t = $("room-ts-text");
    t.classList.remove("busy");
    t.textContent = {
      missing: "Para abrir a sala na internet, o console precisa do Tailscale. O ScreenBridge baixa e instala (uns 30 MB) e depois pede o login.",
      off: "O Tailscale está instalado mas parado. O ScreenBridge liga e pede o login da sua conta.",
    }[st] || "Falta entrar na sua conta Tailscale no console.";
    if (n.error && st !== "missing" && !n.login) t.textContent += " (" + n.error + ")";
    $("room-ts-go").textContent = st === "missing" ? "Instalar e conectar o Tailscale" : n.login ? "Gerar outro link" : "Conectar o Tailscale";
    $("room-ts-go").disabled = false;
    $("room-ts-go").classList.toggle("primary", !n.login);   // with a link, opening it is the main step
    $("room-ts-login").classList.toggle("hidden", !n.login);
    if (n.login) {
      $("room-ts-link").href = n.login;
      if (n.login_qr) drawQr($("room-ts-qr"), n.login_qr);
    }
    if (st === "login") tsPoll = setTimeout(() => SB.send({ t: "room_status" }), 3000);   // notice the sign-in
  }
  $("room-ts-go").addEventListener("click", () => {
    $("room-ts-go").disabled = true;
    const t = $("room-ts-text");
    t.textContent = "Conectando…"; t.classList.add("busy");
    SB.send({ t: "room_connect" });
  });
  function renderNet(n) {
    if (n.busy) {   // progress of "Conectar o Tailscale"
      const t = $("room-ts-text");
      t.textContent = n.busy; t.classList.add("busy");
      return;
    }
    renderTs(n);
    net = n;
    const box = $("room-net");
    $("room-open").checked = !!n.on;
    $("room-open").disabled = !n.available || !!n.manual;
    if (n.pin) $("room-pin").textContent = n.pin;
    box.textContent = "";
    if (n.error) {
      box.append(n.error.split("\n")[0]);
      if (n.approve) {
        const a = document.createElement("a");
        a.href = n.approve; a.target = "_blank"; a.rel = "noopener"; a.className = "link";
        a.textContent = " Liberar o Funnel na sua conta do Tailscale";
        box.append(" ", a);
      }
    } else if (n.closed) box.append(`${n.closed} O PIN mudou: ao ligar de novo, mande um convite novo.`);
    else if (n.on) box.append(`Aberta em ${n.url.replace(/^https:\/\//, "").replace(/\/$/, "")}. Só entra quem tiver o link e o PIN.`);
    else box.append("Fechada: ninguém de fora consegue entrar. Ligue para convidar.");
  }
  $("room-open").addEventListener("change", () => {
    $("room-net").textContent = $("room-open").checked ? "Abrindo… (pode levar uns segundos)" : "Fechando…";
    $("room-open").disabled = true;
    SB.send({ t: "room_open", on: $("room-open").checked });
  });
  // -- the room closes by itself a while after the host leaves the game --------------------
  let closingAt = 0, closingOwner = false, closingTimer = 0;
  function renderClosing(st) {
    if (st.owner) $("room-auto-off").value = String(st.auto_off ?? 5);
    closingOwner = !!st.owner;
    closingAt = st.closing_in == null ? 0 : Date.now() + st.closing_in * 1000;
    tickClosing();
    if (closingAt && !closingTimer) closingTimer = setInterval(tickClosing, 1000);
  }
  function tickClosing() {
    const box = $("room-closing");
    const left = closingAt ? Math.max(0, Math.round((closingAt - Date.now()) / 1000)) : 0;
    if (!closingAt) {
      box.classList.add("hidden");
      if (closingTimer) { clearInterval(closingTimer); closingTimer = 0; }
      return;
    }
    const mmss = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    box.textContent = closingOwner
      ? `Nenhum jogo aberto: a sala desliga em ${mmss} e o PIN muda. Abra um jogo para continuar.`
      : `O anfitrião saiu do jogo: a sala fecha em ${mmss} se nenhum jogo abrir.`;
    box.classList.remove("hidden");
    if (!closingOwner) $("room-me-note").textContent = box.textContent;
  }
  $("room-auto-off").addEventListener("change", () => SB.send({ t: "room_auto_off", minutes: Number($("room-auto-off").value) }));
  $("room-pin-new").addEventListener("click", () => {
    if (!confirmTwice($("room-pin-new"), "Confirmar: links antigos param de valer")) return;
    SB.send({ t: "room_pin_new" });
  });
  // a second tap confirms (no browser dialogs: they stop the picture)
  function confirmTwice(btn, ask) {
    if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.label; return true; }
    btn.dataset.label = btn.textContent; btn.dataset.armed = "1"; btn.textContent = ask;
    setTimeout(() => { if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.label; } }, 4000);
    return false;
  }
  $("room-with-pin").checked = store.get("room.withPin", true);
  $("room-with-pin").addEventListener("change", () => store.set("room.withPin", $("room-with-pin").checked));
  $("room-invite").addEventListener("click", () => {
    if (inviteBusy) return;
    inviteBusy = true;
    $("room-invite").querySelector("span").textContent = "Gerando…";
    SB.send({ t: "room_invite" });
    setTimeout(() => { inviteBusy = false; $("room-invite").querySelector("span").textContent = "Copiar convite"; }, 6000);
  });

  function inviteText(inv) {
    const until = new Date(inv.exp * 1000);
    const when = until.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    return `🎮 Bora jogar comigo no ${SB.name()}!\n` +
      `Entra por este link (abre no navegador, não precisa instalar nada):\n${inv.url}\n` +
      ($("room-with-pin").checked ? `PIN da sala: ${inv.pin}\n` : "O PIN eu te mando separado.\n") +
      `O link vale até ${when}.`;
  }
  // QR from the console (rows of "0"/"1"): black on white with a quiet zone, crisp at any zoom
  function drawQr(cv, rows) {
    const n = rows.length;
    if (!n) return;
    const quiet = 3, px = Math.max(2, Math.floor(200 / (n + 2 * quiet))), size = (n + 2 * quiet) * px;
    cv.width = cv.height = size;
    const g = cv.getContext("2d");
    g.fillStyle = "#fff"; g.fillRect(0, 0, size, size);
    g.fillStyle = "#000";
    rows.forEach((row, y) => { for (let x = 0; x < n; x++) if (row[x] === "1") g.fillRect((x + quiet) * px, (y + quiet) * px, px, px); });
  }
  async function copy(text) {
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; } } catch { /* below */ }
    const t = document.createElement("textarea");
    t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
    document.body.appendChild(t); t.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { /* not allowed */ }
    t.remove();
    return ok;
  }
  async function onInvite(inv) {
    inviteBusy = false;
    $("room-invite").querySelector("span").textContent = "Copiar convite";
    if (inv.error) { $("room-net").textContent = inv.error; return; }
    const text = inviteText(inv);
    $("room-msg").textContent = text; $("room-msg").classList.remove("hidden");
    $("room-wa").href = "https://wa.me/?text=" + encodeURIComponent(text);
    $("room-tg").href = "https://t.me/share/url?url=" + encodeURIComponent(inv.url) + "&text=" +
      encodeURIComponent(text.replace(inv.url + "\n", ""));
    $("room-share").classList.remove("hidden");
    drawQr($("room-qr"), inv.qr || []);
    $("room-qr-box").classList.toggle("hidden", !(inv.qr && inv.qr.length));
    const more = $("room-share-more");
    more.classList.toggle("hidden", !navigator.share);
    more.onclick = () => navigator.share({ text }).catch(() => {});
    const ok = await copy(text);
    SB.toast(ok ? "Convite copiado. Cole no WhatsApp ou no Telegram." : "Copie a mensagem abaixo e mande no WhatsApp ou no Telegram.");
    if (!inv.on) $("room-net").textContent = "Atenção: a sala está fechada. Ligue “Sala aberta na internet” para o link funcionar.";
  }

  // ---- everyone: who is here -----------------------------------------------------------------
  let people = [];
  function renderPeople(st) {
    people = st.people || [];
    me = st.me;
    for (const p of people) avatars[p.id] = p.avatar;
    $("btn-chat").classList.remove("hidden");
    const box = $("room-people");
    box.textContent = "";
    const guests = people.filter((p) => p.role === "guest")
      .sort((a, b) => (a.player || 99) - (b.player || 99) || (a.queue || 0) - (b.queue || 0));
    const hosts = people.filter((p) => p.role !== "guest");
    $("room-count").textContent = String(guests.length);
    $("room-count").classList.toggle("hidden", !guests.length);
    const mine = people.find((p) => p.id === st.me);
    if (mine && mine.role === "guest" && (mine.player || 0) !== myPlayer && lastGuests !== null) {
      myPlayer = mine.player || 0;
      SB.toast(myPlayer ? `Sua vez na fila: você é o P${myPlayer}.` : "Você passou a assistir. O controle foi para outra pessoa.");
    }
    people = hosts.concat(guests);
    guests.forEach((p, i) => { p._qi = i; });
    for (const p of people) {
      const row = document.createElement("div");
      row.className = "person" + (p.id === st.me ? " me" : "");
      const av = document.createElement("span"); av.className = "avatar"; paintAvatar(av, p.avatar, p.nick);
      const who = document.createElement("div"); who.className = "who";
      const name = document.createElement("b"); name.textContent = p.nick + (p.id === st.me ? " (você)" : "");
      const tag = document.createElement("small");
      tag.textContent = p.role === "host" ? "Quem convidou" : p.player ? `Jogador ${p.player}` : p.watch ? "Assistindo" : "Na fila para jogar";
      who.append(name, tag);
      row.append(av, who);
      if (p.role === "guest" && p.player) {
        const b = document.createElement("span"); b.className = "badge ready"; b.textContent = "P" + p.player; row.append(b);
      }
      if (p.id === st.me && p.role === "guest") {   // my own seat: stop playing (the next in line takes it) or get in line
        const seat = document.createElement("button");
        seat.type = "button"; seat.className = "btn small-btn";
        seat.textContent = p.player ? "Parar de jogar" : p.watch ? "Quero jogar" : "Só assistir";
        seat.addEventListener("click", () => SB.send({ t: "room_seat", play: !p.player && !!p.watch }));
        row.append(seat);
      }
      if (st.owner && p.role === "guest" && guests.length > 1) {
        const moves = document.createElement("span");
        moves.className = "queue-move";
        const up = document.createElement("button");
        up.type = "button"; up.className = "btn small-btn"; up.textContent = "↑";
        up.title = "Subir na fila"; up.setAttribute("aria-label", "Subir " + p.nick + " na fila");
        up.disabled = p._qi === 0;
        up.addEventListener("click", () => SB.send({ t: "room_order", id: p.id, dir: -1 }));
        const down = document.createElement("button");
        down.type = "button"; down.className = "btn small-btn"; down.textContent = "↓";
        down.title = "Descer na fila"; down.setAttribute("aria-label", "Descer " + p.nick + " na fila");
        down.disabled = p._qi === guests.length - 1;
        down.addEventListener("click", () => SB.send({ t: "room_order", id: p.id, dir: 1 }));
        moves.append(up, down);
        row.append(moves);
      }
      if (st.owner && p.role === "guest") {
        const k = document.createElement("button");
        k.className = "btn small-btn"; k.textContent = "Desconectar";
        k.addEventListener("click", () => { if (confirmTwice(k, "Confirmar")) SB.send({ t: "room_kick", id: p.id }); });
        row.append(k);
      }
      box.appendChild(row);
    }
    if (!people.length) box.textContent = "Ninguém por aqui ainda.";
    const note = $("room-me-note");
    if (!st.owner) {
      note.textContent = !myPlayer ? "Você está assistindo: todos os controles já têm dono."
        : st.in_game === false && st.guest_input !== "always"
          ? `Você é o P${myPlayer}. Seu controle funciona quando um jogo estiver aberto; no menu do console você só assiste.`
          : `Você é o P${myPlayer}. Use o controle, o teclado ou os botões na tela.`;
    } else note.textContent = `${guests.length} de ${st.max_guests} convidados. A fila é a ordem dos controles: o primeiro é o P2, depois o P3 e o P4. Subir e descer muda a ordem. Quem passa do último controle fica assistindo.`;
    if (lastGuests !== null && st.owner) {
      const before = new Set(lastGuests), now = people.filter((p) => p.role === "guest");
      for (const p of now) if (!before.has(p.id)) SB.toast(`${p.nick} entrou na sala${p.player ? " como P" + p.player : ""}.`);
    }
    lastGuests = people.filter((p) => p.role === "guest").map((p) => p.id);
  }
  let lastGuests = null;

  $("btn-room").addEventListener("click", () => {
    const p = $("room-panel");
    const opening = p.classList.contains("hidden");
    p.classList.toggle("hidden");
    if (!opening) return;
    $("panel").classList.add("hidden");
    $("saves-panel").classList.add("hidden");
    $("chat-panel").classList.add("hidden");
    if (!SB.isGuest()) SB.send({ t: "room_status" });
  });
  $("room-close").addEventListener("click", () => $("room-panel").classList.add("hidden"));
  $("room-leave").addEventListener("click", () => {
    if (!confirmTwice($("room-leave"), "Confirmar: sair da sala")) return;
    SB.leave(); SB.send({ t: "room_leave" }); store.set("gkey:" + SB.host(), "");
  });

  // ---- chat: nickname + picture on each message; side panel; short bubbles while it is closed ----
  const avatars = {};     // person id -> avatar (photos come with the room list, not with every message)
  let me = null, unread = 0, lastN = 0;
  const chatOpen = () => !$("chat-panel").classList.contains("hidden");
  function setUnread(n) {
    unread = n;
    $("chat-count").textContent = n > 9 ? "9+" : String(n);
    $("chat-count").classList.toggle("hidden", !n);
  }
  // Keyboard typing mode (chat shortcut): keys type here, not on the console, until Enter/Esc.
  let typing = false;
  const coarse = () => matchMedia("(pointer: coarse)").matches;
  function kbdHint() {
    const k = SB.chatKey(), el = $("chat-kbd");
    if (typing) el.innerHTML = "Teclado no chat. <kbd>Enter</kbd> envia e volta ao jogo · <kbd>Esc</kbd> volta sem enviar";
    else if (k && !coarse()) el.innerHTML = `Atalho <kbd>${k}</kbd>: abre o chat e o teclado passa a escrever aqui`;
    else el.textContent = "";
    el.classList.toggle("hidden", !el.textContent);
  }
  function setTyping(on) {
    typing = on;
    document.body.classList.toggle("chat-typing", on);
    kbdHint();
  }
  function typeChat() {   // shortcut pressed
    SB.releaseKeys();
    openChat(true);
    setTyping(true);
    $("chat-in").focus();
  }
  function backToGame(close) {
    setTyping(false);
    $("chat-in").blur();
    if (close) openChat(false);
  }
  $("chat-in").addEventListener("focus", () => SB.releaseKeys());   // no key stays held while typing
  $("chat-in").addEventListener("blur", () => { if (typing) setTyping(false); });
  $("chat-in").addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); backToGame(true); }
  });
  function openChat(on) {
    $("chat-panel").classList.toggle("hidden", !on);
    if (!on && typing) setTyping(false);
    kbdHint();
    if (on) {
      barMenu();
      $("panel").classList.add("hidden"); $("saves-panel").classList.add("hidden"); $("room-panel").classList.add("hidden");
      setUnread(0);
      const l = $("chat-list"); l.scrollTop = l.scrollHeight;
      if (!matchMedia("(pointer: coarse)").matches) $("chat-in").focus();
    }
  }
  function timeOf(ts) { return new Date(ts).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }); }
  function chatRow(it) {
    const mine = it.from === me;
    const row = document.createElement("div");
    row.className = "msg" + (mine ? " mine" : "");
    const av = document.createElement("span"); av.className = "avatar sm";
    paintAvatar(av, avatars[it.from] || it.avatar, it.nick);
    const body = document.createElement("div"); body.className = "msg-body";
    const head = document.createElement("div"); head.className = "msg-head";
    const name = document.createElement("b"); name.textContent = it.nick;
    const tag = document.createElement("small");
    tag.textContent = (it.role === "console" ? "no console" : it.role === "host" ? "quem convidou" : it.player ? "P" + it.player : "assistindo") + " · " + timeOf(it.ts);
    head.append(name, tag);
    const text = document.createElement("p"); text.textContent = it.text;
    body.append(head, text);
    row.append(av, body);
    return row;
  }
  function addChat(it, live) {
    if (it.n <= lastN) return;
    lastN = it.n;
    $("chat-empty").classList.add("hidden");
    const l = $("chat-list");
    const atEnd = l.scrollHeight - l.scrollTop - l.clientHeight < 40;
    l.appendChild(chatRow(it));
    while (l.querySelectorAll(".msg").length > 100) l.querySelector(".msg").remove();
    if (atEnd || it.from === me) l.scrollTop = l.scrollHeight;
    if (live && it.from !== me && !chatOpen()) { setUnread(unread + 1); bubble(it); }
  }
  // In the top bar (never over the picture): the message takes the bar's place, the menu
  // shrinks to a button in the corner; after a few seconds (or a tap on it) the menu comes back.
  let barTimer = 0;
  function barMessage(it) {
    const m = $("bar-msg");
    m.textContent = "";
    const av = document.createElement("span"); av.className = "avatar sm";
    paintAvatar(av, avatars[it.from] || it.avatar, it.nick);
    const t = document.createElement("span"); t.className = "bar-msg-text";
    const n = document.createElement("b"); n.textContent = it.nick;
    const x = document.createElement("span"); x.textContent = it.text;
    t.append(n, x);
    m.append(av, t);
    document.body.classList.remove("bar-msg-out");
    document.body.classList.add("bar-msg-on");
    clearTimeout(barTimer);
    barTimer = setTimeout(barMenu, 6000);
  }
  function barMenu() {
    clearTimeout(barTimer);
    if (!document.body.classList.contains("bar-msg-on")) return;
    document.body.classList.add("bar-msg-out");
    setTimeout(() => document.body.classList.remove("bar-msg-on", "bar-msg-out"), 220);
  }
  $("bar-msg").addEventListener("click", () => { barMenu(); openChat(true); });
  $("bar-menu").addEventListener("click", barMenu);
  function bubble(it) {
    // the bar is hidden in full screen: there a small bubble over the corner of the picture
    if (!document.body.classList.contains("immersive")) { barMessage(it); return; }
    const box = $("chat-bubbles");
    const b = document.createElement("button");
    b.type = "button"; b.className = "bubble glass";
    const av = document.createElement("span"); av.className = "avatar sm";
    paintAvatar(av, avatars[it.from] || it.avatar, it.nick);
    const t = document.createElement("span"); t.className = "bubble-text";
    const n = document.createElement("b"); n.textContent = it.nick;
    const x = document.createElement("span"); x.textContent = it.text.length > 90 ? it.text.slice(0, 88) + "…" : it.text;
    t.append(n, x);
    b.append(av, t);
    b.addEventListener("click", () => { openChat(true); box.textContent = ""; });
    box.appendChild(b);
    while (box.children.length > 3) box.firstChild.remove();
    setTimeout(() => { b.classList.add("out"); setTimeout(() => b.remove(), 400); }, 5000);
  }
  $("btn-chat").addEventListener("click", () => openChat(!chatOpen()));
  $("chat-close").addEventListener("click", () => openChat(false));
  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("chat-in").value.trim();
    if (text) SB.send({ t: "chat", text });
    $("chat-in").value = "";
    if (typing) backToGame(false);   // Enter in keyboard mode: message sent, keys control the game again
  });

  function onMessage(msg) {
    if (msg.t === "chat") { if (msg.avatar && (msg.avatar.emoji || msg.avatar.img)) avatars[msg.from] = avatars[msg.from] || msg.avatar; addChat(msg, true); return; }
    if (msg.t === "chat_history") {
      Object.assign(avatars, msg.avatars || {});
      for (const it of msg.items || []) addChat(it, false);
      return;
    }
    if (msg.t === "chat_wait") { SB.toast(`Calma! Espere ${Math.ceil(msg.wait)} s para mandar outra mensagem.`); return; }
    if (msg.t === "room") { renderPeople(msg); renderClosing(msg); if (window.SBlobby) window.SBlobby.render(msg); }
    else if (msg.t === "room_closed") { closingAt = 0; SB.toast(msg.text); $("room-me-note").textContent = msg.text; }
    else if (msg.t === "room_net") renderNet(msg);
    else if (msg.t === "room_invite") onInvite(msg);
  }
  window.SBroom = { showJoin, onHello, onMessage, typeChat, paintAvatar };
})();
