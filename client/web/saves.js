// Saves of the console's games: back them up on this device and send them back.
// The console does the work in a separate, low-priority process and only while
// no game is running; the picture keeps going meanwhile.
//
// In the PC app the backups go to a folder on the PC (chosen here, kept by the
// app): each save shows whether it has a backup there, whether the console has
// a newer one, and every backup is a separate version (several per game).
// In a plain browser (iPad), saves are downloaded as a .zip instead.
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const SB = () => window.SBapi;
  let items = [], picked = new Set(), upload = null, busy = false, isPlaying = false;
  let pc = false, root = "", versions = [], onlyMissing = false;
  // PC backups of more than one console: which one to show ("" = all, "-" = backups made before consoles had names)
  let here = null;    // the console this page is connected to: {id, name}
  let pickConsole = null;
  try { pickConsole = localStorage.getItem("sb-saves-console"); } catch (e) { /* private mode */ }
  const newest = (xs, f) => Math.max(0, ...xs.map(f));
  const rowEls = new Map();      // ref -> {bar, note}
  // which games are unfolded (kept between visits); a search unfolds what it finds
  const OPEN_KEY = "sb-saves-open";
  let opened = new Set();
  try { opened = new Set(JSON.parse(localStorage.getItem(OPEN_KEY) || "[]")); } catch (e) { /* private mode */ }
  const keepOpened = () => { try { localStorage.setItem(OPEN_KEY, JSON.stringify([...opened].slice(-300))); } catch (e) { /* full */ } };
  const searching = () => !!$("saves-search").value.trim();
  const imgCache = new Map();

  const fmtSize = (n) => n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`;
  function fmtDate(t) {
    if (!t) return "";
    const d = new Date(t * 1000), now = new Date();
    const hm = d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
    if (d.toDateString() === now.toDateString()) return `hoje ${hm}`;
    return d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit", year: d.getFullYear() === now.getFullYear() ? undefined : "2-digit" }) + " " + hm;
  }
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function status(msg, bad) { const s = $("saves-status"); s.textContent = msg || ""; s.classList.toggle("bad", !!bad); }

  async function asJson(r) {
    const j = await r.json().catch(() => ({ ok: false, error: r.status }));
    if (!r.ok || j.ok === false || j.error) throw new Error(j.error || r.status);
    return j;
  }
  // console API (other origin in the PC app; PIN key and token in the headers)
  function consoleFetch(path, opts = {}) {
    return fetch(SB().url(path), { cache: "no-store", ...opts, headers: { ...SB().headers(), ...(opts.headers || {}) } });
  }
  // this PC's app (same origin as the page)
  function pcFetch(path, opts = {}) { return fetch(path, { cache: "no-store", ...opts }); }
  const postJson = (body) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  // a response body with progress (0..1)
  async function readAll(r, onp) {
    if (!r.ok) { await asJson(r); throw new Error(r.status); }
    const total = +r.headers.get("Content-Length") || 0;
    if (!r.body || !r.body.getReader) { const b = await r.blob(); onp(1); return b; }
    const reader = r.body.getReader(), parts = [];
    let got = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      parts.push(value); got += value.length;
      if (total) onp(got / total);
    }
    onp(1);
    return new Blob(parts);
  }

  // ---- state of each console save against the PC folder ------------------------------------
  function backupState(it) {
    if (!pc) return null;
    const vs = versions.filter((v) => v.key === it.key);
    if (!vs.length) return "new";
    return vs.some((v) => v.hash === it.hash) ? "ok" : "update";
  }
  const STATE = { new: ["Sem backup", "ok"], update: ["Versão nova no console", "warn"], ok: ["Em dia", "muted"] };

  function setBusy(b, msg) { busy = b; if (msg !== undefined) status(msg); syncButtons(); }
  function syncButtons() {
    const blocked = busy || isPlaying;
    const missing = items.filter((i) => ["new", "update"].includes(backupState(i))).length;
    $("saves-dl-all").textContent = pc ? (missing ? `Fazer backup do que falta (${missing})` : "Tudo já tem backup") : "Baixar todos (.zip)";
    $("saves-dl-all").disabled = blocked || !items.length || (pc && !missing);
    $("saves-dl-sel").textContent = (pc ? "Fazer backup dos marcados" : "Baixar os marcados") + (picked.size ? ` (${picked.size})` : "");
    $("saves-dl-sel").disabled = blocked || !picked.size;
    $("saves-file-btn").disabled = blocked;
    $("saves-refresh").disabled = busy;
    $("saves-only-missing").parentElement.classList.toggle("hidden", !pc);
    for (const b of document.querySelectorAll(".save-send")) b.disabled = blocked;
    if (upload) {
      const n = upload.rows.filter((r) => r.pick).length;
      $("saves-apply").textContent = n ? `Gravar ${n} no console` : "Gravar no console";
      $("saves-apply").disabled = blocked || !n;
    }
  }

  // ---- load ------------------------------------------------------------------------------------
  async function load() {
    setBusy(true, "Procurando saves nos cartões do console…");
    try {
      pc = !!(SB().launcher && SB().launcher());
      $("saves-pc").classList.toggle("hidden", !pc);
      if (pc) await loadPc();
      const j = await asJson(await consoleFetch("/api/saves?ports=1"));
      here = j.console && j.console.id ? j.console : null;
      isPlaying = !!j.playing;
      $("saves-playing").classList.toggle("hidden", !isPlaying);
      $("saves-playing-game").textContent = j.game ? ` (${j.game})` : "";
      items = j.items || [];
      picked = new Set([...picked].filter((r) => items.some((i) => i.ref === r)));
      render();
      if (pc) renderVersions();
      const games = new Set(items.map((i) => i.game + i.system)).size;
      let msg = isPlaying ? "" : items.length ? `${items.length} saves de ${games} jogos no console.` : "Nenhum save encontrado no console.";
      if (pc && items.length && !isPlaying) {
        const c = { new: 0, update: 0 };
        for (const i of items) { const s = backupState(i); if (s in c) c[s]++; }
        msg += c.new || c.update ? ` ${c.new} sem backup, ${c.update} com versão nova.` : " Todos já têm backup no PC.";
      }
      status(msg);
    } catch (e) { status("Não deu para ler os saves: " + e.message, true); }
    setBusy(false);
  }
  async function loadPc() {
    const j = await asJson(await pcFetch("/api/backup/index"));
    root = j.root; versions = j.versions || [];
    $("saves-root").textContent = root;
    renderVersions();
  }

  // ---- console list ----------------------------------------------------------------------------
  function matches(text) { const q = $("saves-search").value.trim().toLowerCase(); return !q || text.toLowerCase().includes(q); }
  function groups() {
    const map = new Map();
    for (const it of items) {
      if (!matches(`${it.game} ${it.system_name} ${it.detail}`)) continue;
      if (onlyMissing && backupState(it) === "ok") continue;
      const k = `${it.game}\u0000${it.system_name}`;
      if (!map.has(k)) map.set(k, { game: it.game, system: it.system_name, items: [] });
      map.get(k).items.push(it);
    }
    // the most recently played first
    return [...map.values()].sort((a, b) => newest(b.items, (i) => i.mtime || 0) - newest(a.items, (i) => i.mtime || 0));
  }
  function thumb(label, load) {
    const box = el("div", "save-thumb", (label || "?").replace(/[^A-Z0-9]/g, "").slice(0, 3) || "?");
    if (!load) return box;
    const show = (url) => { box.textContent = ""; const im = el("img"); im.alt = ""; im.src = url; box.appendChild(im); };
    if (imgCache.has(load.key)) { show(imgCache.get(load.key)); return box; }
    const io = new IntersectionObserver((ents) => {
      if (!ents.some((e) => e.isIntersecting)) return;
      io.disconnect();
      load.fetch().then((r) => r.ok ? r.blob() : null).then((b) => { if (b) { const u = URL.createObjectURL(b); imgCache.set(load.key, u); show(u); } }).catch(() => {});
    });
    io.observe(box);
    return box;
  }
  // a game's card: header always visible, its saves fold under it
  function foldCard(key, head, summary) {
    const card = el("div", "save-game");
    const isOpen = () => searching() || opened.has(key);
    card.classList.toggle("open", isOpen());
    head.tabIndex = 0;
    head.setAttribute("role", "button");
    const chev = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    chev.setAttribute("class", "save-chev");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-chev");
    chev.appendChild(use);
    head.append(summary || el("span"), chev);
    const toggle = () => {
      const open = !card.classList.contains("open");
      card.classList.toggle("open", open);
      head.setAttribute("aria-expanded", open);
      open ? opened.add(key) : opened.delete(key);
      keepOpened();
      syncFold();
    };
    head.setAttribute("aria-expanded", isOpen());
    head.addEventListener("click", (e) => { if (e.target.closest("input")) return; e.preventDefault(); toggle(); });
    head.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
    card.dataset.key = key;
    card.appendChild(head);
    return card;
  }
  function syncFold() {
    for (const b of [$("saves-fold"), $("saves-fold-v")]) {
      const cards = [...$(b.dataset.list).querySelectorAll(".save-game")];
      b.classList.toggle("hidden", cards.length < 2);
      b.textContent = cards.length && cards.every((c) => c.classList.contains("open")) ? "Recolher tudo" : "Expandir tudo";
    }
  }
  function foldAll(listId) {
    const cards = [...$(listId).querySelectorAll(".save-game")];
    const open = !cards.every((c) => c.classList.contains("open"));
    for (const c of cards) {
      c.classList.toggle("open", open);
      c.querySelector(".save-head").setAttribute("aria-expanded", open);
      open ? opened.add(c.dataset.key) : opened.delete(c.dataset.key);
    }
    keepOpened();
    syncFold();
  }
  // the most urgent state of a game's saves, for its folded header
  function worstState(its) {
    const st = its.map(backupState);
    return st.includes("update") ? "update" : st.includes("new") ? "new" : st.length && st.every((x) => x === "ok") ? "ok" : null;
  }

  function render() {
    const list = $("saves-list");
    list.textContent = "";
    rowEls.clear();
    for (const g of groups()) {
      const head = el("div", "save-head");
      const all = el("input"); all.type = "checkbox";
      all.title = "Marcar todos os saves deste jogo";
      all.checked = g.items.every((i) => picked.has(i.ref));
      all.indeterminate = !all.checked && g.items.some((i) => picked.has(i.ref));
      all.addEventListener("change", () => { for (const i of g.items) all.checked ? picked.add(i.ref) : picked.delete(i.ref); render(); });
      const txt = el("div", "save-title");
      txt.append(el("b", null, g.game), el("span", "muted small", `${g.system} · ${g.items.length === 1 ? "1 save" : g.items.length + " saves"}`));
      const first = g.items.find((i) => i.image);
      head.append(all, thumb(g.system, first && { key: "c:" + first.ref, fetch: () => consoleFetch("/api/saves/image?ref=" + encodeURIComponent(first.ref)) }), txt);
      const ws = worstState(g.items);
      const card = foldCard("c:" + g.game + "\u0000" + g.system, head, ws ? el("span", "badge " + STATE[ws][1], STATE[ws][0]) : null);
      for (const it of g.items) {
        const row = el("label", "save-row");
        const cb = el("input"); cb.type = "checkbox"; cb.checked = picked.has(it.ref);
        cb.addEventListener("change", () => { cb.checked ? picked.add(it.ref) : picked.delete(it.ref); render(); });
        const t = el("div", "save-info");
        const note = el("span", "muted small", `${it.card_label} · ${fmtDate(it.mtime)} · ${fmtSize(it.size)}` + (it.has_rom ? "" : " · jogo não achado"));
        const bar = el("div", "save-bar hidden"); bar.appendChild(el("i"));
        t.append(el("span", null, it.detail), note, bar);
        row.append(cb, t);
        const st = backupState(it);
        row.appendChild(st ? el("span", "badge " + STATE[st][1], STATE[st][0]) : el("span"));
        card.appendChild(row);
        rowEls.set(it.ref, { bar, note, base: note.textContent });
      }
      list.appendChild(card);
    }
    if (!list.children.length && items.length) list.appendChild(el("p", "hint", onlyMissing ? "Todos os saves já têm backup no PC." : "Nada encontrado."));
    syncFold();
    syncButtons();
  }
  function progress(ref, frac, text, cls) {
    const r = rowEls.get(ref);
    if (!r) return;
    r.bar.classList.toggle("hidden", frac == null);
    if (frac != null) r.bar.firstChild.style.width = `${Math.round(frac * 100)}%`;
    r.bar.classList.toggle("done", frac === 1);
    r.note.textContent = text ? `${r.base} · ${text}` : r.base;
    r.note.classList.toggle("bad", cls === "bad");
  }

  // ---- back up: to the PC folder (PC app), or a .zip download -----------------------------------------
  async function backup(refs) {
    if (!refs.length) return;
    setBusy(true);
    let ok = 0, same = 0, fail = 0;
    for (const [n, ref] of refs.entries()) {
      status(`Fazendo backup: ${n + 1} de ${refs.length}…`);
      progress(ref, 0, "copiando…");
      try {
        const blob = await readAll(await consoleFetch("/api/saves/download", postJson({ refs: [ref] })), (f) => progress(ref, f * 0.9, "copiando…"));
        const j = await asJson(await pcFetch("/api/backup/store", { method: "POST", headers: { "Content-Type": "application/zip" }, body: blob }));
        progress(ref, 1, j.same ? "já tinha esse backup" : "guardado no PC");
        j.same ? same++ : ok++;
      } catch (e) { progress(ref, null, "falhou: " + e.message, "bad"); fail++; }
    }
    try { await loadPc(); } catch (e) { /* folder gone */ }
    picked.clear();
    // keep the bars visible: redraw only the badges
    for (const it of items) {
      const r = rowEls.get(it.ref);
      if (!r) continue;
      const badge = r.bar.closest(".save-row").lastChild, st = backupState(it);
      if (st) { badge.className = "badge " + STATE[st][1]; badge.textContent = STATE[st][0]; }
    }
    for (const card of $("saves-list").querySelectorAll(".save-game")) {  // and each game's folded summary
      const its = items.filter((i) => "c:" + i.game + "\u0000" + i.system_name === card.dataset.key);
      const ws = worstState(its), b = card.querySelector(".save-head > .badge");
      if (b && ws) { b.className = "badge " + STATE[ws][1]; b.textContent = STATE[ws][0]; }
    }
    for (const cb of $("saves-list").querySelectorAll("input[type=checkbox]")) { cb.checked = false; cb.indeterminate = false; }
    setBusy(false, `Backup pronto: ${ok} guardado(s)${same ? `, ${same} já tinham` : ""}${fail ? `, ${fail} falharam` : ""}. Pasta: ${root}`);
  }

  async function downloadZip(all) {
    setBusy(true, "Juntando os saves no console…");
    const bar = $("saves-zip-bar"); bar.classList.remove("hidden", "done"); bar.firstChild.style.width = "0";
    try {
      const blob = await readAll(await consoleFetch("/api/saves/download", postJson(all ? { all: true, ports: true } : { refs: [...picked] })),
        (f) => { bar.firstChild.style.width = `${Math.round(f * 100)}%`; status(`Baixando… ${Math.round(f * 100)}%`); });
      bar.classList.add("done");
      const d = new Date(), p2 = (n) => String(n).padStart(2, "0");
      const name = `Saves R36S ${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}h${p2(d.getMinutes())}.zip`;
      const a = el("a"); a.href = URL.createObjectURL(blob); a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      setBusy(false, `Pronto: "${name}" (${fmtSize(blob.size)}) foi para os downloads deste aparelho. Guarde esse arquivo: é o seu backup.`);
    } catch (e) { bar.classList.add("hidden"); setBusy(false); status("Não deu para baixar: " + e.message, true); }
  }

  // ---- backups kept on the PC ---------------------------------------------------------------------
  // the console picker: every console seen in the backup folder, this one marked
  function syncConsoles() {
    const seen = new Map();
    let old = false;
    for (const v of versions) {
      if (!(v.consoles || []).length) old = true;
      for (const c of v.consoles || []) if (!seen.has(c.id)) seen.set(c.id, c.name || "Console");
    }
    if (here) seen.set(here.id, here.name || seen.get(here.id) || "Console");  // its name now, if it was renamed
    const sel = $("saves-console");
    sel.textContent = "";
    const names = [...seen.values()];
    const add = (value, text) => { const o = el("option", null, text); o.value = value; sel.appendChild(o); };
    add("", "Todos");
    for (const [id, name] of seen) {
      const twin = names.filter((n) => n === name).length > 1;  // two consoles with one name: tell them apart
      add(id, name + (twin ? ` (${id.slice(0, 4)})` : "") + (here && here.id === id ? " · conectado" : ""));
    }
    if (old) add("-", "Backups antigos (sem console)");
    $("saves-console-box").classList.toggle("hidden", seen.size + (old ? 1 : 0) < 2);
    if (pickConsole === null) pickConsole = "";
    if (![...sel.options].some((o) => o.value === pickConsole)) pickConsole = "";
    sel.value = pickConsole;
  }
  function fromPicked(v) {
    if (!pickConsole) return true;
    const cs = v.consoles || [];
    return pickConsole === "-" ? !cs.length : cs.some((c) => c.id === pickConsole);
  }

  function renderVersions() {
    const box = $("saves-versions");
    box.textContent = "";
    syncConsoles();
    const byGame = new Map();
    for (const v of versions) {  // already newest first, so the games are too
      if (!fromPicked(v)) continue;
      if (!matches(`${v.game} ${v.system_name} ${v.detail}`)) continue;
      const k = `${v.game}\u0000${v.system_name}`;
      if (!byGame.has(k)) byGame.set(k, { game: v.game, system: v.system_name, vs: [] });
      byGame.get(k).vs.push(v);
    }
    for (const g of byGame.values()) {
      const head = el("div", "save-head nocheck");
      const iconV = g.vs.find((v) => v.icon);
      const txt = el("div", "save-title");
      txt.append(el("b", null, g.game), el("span", "muted small", `${g.system} · ${g.vs.length === 1 ? "1 backup" : g.vs.length + " backups"}`));
      head.append(thumb(g.system, iconV && { key: "p:" + iconV.dir, fetch: () => pcFetch("/api/backup/icon?dir=" + encodeURIComponent(iconV.dir)) }), txt);
      const card = foldCard("v:" + g.game + "\u0000" + g.system, head, null);
      for (const v of g.vs) {
        const row = el("div", "save-row");
        const t = el("div", "save-info");
        const onConsole = items.filter((i) => i.key === v.key);
        const cmp = !onConsole.length ? "não está no console" : onConsole.some((i) => i.hash === v.hash) ? "igual ao do console" : "diferente do console";
        const from = (v.consoles || []).map((c) => c.name).filter(Boolean);
        const where = !pickConsole && from.length ? `${[...new Set(from)].join(", ")} · ` : "";
        t.append(el("span", null, v.dir.split("/").pop()), el("span", "muted small", `${where}${v.detail && v.kind !== "psp" ? v.detail + " · " : ""}${cmp}`));
        const send = el("button", "btn save-send", "Mandar para o console");
        send.addEventListener("click", (e) => { e.preventDefault(); sendVersion(v); });
        row.append(el("span"), t, send);
        card.appendChild(row);
      }
      box.appendChild(card);
    }
    if (!box.children.length) box.appendChild(el("p", "hint", versions.length ? "Nada encontrado." : "Ainda não há backups nesta pasta."));
    syncFold();
    syncButtons();
  }
  async function sendVersion(v) {
    setBusy(true, `Preparando "${v.game}"…`);
    try {
      const blob = await (await pcFetch("/api/backup/zip?dir=" + encodeURIComponent(v.dir))).blob();
      sendFile(new File([blob], `${v.game}.zip`, { type: "application/zip" }));
    } catch (e) { setBusy(false); status("Não deu: " + e.message, true); }
  }

  // ---- folder picker (PC app) -----------------------------------------------------------------------
  let pickerPath = "";
  async function browse(path) {
    try {
      const j = await asJson(await pcFetch("/api/fs?path=" + encodeURIComponent(path || "")));
      pickerPath = j.path;
      $("saves-picker-path").textContent = j.path;
      $("saves-picker-up").disabled = !j.parent;
      $("saves-picker-up").onclick = () => browse(j.parent);
      const places = $("saves-picker-places"); places.textContent = "";
      for (const p of [{ label: "Pasta padrão", path: j.default }, ...j.places]) {
        const b = el("button", "chip-btn", p.label); b.addEventListener("click", (e) => { e.preventDefault(); browse(p.path); }); places.appendChild(b);
      }
      const list = $("saves-picker-list"); list.textContent = "";
      for (const d of j.dirs) {
        const b = el("button", "dir-btn", "📁 " + d);
        b.addEventListener("click", (e) => { e.preventDefault(); browse(j.path + (j.path.endsWith(j.sep) ? "" : j.sep) + d); });
        list.appendChild(b);
      }
      if (!j.dirs.length) list.appendChild(el("p", "hint", "Nenhuma pasta aqui dentro."));
    } catch (e) { status("Não deu para abrir a pasta: " + e.message, true); }
  }
  function openPicker() { $("saves-picker").classList.remove("hidden"); browse(root); }
  async function choose(path) {
    try {
      const j = await asJson(await pcFetch("/api/backup/folder", postJson({ root: path })));
      root = j.root;
      $("saves-picker").classList.add("hidden");
      await load();
      status(`Pasta dos backups: ${root}`);
    } catch (e) { status("Não deu para usar essa pasta: " + e.message, true); }
  }

  // ---- send to the console --------------------------------------------------------------------------
  const ACTIONS = {
    new: ["Novo no console", "ok", true],
    newer: ["Substitui um mais antigo", "ok", true],
    older: ["O do console é mais novo", "warn", false],
    same: ["Igual ao do console", "muted", null],
    dup: ["Cópia repetida", "muted", null],
    no_game: ["Jogo não está no console", "bad", null],
  };
  function sendFile(file) {
    if (!file) return;
    upload = null; $("saves-plan").classList.add("hidden");
    setBusy(true, `Enviando "${file.name}"…`);
    const bar = $("saves-up-bar"); bar.classList.remove("hidden", "done"); bar.firstChild.style.width = "0";
    const xhr = new XMLHttpRequest();
    xhr.open("POST", SB().url("/api/saves/upload?name=" + encodeURIComponent(file.name)));
    for (const [k, v] of Object.entries(SB().headers())) xhr.setRequestHeader(k, v);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) { const p = Math.round(e.loaded / e.total * 100); bar.firstChild.style.width = p + "%"; status(`Enviando "${file.name}"… ${p}%`); } };
    xhr.onload = () => {
      let j = {};
      try { j = JSON.parse(xhr.responseText); } catch (e) { j = { ok: false, error: xhr.status }; }
      bar.classList.add("done");
      if (!j.ok) { bar.classList.add("hidden"); setBusy(false); status("Não deu: " + j.error, true); return; }
      upload = { token: j.upload, rows: j.rows.map((r) => ({ ...r, pick: !!(ACTIONS[r.action] || [])[2] })) };
      renderPlan();
      setBusy(false, "Confira o que vai ser gravado e toque em Gravar.");
    };
    xhr.onerror = () => { bar.classList.add("hidden"); setBusy(false); status("O envio falhou (conexão).", true); };
    xhr.send(file);
  }
  function renderPlan() {
    const box = $("saves-plan-list");
    box.textContent = "";
    for (const r of upload.rows) {
      const [label, cls, can] = ACTIONS[r.action] || [r.action, "muted", null];
      const row = el("label", "save-row plan");
      const cb = el("input"); cb.type = "checkbox"; cb.checked = r.pick; cb.disabled = can === null;
      cb.addEventListener("change", () => { r.pick = cb.checked; syncButtons(); });
      const t = el("div", "save-info");
      t.append(el("span", null, `${r.game}${r.system_name ? " · " + r.system_name : ""}`),
        el("span", "muted small", r.target ? `${r.target}${r.mtime ? " · enviado: " + fmtDate(r.mtime) : ""}${r.console_mtime ? " · no console: " + fmtDate(r.console_mtime) : ""}` : (r.why || r.detail)));
      row.append(cb, t, el("span", "badge " + cls, label));
      box.appendChild(row);
    }
    $("saves-plan").classList.remove("hidden");
    $("saves-plan").scrollIntoView({ block: "nearest" });
    syncButtons();
  }
  async function apply() {
    const picks = upload.rows.filter((r) => r.pick).map((r) => r.n);
    const older = upload.rows.filter((r) => r.pick && r.action === "older").length;
    if (older && !confirm(`${older} save(s) marcado(s) são mais velhos que os do console e vão substituí-los. Continuar? (os do console ficam guardados numa cópia)`)) return;
    setBusy(true, "Gravando no console…");
    try {
      const j = await asJson(await consoleFetch("/api/saves/apply", postJson({ upload: upload.token, picks })));
      upload = null; $("saves-plan").classList.add("hidden"); $("saves-up-bar").classList.add("hidden");
      let msg = `Gravado no console: ${j.done.length} save(s).`;
      if (j.backup) msg += ` O que estava lá foi guardado em ${j.backup.replace(/^.*\/screenbridge\//, "screenbridge/")}.`;
      if (j.skipped.length) msg += ` Pulados: ${j.skipped.length}.`;
      await load();
      status(msg);
    } catch (e) { setBusy(false); status("Não gravou: " + e.message, true); }
  }

  // ---- wiring --------------------------------------------------------------------------------------
  function open() { $("saves-panel").classList.remove("hidden"); $("panel").classList.add("hidden"); $("chat-panel").classList.add("hidden"); $("room-panel").classList.add("hidden"); load(); }
  function close() { $("saves-panel").classList.add("hidden"); }
  $("btn-saves").addEventListener("click", () => $("saves-panel").classList.contains("hidden") ? open() : close());
  $("saves-close").addEventListener("click", close);
  $("saves-refresh").addEventListener("click", load);
  $("saves-search").addEventListener("input", () => { render(); if (pc) renderVersions(); });
  $("saves-only-missing").addEventListener("change", () => { onlyMissing = $("saves-only-missing").checked; render(); });
  $("saves-dl-all").addEventListener("click", () => pc ? backup(items.filter((i) => ["new", "update"].includes(backupState(i))).map((i) => i.ref)) : downloadZip(true));
  $("saves-dl-sel").addEventListener("click", () => pc ? backup(items.filter((i) => picked.has(i.ref)).map((i) => i.ref)) : downloadZip(false));
  $("saves-file-btn").addEventListener("click", () => $("saves-file").click());
  $("saves-file").addEventListener("change", () => { sendFile($("saves-file").files[0]); $("saves-file").value = ""; });
  $("saves-apply").addEventListener("click", apply);
  $("saves-fold").addEventListener("click", () => foldAll("saves-list"));
  $("saves-fold-v").addEventListener("click", () => foldAll("saves-versions"));
  $("saves-console").addEventListener("change", (e) => {
    pickConsole = e.target.value;
    try { localStorage.setItem("sb-saves-console", pickConsole); } catch (err) { /* private mode */ }
    renderVersions();
  });
  $("saves-cancel").addEventListener("click", () => { upload = null; $("saves-plan").classList.add("hidden"); $("saves-up-bar").classList.add("hidden"); status(""); syncButtons(); });
  $("saves-change-folder").addEventListener("click", openPicker);
  $("saves-open-folder").addEventListener("click", () => pcFetch("/api/backup/open", postJson({})));
  $("saves-picker-use").addEventListener("click", () => choose(pickerPath));
  $("saves-picker-cancel").addEventListener("click", () => $("saves-picker").classList.add("hidden"));
  $("saves-picker-new").addEventListener("click", async () => {
    const name = prompt("Nome da pasta nova:", "ScreenBridge Saves");
    if (!name) return;
    try { const j = await asJson(await pcFetch("/api/fs/mkdir", postJson({ path: pickerPath, name }))); browse(j.path); }
    catch (e) { status("Não deu para criar: " + e.message, true); }
  });
  window.SBsaves = { available(on) { $("btn-saves").classList.toggle("hidden", !on); if (!on) close(); } };
})();
