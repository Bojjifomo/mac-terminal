"use strict";
// Mac Monitor: MacBook Pro desktop console for monitoring & controlling remote Macs.
// Shares server.py (/api/ws, /api/frame, /api/input, /api/upload, /api/info) and mr.devices storage with /.

const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];

const store = {
  get(k, d, prefix = "mon.") {
    try { const v = localStorage.getItem(prefix + k); return v == null ? d : JSON.parse(v); } catch { return d; }
  },
  set(k, v, prefix = "mon.") {
    try { localStorage.setItem(prefix + k, JSON.stringify(v)); } catch {}
  },
};

const S = {
  devices: store.get("devices", [], "mr."),
  cur: store.get("cur", 0, "mr."),
  quality: store.get("quality", "auto"),
  fps: store.get("fps", 30),
  watchOnly: store.get("watchOnly", true),
  keepAlive: store.get("keepAlive", true),
  alertDisc: store.get("alertDisc", true),
  showHud: store.get("showHud", false),
  lockLeave: store.get("lockLeave", false),
  cursorMode: store.get("cursorMode", "remote"),   // remote | local | both
  scrollSpeed: store.get("scrollSpeed", 1.2),
  invertScroll: store.get("invertScroll", false),
  pinchMode: store.get("pinchMode", "local"),      // local | remote
  display: 0,
  info: null,
};

// Desktop quality presets: tuned for MacBook Pro Retina displays
const QUALITY = {
  auto:   { w: 2400, q: 0.78, label: "Auto Retina" },
  low:    { w: 1280, q: 0.50, label: "Hemat" },
  high:   { w: 1920, q: 0.72, label: "Tajam" },
  retina: { w: 2880, q: 0.82, label: "Retina" },
  ultra:  { w: 3200, q: 0.90, label: "Ultra" },
};

const dev = () => S.devices[S.cur] || null;
const api = (path, extra = "") => `${dev().url}${path}?token=${encodeURIComponent(dev().token)}${extra}`;
const escapeHtml = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// ---------------------------------------------------------------- notifications & audio
let toastTimer = null;
function toast(msg, ms = 2400) {
  const el = $("#toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), ms);
}

let alertCtx = null;
function playAlertTone(kind) {
  if (!S.alertDisc) return;
  try {
    alertCtx = alertCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (alertCtx.state === "suspended") alertCtx.resume();
    const t = alertCtx.currentTime;
    const freqs = kind === "down" ? [440, 330] : [523, 659];
    freqs.forEach((f, idx) => {
      const osc = alertCtx.createOscillator();
      const gain = alertCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(f, t + idx * 0.12);
      gain.gain.setValueAtTime(0.001, t + idx * 0.12);
      gain.gain.exponentialRampToValueAtTime(0.08, t + idx * 0.12 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, t + idx * 0.12 + 0.16);
      osc.connect(gain).connect(alertCtx.destination);
      osc.start(t + idx * 0.12);
      osc.stop(t + idx * 0.12 + 0.18);
    });
  } catch {}
}

// ---------------------------------------------------------------- devices
function adoptLinkFromUrl() {
  const u = new URL(location.href);
  const token = u.searchParams.get("token");
  const macParam = u.searchParams.get("mac");
  if (token) {
    addDevice(location.origin, token, null, true);
    u.searchParams.delete("token");
    history.replaceState(null, "", u.pathname + u.search + u.hash);
  } else if (macParam) {
    const idx = S.devices.findIndex(d => d.name.toLowerCase() === macParam.toLowerCase());
    if (idx >= 0) S.cur = idx;
  }
}

function addDevice(url, token, name, select) {
  url = url.replace(/\/+$/, "");
  let i = S.devices.findIndex(d => d.url === url);
  if (i < 0) {
    S.devices.push({ url, token, name: name || new URL(url).hostname });
    i = S.devices.length - 1;
  } else {
    S.devices[i].token = token;
    if (name) S.devices[i].name = name;
  }
  store.set("devices", S.devices, "mr.");
  if (select) switchDevice(i, true);
  return i;
}

function switchDevice(i, quiet) {
  if (!S.devices[i]) return;
  releaseLocalPointers();
  S.cur = i;
  store.set("cur", i, "mr.");
  S.display = 0;
  S.info = null;
  live.wasConnected = false;
  live.wsOk = false;
  live.connectedAt = 0;
  live.frontApp = null;
  $("#devName").textContent = dev().name;
  document.title = `${dev().name} · Mac Monitor`;
  $("#frontApp").hidden = true;
  $("#dispBtn").hidden = true;
  resetView();
  connect();
  if (!quiet) toast(`Beralih ke ${dev().name}`);
  renderDevices();
}

// ---------------------------------------------------------------- canvas fit & local zoom/pan
const canvas = $("#frame");
const ctx2d = canvas.getContext("2d");
const view = { s: 1, x: 0, y: 0 };

function fitCanvas() {
  const stage = $("#stage");
  const wrap = $("#screenWrap");
  const d = (S.info?.displays || [])[S.display];
  const aspect = d ? d.w / d.h : (live.sw && live.sh ? live.sw / live.sh : 16 / 10);
  const pad = document.body.classList.contains("zen") ? 0 : 12;
  const maxW = Math.max(120, stage.clientWidth - pad * 2);
  const maxH = Math.max(90, stage.clientHeight - pad * 2);
  let w = maxW, h = w / aspect;
  if (h > maxH) { h = maxH; w = h * aspect; }
  wrap.style.width = Math.floor(w) + "px";
  wrap.style.height = Math.floor(h) + "px";
  applyView();
}

function applyView() {
  const wrap = $("#screenWrap");
  const w = wrap.clientWidth, h = wrap.clientHeight;
  view.s = Math.min(5, Math.max(1, view.s));
  if (view.s <= 1.005) { view.s = 1; view.x = 0; view.y = 0; }
  else {
    view.x = Math.min(0, Math.max(w - w * view.s, view.x));
    view.y = Math.min(0, Math.max(h - h * view.s, view.y));
  }
  $("#viewport").style.transform = view.s > 1 ? `translate(${view.x}px, ${view.y}px) scale(${view.s})` : "";
  $("#remoteCursor").style.transform = `translate(-1px, -1px) scale(${1 / view.s})`;
  $("#zoomResetBtn").textContent = view.s > 1 ? `${Math.round(view.s * 100)}%` : "Fit";
  document.body.classList.toggle("is-zoomed", view.s > 1);
}

function resetView() {
  view.s = 1; view.x = 0; view.y = 0;
  applyView();
  scheduleCfg();
}

function zoomAt(factor, clientX, clientY) {
  const wrap = $("#screenWrap");
  const r = wrap.getBoundingClientRect();
  const lx = clientX != null ? clientX - r.left : r.width / 2;
  const ly = clientY != null ? clientY - r.top : r.height / 2;
  const px = (lx - view.x) / view.s;
  const py = (ly - view.y) / view.s;
  const next = Math.min(5, Math.max(1, view.s * factor));
  view.s = next;
  view.x = lx - px * next;
  view.y = ly - py * next;
  applyView();
  scheduleCfg();
}

function applyInfo(j) {
  S.info = j;
  if (dev()) {
    dev().name = j.name;
    store.set("devices", S.devices, "mr.");
  }
  $("#devName").textContent = j.name;
  document.title = `${j.name} · Mac Monitor`;
  const ds = j.displays || [];
  $("#dispBtn").hidden = ds.length < 2;
  $("#dispLabel").textContent = `Display ${S.display + 1}/${ds.length}`;
  const d = ds[S.display];
  if (d) { live.sw = d.w; live.sh = d.h; }
  fitCanvas();
  renderDevices();
}

// ---------------------------------------------------------------- live WebSocket + poll fallback
const live = {
  seq: 0, moveSeq: 0, ws: null, gen: 0, mode: "ws", fails: 0,
  frames: 0, fps: 0, t0: performance.now(), sw: 0, sh: 0,
  cursor: { x: 0.5, y: 0.5 }, localAt: 0, drawn: 0, got: 0,
  rtt: null, net: null, state: "idle", connectedAt: 0, wasConnected: false,
  frontApp: null,
};

function setOverlay(state, title, sub, opts = {}) {
  live.state = state;
  const dot = $("#connDot");
  dot.className = "dot " + (state === "live" ? "dot-live" : state === "connecting" ? "dot-warn" : state === "error" ? "dot-err" : "dot-idle");
  const ov = $("#overlay");
  if (state === "live") { ov.hidden = true; return; }
  ov.hidden = false;
  $("#overlaySpinner").hidden = !opts.spinner;
  $("#overlayTitle").textContent = title || "";
  $("#overlaySub").textContent = sub || "";
  $("#retryBtn").hidden = !opts.retry;
  $("#openAddBtn").hidden = !opts.add;
}

function frameSpec() {
  const qq = QUALITY[S.quality] || QUALITY.auto;
  const wrapW = $("#screenWrap").clientWidth || window.innerWidth;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  // When zoomed in locally, request full preset width so zoomed text stays razor-sharp
  const wantW = Math.round(wrapW * dpr * Math.max(1, view.s));
  const w = Math.max(640, Math.min(3200, Math.min(qq.w, wantW)));
  return { w, q: qq.q };
}

function sendCfg() {
  const ws = live.ws;
  if (ws && ws.readyState === 1) {
    ws.send(JSON.stringify({
      t: "cfg",
      ...frameSpec(),
      quality: S.quality,
      fps: S.fps,
      d: S.display,
      lockOnLeave: S.lockLeave,
      watchOnly: S.watchOnly,
    }));
  }
}

let cfgTimer = null;
function scheduleCfg(ms = 220) {
  clearTimeout(cfgTimer);
  cfgTimer = setTimeout(sendCfg, ms);
}

function wsUrl() {
  const u = new URL(dev().url);
  return `${u.protocol === "https:" ? "wss:" : "ws:"}//${u.host}/api/ws?token=${encodeURIComponent(dev().token)}`;
}

function disconnect() {
  live.gen++;
  if (live.ws) {
    const w = live.ws;
    live.ws = null;
    w.onclose = null;
    try { w.close(); } catch {}
  }
}

function connect() {
  disconnect();
  const gen = live.gen;
  if (!dev()) {
    setOverlay("idle", "Belum ada Mac terhubung", "Jalankan Mac Remote di Mac target, lalu buka link /monitor atau tambahkan link di bawah.", { add: true });
    return;
  }
  if (document.hidden && !S.keepAlive) return;
  if (live.mode === "poll") { pollLoop(gen); return; }
  setOverlay("connecting", `Menyambung ke ${dev().name}…`, dev().url, { spinner: true });
  let opened = false;
  let ws;
  try { ws = new WebSocket(wsUrl()); } catch { live.mode = "poll"; return connect(); }
  ws.binaryType = "arraybuffer";
  live.ws = ws;
  ws.onopen = () => {
    if (gen !== live.gen) return;
    opened = true;
    live.wsOk = true;
    live.fails = 0;
    const reconnected = live.wasConnected;
    live.wasConnected = true;
    live.connectedAt = Date.now();
    sendCfg();
    flushInput();
    if (reconnected) {
      playAlertTone("up");
      toast(`✓ Tersambung kembali ke ${dev().name}`);
    }
  };
  ws.onmessage = e => {
    if (gen !== live.gen) return;
    if (typeof e.data === "string") onText(JSON.parse(e.data));
    else onFrame(e.data, ws);
  };
  ws.onclose = () => {
    if (gen !== live.gen) return;
    live.ws = null;
    if (!opened && !live.wsOk && ++live.fails >= 2) {   // it worked before: the Mac is only away for a moment
      live.mode = "poll";
      toast("WebSocket diblokir jaringan: beralih ke mode HTTP fallback", 4000);
      return connect();
    }
    if (opened && live.wasConnected) playAlertTone("down");
    setOverlay("error", `Koneksi ke ${dev().name} terputus`, "Mencoba menyambung ulang secara otomatis…", { spinner: true, retry: true });
    setTimeout(() => { if (gen === live.gen) connect(); }, opened ? 700 : 1800);
  };
}

function onText(m) {
  if (m.t === "pong") { live.rtt = Math.round(performance.now() - m.ts); return; }
  if (m.t === "clip") return onMacClip(m.s);
  if (m.t === "app") return onFrontApp(m);
  if (m.t === "info") { applyInfo({ ok: true, ...m }); }
  else if (m.t === "cursor") setCursor(m.c);
  else if (m.t === "error") {
    toast(`${dev().name}: ${m.error}`, 3500);
    if (live.state !== "live") setOverlay("error", dev().name, m.error, { retry: true });
  }
}

async function drawJpeg(blob) {
  const bmp = await createImageBitmap(blob);
  if (canvas.width !== bmp.width || canvas.height !== bmp.height) {
    canvas.width = bmp.width;
    canvas.height = bmp.height;
  }
  ctx2d.drawImage(bmp, 0, 0);
  if (bmp.close) bmp.close();
}

async function onFrame(buf, ws) {
  const hl = new DataView(buf).getUint32(0);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hl)));
  if (head.t !== "frame") return;
  const n = ++live.got;
  try {
    const blob = new Blob([new Uint8Array(buf, 4 + hl)], { type: "image/jpeg" });
    if (n > live.drawn) {
      await drawJpeg(blob);
      live.drawn = Math.max(live.drawn, n);
    }
  } catch {}
  if (ws.readyState === 1) ws.send('{"t":"ack"}');
  if (head.sw && (live.sw !== head.sw || live.sh !== head.sh)) {
    live.sw = head.sw; live.sh = head.sh;
    fitCanvas();
  }
  live.net = { kb: head.kb, w: head.w, h: head.h, lag: head.lag, auto: head.auto };
  setCursor(head.c);
  live.frames++;
  if (live.state !== "live") setOverlay("live");
}

async function pollLoop(gen) {
  let since = "";
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  try {
    const r = await fetch(api("/api/info"));
    const j = await r.json();
    if (!j.ok) throw new Error(j.error || r.status);
    applyInfo(j);
    live.connectedAt = Date.now();
  } catch (e) {
    setOverlay("error", `Gagal menyambung ke ${dev().name}`, e.message, { retry: true });
  }
  while (gen === live.gen) {
    if (document.hidden && !S.keepAlive) { await sleep(400); continue; }
    const t0 = performance.now();
    const { w, q } = frameSpec();
    try {
      const r = await fetch(api("/api/frame", `&w=${w}&q=${q}&d=${S.display}&since=${since}`), { cache: "no-store" });
      if (r.status === 200) {
        await drawJpeg(await r.blob());
        since = r.headers.get("X-Frame") || "";
        live.frames++;
        live.net = { kb: 0, w: canvas.width, h: canvas.height, lag: Math.round(performance.now() - t0), auto: false };
      } else if (r.status !== 204) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.error || "HTTP " + r.status);
      }
      setCursor((r.headers.get("X-Cursor") || "").split(",").map(Number));
      if (live.state !== "live") setOverlay("live");
    } catch (e) {
      setOverlay("error", `Terputus dari ${dev().name}`, e.message, { retry: true });
      await sleep(1400);
    }
    const wait = 1000 / S.fps - (performance.now() - t0);
    if (wait > 0) await sleep(wait);
  }
}

// Ping & telemetry loop
setInterval(() => {
  const ws = live.ws;
  if (ws && ws.readyState === 1 && (!document.hidden || S.keepAlive)) {
    ws.send(JSON.stringify({ t: "ping", ts: performance.now() }));
  }
}, 2000);

function formatUptime(ms) {
  if (!ms || ms < 0) return "–";
  const s = Math.floor(ms / 1000);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const pad = n => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

setInterval(() => {
  const now = performance.now();
  live.fps = Math.round(live.frames * 1000 / Math.max(1, now - live.t0));
  live.frames = 0;
  live.t0 = now;
  const on = (live.ws && live.ws.readyState === 1) || (live.mode === "poll" && live.state === "live");
  const rtt = on && live.rtt != null ? ` · ${live.rtt} ms` : "";
  $("#fpsText").textContent = !dev() ? "Offline" : !on ? "Putus…" : (live.fps ? `${live.fps} fps` : "Live") + rtt;

  if (!$("#statsHud").hidden) {
    const n = live.net;
    $("#hudState").textContent = on ? (live.mode === "poll" ? "HTTP Fallback" : "WebSocket Live") : "Terputus";
    $("#hudRes").textContent = n ? `${n.w}×${n.h || canvas.height}px` : "–";
    $("#hudFps").textContent = n ? `${live.fps} fps · ${n.kb || "–"} KB` : `${live.fps} fps`;
    $("#hudRtt").textContent = live.rtt != null ? `${live.rtt} ms` : "–";
    $("#hudLag").textContent = n ? `${n.lag} ms` : "–";
    $("#hudQuality").textContent = (QUALITY[S.quality]?.label || S.quality) + (S.watchOnly ? " · Watch" : " · Control");
    $("#hudApp").textContent = live.frontApp?.name || "–";
    $("#hudUptime").textContent = on && live.connectedAt ? formatUptime(Date.now() - live.connectedAt) : "–";
  }
}, 1000);

function onFrontApp(app) {
  live.frontApp = app;
  const pill = $("#frontApp");
  if (app && app.name) {
    $("#frontAppName").textContent = app.name;
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

// ---------------------------------------------------------------- remote cursor rendering
function updateCursorVisibility() {
  const hideLocal = !S.watchOnly && S.cursorMode === "remote";
  document.body.classList.toggle("cursor-hide", hideLocal);
  const hideRemote = !S.watchOnly && S.cursorMode === "local";
  $("#remoteCursor").classList.toggle("hidden", hideRemote);
}

function placeCursor() {
  const c = $("#remoteCursor");
  c.style.left = live.cursor.x * 100 + "%";
  c.style.top = live.cursor.y * 100 + "%";
}

function setCursor(c) {
  if (!c || !isFinite(c[0]) || !isFinite(c[1])) return;
  if (c.length > 2 && isFinite(c[2])) {
    if (c[2] < live.moveSeq) return;
  } else if (performance.now() - live.localAt < 350) return;
  if (Math.abs(live.cursor.x - c[0]) < 1e-4 && Math.abs(live.cursor.y - c[1]) < 1e-4) return;
  live.cursor = { x: c[0], y: c[1] };
  placeCursor();
}

function predict(ev) {
  if (ev.t === "moveTo") {
    live.cursor = { x: ev.x, y: ev.y };
    live.localAt = performance.now();
    placeCursor();
  }
}

// ---------------------------------------------------------------- input queue (blocked in Watch-Only)
const queue = [];
let rafPending = false, httpSending = false;

function send(ev, allowInWatch = false) {
  if (!dev()) return;
  if (S.watchOnly && !allowInWatch) return;
  predict(ev);
  const last = queue[queue.length - 1];
  if (last && ev.t === "moveTo" && last.t === "moveTo") {
    last.x = ev.x; last.y = ev.y; last.d = ev.d;
  } else if (last && ev.t === "scroll" && last.t === "scroll") {
    last.dx += ev.dx; last.dy += ev.dy;
  } else {
    queue.push(ev);
  }
  if (ev.t === "moveTo" || ev.t === "scroll") {
    if (!rafPending) { rafPending = true; requestAnimationFrame(() => { rafPending = false; flushInput(); }); }
  } else {
    flushInput();
  }
}

function flushInput() {
  if (!queue.length) return;
  if (S.watchOnly) { queue.length = 0; return; }
  const ws = live.ws;
  if (ws && ws.readyState === 1) {
    const ev = queue.splice(0);
    const seq = ++live.seq;
    if (ev.some(e => e.t === "move" || e.t === "moveTo")) live.moveSeq = seq;
    ws.send(JSON.stringify({ t: "input", ev, seq }));
    return;
  }
  if (live.mode === "poll") httpFlush();
}

async function httpFlush() {
  if (httpSending || !queue.length) return;
  httpSending = true;
  const batch = queue.splice(0);
  try {
    const r = await fetch(api("/api/input"), { method: "POST", headers: { "Content-Type": "text/plain" }, body: JSON.stringify(batch) });
    if (!r.ok) { const j = await r.json().catch(() => ({})); toast("✗ " + (j.error || r.status)); }
  } catch (e) { toast("✗ input: " + e.message); }
  httpSending = false;
  if (queue.length) httpFlush();
}

// ---------------------------------------------------------------- Watch-Only / Control Mode
function setWatchOnly(on, quiet = false) {
  const prev = S.watchOnly;
  S.watchOnly = !!on;
  store.set("watchOnly", S.watchOnly);
  if (S.watchOnly) {
    releaseLocalPointers();
    queue.length = 0;
  }
  document.body.classList.toggle("mode-watch", S.watchOnly);
  document.body.classList.toggle("mode-control", !S.watchOnly);
  $("#watchBtn").classList.toggle("active", S.watchOnly);
  $("#controlBtn").classList.toggle("active", !S.watchOnly);
  updateCursorVisibility();
  updateKeyboardLock();
  if (prev !== S.watchOnly) sendCfg();
  if (!quiet) {
    toast(S.watchOnly ? "👁 Watch-Only aktif — input dikunci" : "🖱 Control aktif — mouse & keyboard terhubung");
  }
  if (!S.watchOnly) $("#stage").focus();
}

// ---------------------------------------------------------------- Desktop Mouse, Trackpad & Pan
function screenPoint(e) {
  const r = canvas.getBoundingClientRect();
  if (!r.width || !r.height) return { x: 0.5, y: 0.5 };
  return {
    x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
    y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)),
  };
}

function eventMods(e) {
  const mods = [];
  if (e.metaKey) mods.push("command");
  if (e.ctrlKey) mods.push("control");
  if (e.altKey) mods.push("option");
  if (e.shiftKey) mods.push("shift");
  return mods;
}

const BTN_MAP = { 0: "left", 1: "middle", 2: "right" };
const ptr = {
  downBtn: null, downId: null, downClicks: 1,
  lastClickAt: 0, lastClickBtn: null, lastClickX: 0, lastClickY: 0, clickCount: 0,
  panning: false, panX: 0, panY: 0, panVX: 0, panVY: 0,
  watchHintAt: 0,
};

function releaseLocalPointers() {
  if (ptr.downBtn) {
    const b = ptr.downBtn;
    ptr.downBtn = null;
    ptr.downId = null;
    if (!S.watchOnly) send({ t: "up", b, n: ptr.downClicks });
  }
  ptr.panning = false;
  document.body.classList.remove("is-panning");
}

function bindScreenPointer() {
  const wrap = $("#screenWrap");
  let pinchAcc = 0;

  wrap.addEventListener("contextmenu", e => e.preventDefault());

  wrap.addEventListener("pointerdown", e => {
    closePopovers();
    $("#stage").focus();

    if (S.watchOnly) {
      if (view.s > 1 && e.button === 0) {
        ptr.panning = true;
        ptr.downId = e.pointerId;
        ptr.panX = e.clientX; ptr.panY = e.clientY;
        ptr.panVX = view.x; ptr.panVY = view.y;
        document.body.classList.add("is-panning");
        try { wrap.setPointerCapture(e.pointerId); } catch {}
      } else {
        const now = performance.now();
        if (now - ptr.watchHintAt > 5000) {
          ptr.watchHintAt = now;
          toast("Mode Watch-Only aktif — klik Control (⌃⌥L) untuk kendalikan", 2400);
        }
      }
      return;
    }

    const b = BTN_MAP[e.button];
    if (!b) return;
    e.preventDefault();
    try { wrap.setPointerCapture(e.pointerId); } catch {}

    // Track multi-click count reliably across Safari/Chrome PointerEvents
    const now = performance.now();
    if (e.detail && e.detail >= 1) {
      ptr.clickCount = Math.min(3, e.detail);
    } else if (ptr.lastClickBtn === b && now - ptr.lastClickAt < 450 && Math.hypot(e.clientX - ptr.lastClickX, e.clientY - ptr.lastClickY) < 6) {
      ptr.clickCount = Math.min(3, ptr.clickCount + 1);
    } else {
      ptr.clickCount = 1;
    }
    ptr.lastClickAt = now;
    ptr.lastClickBtn = b;
    ptr.lastClickX = e.clientX;
    ptr.lastClickY = e.clientY;

    ptr.downBtn = b;
    ptr.downId = e.pointerId;
    ptr.downClicks = ptr.clickCount;

    const p = screenPoint(e);
    send({ t: "moveTo", x: p.x, y: p.y, d: S.display });
    send({ t: "down", b, n: ptr.downClicks, mods: eventMods(e) });
  });

  wrap.addEventListener("pointermove", e => {
    if (ptr.panning && e.pointerId === ptr.downId) {
      view.x = ptr.panVX + (e.clientX - ptr.panX);
      view.y = ptr.panVY + (e.clientY - ptr.panY);
      applyView();
      return;
    }
    if (S.watchOnly) return;
    const p = screenPoint(e);
    send({ t: "moveTo", x: p.x, y: p.y, d: S.display });
  });

  const endPointer = e => {
    if (ptr.panning && e.pointerId === ptr.downId) {
      ptr.panning = false;
      ptr.downId = null;
      document.body.classList.remove("is-panning");
      return;
    }
    if (!ptr.downBtn || e.pointerId !== ptr.downId) return;
    const b = ptr.downBtn;
    const n = ptr.downClicks;
    ptr.downBtn = null;
    ptr.downId = null;
    if (!S.watchOnly) {
      const p = screenPoint(e);
      send({ t: "moveTo", x: p.x, y: p.y, d: S.display });
      send({ t: "up", b, n, mods: eventMods(e) });
    }
  };
  wrap.addEventListener("pointerup", endPointer);
  wrap.addEventListener("pointercancel", endPointer);

  // 2-finger trackpad scroll + trackpad pinch-to-zoom (ctrlKey === true on macOS browsers)
  wrap.addEventListener("wheel", e => {
    e.preventDefault();
    if (e.ctrlKey) {
      if (S.watchOnly || S.pinchMode === "local") {
        zoomAt(Math.exp(-e.deltaY * 0.012), e.clientX, e.clientY);
      } else {
        pinchAcc += e.deltaY;
        if (pinchAcc < -24) { send({ t: "action", a: "zoomIn" }); pinchAcc = 0; }
        else if (pinchAcc > 24) { send({ t: "action", a: "zoomOut" }); pinchAcc = 0; }
      }
      return;
    }

    if (S.watchOnly) {
      if (view.s > 1) {
        view.x -= e.deltaX;
        view.y -= e.deltaY;
        applyView();
      }
      return;
    }

    const mult = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 300 : 1;
    const dir = S.invertScroll ? 1 : -1;
    const k = S.scrollSpeed * mult * dir;
    const p = screenPoint(e);
    send({ t: "moveTo", x: p.x, y: p.y, d: S.display });
    send({ t: "scroll", dx: e.deltaX * k, dy: e.deltaY * k });
  }, { passive: false });
}

// ---------------------------------------------------------------- Desktop Keyboard Passthrough
const CODE_KEYS = {
  Space: "space", Enter: "return", NumpadEnter: "return", Backspace: "delete", Tab: "tab", Escape: "escape",
  ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down", Delete: "forwarddelete",
  Home: "home", End: "end", PageUp: "pageup", PageDown: "pagedown",
  Minus: "-", Equal: "=", BracketLeft: "[", BracketRight: "]", Backslash: "\\",
  Semicolon: ";", Quote: "'", Comma: ",", Period: ".", Slash: "/", Backquote: "`",
};

function codeToKey(code) {
  if (CODE_KEYS[code]) return CODE_KEYS[code];
  let m = /^Key([A-Z])$/.exec(code);
  if (m) return m[1].toLowerCase();
  m = /^(?:Digit|Numpad)(\d)$/.exec(code);
  if (m) return m[1];
  m = /^F(\d{1,2})$/.exec(code);
  if (m && +m[1] <= 20) return "f" + m[1];
  return null;
}

function hasOpenModal() {
  return !$("#settingsDrawer").hidden || !$("#clipDrawer").hidden;
}

function bindKeyboard() {
  document.addEventListener("keydown", e => {
    const inField = e.target?.closest && e.target.closest("input, textarea, select");

    // Local Mac Monitor hotkeys (Ctrl + Option + key)
    if (!inField && e.ctrlKey && e.altKey && !e.metaKey) {
      if (e.code === "KeyL") { e.preventDefault(); setWatchOnly(!S.watchOnly); return; }
      if (e.code === "KeyF") { e.preventDefault(); toggleFullscreen(); return; }
      if (e.code === "Digit0") { e.preventDefault(); resetView(); return; }
    }

    if (e.code === "Escape") {
      if (hasOpenModal() || !$("#shortcutsPop").hidden || !$("#devPop").hidden) {
        e.preventDefault();
        closeDrawers();
        closePopovers();
        return;
      }
    }

    if (S.watchOnly || !dev() || inField || hasOpenModal()) return;
    if (e.isComposing || e.key === "Process") return;

    const k = codeToKey(e.code);
    const hasMod = e.metaKey || e.ctrlKey || e.altKey;
    if (k) {
      e.preventDefault();
      send({ t: "key", k, mods: eventMods(e) });
    } else if (!hasMod && e.key && e.key.length === 1) {
      e.preventDefault();
      send({ t: "text", s: e.key });
    }
  });

  window.addEventListener("blur", releaseLocalPointers);
}

function updateKeyboardLock() {
  if (!navigator.keyboard || !navigator.keyboard.lock) return;
  try {
    if (document.fullscreenElement && !S.watchOnly) {
      navigator.keyboard.lock(["Escape", "KeyW", "KeyT", "KeyN", "KeyR", "Tab"]);
    } else if (navigator.keyboard.unlock) {
      navigator.keyboard.unlock();
    }
  } catch {}
}

// ---------------------------------------------------------------- Clipboard 2-way
const clipHistory = [];
let clipToastTimer = null;

function onMacClip(text) {
  if (!text) return;
  if (!clipHistory.length || clipHistory[0].text !== text) {
    clipHistory.unshift({ text, at: new Date() });
    if (clipHistory.length > 20) clipHistory.pop();
  }
  $("#clipBadge").hidden = false;
  renderClipHistory();
  $("#clipToastText").textContent = text.replace(/\s+/g, " ").slice(0, 140);
  $("#clipToast").hidden = false;
  clearTimeout(clipToastTimer);
  clipToastTimer = setTimeout(() => ($("#clipToast").hidden = true), 10000);
}

async function copyLocal(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch {}
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;left:-9999px;top:0";
  document.body.append(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch {}
  ta.remove();
  return ok;
}

function renderClipHistory() {
  const box = $("#clipHistory");
  $("#clipCopyLatestBtn").hidden = !clipHistory.length;
  if (!clipHistory.length) {
    box.innerHTML = '<p class="empty-note">Belum ada teks yang di-copy dari Mac target di sesi ini.</p>';
    return;
  }
  box.innerHTML = "";
  clipHistory.forEach((item, idx) => {
    const div = document.createElement("div");
    div.className = "clip-item";
    const t = item.at.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    div.innerHTML = `<pre>${escapeHtml(item.text.slice(0, 1200))}</pre>
      <div class="clip-item-foot"><span>${t} · ${item.text.length} kar</span>
      <button class="btn-xs" data-clip-idx="${idx}">Salin ke MacBook</button></div>`;
    box.append(div);
  });
}

function sendClip(paste) {
  const text = $("#clipInput").value;
  if (!text) { toast("Kotak teks masih kosong"); return; }
  const ws = live.ws;
  if (!ws || ws.readyState !== 1) { toast("Belum tersambung ke Mac target"); return; }
  if (paste && S.watchOnly) {
    ws.send(JSON.stringify({ t: "clipset", s: text, paste: false }));
    toast("📋 Masuk clipboard Mac (tempel ⌘V dinonaktifkan saat Watch-Only)");
  } else {
    ws.send(JSON.stringify({ t: "clipset", s: text, paste }));
    toast(paste ? "📋 Dikirim & ditempel (⌘V) di Mac target" : "📋 Masuk clipboard Mac target");
  }
  closeDrawers();
}

// ---------------------------------------------------------------- File Upload + Drag & Drop
function uploadFiles(files) {
  if (!dev()) { toast("Belum ada Mac target"); return; }
  const list = [...files];
  if (!list.length) return;
  let i = 0;
  const next = () => {
    if (i >= list.length) return;
    const f = list[i++];
    const xhr = new XMLHttpRequest();
    xhr.open("POST", api("/api/upload", `&name=${encodeURIComponent(f.name)}`));
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = e => {
      if (e.lengthComputable) toast(`↑ Mengirim ${f.name}: ${Math.round(e.loaded * 100 / e.total)}%`, 5000);
    };
    xhr.onload = () => {
      let j = {};
      try { j = JSON.parse(xhr.responseText); } catch {}
      toast(j.ok ? `✓ ${j.name} → Downloads ${dev().name}` : `✗ ${f.name}: ${j.error || xhr.status}`, 3500);
      next();
    };
    xhr.onerror = () => { toast(`✗ ${f.name}: koneksi terputus`, 3500); next(); };
    xhr.send(f);
  };
  next();
}

function bindDragDrop() {
  let depth = 0;
  const drop = $("#dropOverlay");
  const hasFiles = e => e.dataTransfer && [...e.dataTransfer.types].includes("Files");

  window.addEventListener("dragenter", e => {
    if (!hasFiles(e) || !dev()) return;
    e.preventDefault();
    depth++;
    $("#dropTitle").textContent = `Lepas file untuk dikirim ke Downloads ${dev().name}`;
    drop.hidden = false;
  });
  window.addEventListener("dragover", e => {
    if (!hasFiles(e) || !dev()) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  });
  window.addEventListener("dragleave", e => {
    if (!hasFiles(e)) return;
    depth = Math.max(0, depth - 1);
    if (depth === 0) drop.hidden = true;
  });
  window.addEventListener("drop", e => {
    depth = 0;
    drop.hidden = true;
    if (!hasFiles(e) || !dev()) return;
    e.preventDefault();
    if (e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
  });
}

// ---------------------------------------------------------------- Snapshot PNG
function takeSnapshot() {
  if (!canvas.width || !canvas.height) { toast("Belum ada frame layar untuk disimpan"); return; }
  const name = (dev()?.name || "Mac").replace(/[^a-zA-Z0-9_-]+/g, "_");
  const d = new Date();
  const p = n => String(n).padStart(2, "0");
  const ts = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}_${p(d.getHours())}-${p(d.getMinutes())}-${p(d.getSeconds())}`;
  canvas.toBlob(blob => {
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${name}_${ts}.png`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`📷 Snapshot tersimpan (${name}_${ts}.png)`);
  }, "image/png");
}

// ---------------------------------------------------------------- Fullscreen / Zen Mode
let hideBarTimer = null;

function setZen(on) {
  document.body.classList.toggle("zen", on);
  $("#fullBtn").classList.toggle("active", on);
  if (on) {
    scheduleBarHide(1600);
  } else {
    clearTimeout(hideBarTimer);
    document.body.classList.remove("bar-hidden");
  }
  fitCanvas();
  scheduleCfg(260);
  updateKeyboardLock();
}

function scheduleBarHide(ms = 1400) {
  clearTimeout(hideBarTimer);
  if (!document.body.classList.contains("zen")) return;
  if (hasOpenModal() || !$("#shortcutsPop").hidden || !$("#devPop").hidden) return;
  hideBarTimer = setTimeout(() => {
    if (document.body.classList.contains("zen")) document.body.classList.add("bar-hidden");
  }, ms);
}

function revealBar() {
  clearTimeout(hideBarTimer);
  document.body.classList.remove("bar-hidden");
}

async function toggleFullscreen() {
  const isFs = Boolean(document.fullscreenElement);
  const isZen = document.body.classList.contains("zen");
  if (isFs) {
    try { await document.exitFullscreen(); } catch {}
    setZen(false);
    return;
  }
  if (isZen) {
    setZen(false);
    return;
  }
  try {
    if (document.documentElement.requestFullscreen) {
      await document.documentElement.requestFullscreen();
    }
  } catch {}
  setZen(true);
}

// ---------------------------------------------------------------- Popovers, Drawers & Settings
function closePopovers() {
  $("#shortcutsPop").hidden = true;
  $("#devPop").hidden = true;
  $("#shortcutsBtn").classList.remove("active");
}

function closeDrawers() {
  $("#clipDrawer").hidden = true;
  $("#settingsDrawer").hidden = true;
  $("#clipBtn").classList.remove("active");
  $("#settingsBtn").classList.remove("active");
}

function renderDevices() {
  // Quick popover list
  const pop = $("#devPopList");
  pop.innerHTML = "";
  if (!S.devices.length) {
    pop.innerHTML = '<p class="empty-note" style="padding:6px">Belum ada Mac tersimpan.</p>';
  } else {
    S.devices.forEach((d, i) => {
      const btn = document.createElement("button");
      btn.className = "dev-pop-item" + (i === S.cur ? " cur" : "");
      btn.innerHTML = `<div><strong>${escapeHtml(d.name)}</strong><small>${escapeHtml(d.url)}</small></div>
        <span class="dot ${i === S.cur && live.state === "live" ? "dot-live" : "dot-idle"}"></span>`;
      btn.onclick = () => { closePopovers(); if (i !== S.cur) switchDevice(i); };
      pop.append(btn);
    });
  }

  // Settings drawer device list
  const list = $("#devList");
  list.innerHTML = S.devices.length ? "" : '<p class="empty-note">Belum ada Mac. Tempel link dari server di bawah.</p>';
  S.devices.forEach((d, i) => {
    const row = document.createElement("div");
    row.className = "dev-row" + (i === S.cur ? " cur" : "");
    row.innerHTML = `<div class="dev-meta"><strong>${escapeHtml(d.name)}</strong><small>${escapeHtml(d.url)}</small></div>
      <button class="btn-xs ${i === S.cur ? "active" : ""}" data-use="${i}">${i === S.cur ? "Aktif" : "Buka"}</button>
      <button class="btn-xs" data-del="${i}">Hapus</button>`;
    list.append(row);
  });
}

function syncSettingsUI() {
  $("#setQuality").value = S.quality;
  $("#setFps").value = String(S.fps);
  $("#setKeepAlive").checked = S.keepAlive;
  $("#setAlertDisc").checked = S.alertDisc;
  $("#setHud").checked = S.showHud;
  $("#setLockLeave").checked = S.lockLeave;
  $("#setCursorMode").value = S.cursorMode;
  $("#setScrollSpeed").value = String(S.scrollSpeed);
  $("#setInvertScroll").checked = S.invertScroll;
  $("#setPinchMode").value = S.pinchMode;
  $("#statsHud").hidden = !S.showHud;
  $("#statsBtn").classList.toggle("active", S.showHud);
  updateCursorVisibility();
  renderDevices();
}

function bindUI() {
  // Mode toggle
  $("#watchBtn").onclick = () => setWatchOnly(true);
  $("#controlBtn").onclick = () => setWatchOnly(false);
  $("#watchIndicator").onclick = () => setWatchOnly(false);

  // Device quick switcher
  $("#devBtn").onclick = e => {
    e.stopPropagation();
    const open = $("#devPop").hidden;
    closePopovers();
    if (open) { renderDevices(); $("#devPop").hidden = false; }
  };
  $("#manageDevsBtn").onclick = () => {
    closePopovers();
    closeDrawers();
    syncSettingsUI();
    $("#settingsDrawer").hidden = false;
    $("#settingsBtn").classList.add("active");
  };

  // Display switch
  $("#dispBtn").onclick = () => {
    const n = (S.info?.displays || []).length || 1;
    S.display = (S.display + 1) % n;
    applyInfo(S.info);
    sendCfg();
    toast(`Display ${S.display + 1} aktif`);
  };

  // Telemetry HUD
  const toggleHud = () => {
    S.showHud = !S.showHud;
    store.set("showHud", S.showHud);
    syncSettingsUI();
  };
  $("#statsBtn").onclick = toggleHud;
  $("#hudClose").onclick = () => { S.showHud = false; store.set("showHud", false); syncSettingsUI(); };

  // Local Zoom controls
  $("#zoomInBtn").onclick = () => zoomAt(1.3);
  $("#zoomOutBtn").onclick = () => zoomAt(1 / 1.3);
  $("#zoomResetBtn").onclick = resetView;

  // Shortcuts popover
  $("#shortcutsBtn").onclick = e => {
    e.stopPropagation();
    const open = $("#shortcutsPop").hidden;
    closePopovers();
    if (open) {
      $("#shortcutsPop").hidden = false;
      $("#shortcutsBtn").classList.add("active");
    }
  };
  $("#shortcutsPop").addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (S.watchOnly) {
      toast("Beralih ke mode Control dulu untuk mengirim shortcut", 2200);
      return;
    }
    if (b.dataset.act) {
      send({ t: "action", a: b.dataset.act });
      toast(`Dikirim: ${b.querySelector("span")?.textContent || b.dataset.act}`, 1400);
    } else if (b.dataset.key) {
      const mods = (b.dataset.mods || "").split(",").filter(Boolean);
      send({ t: "key", k: b.dataset.key, mods });
      toast(`Dikirim: ${b.querySelector("kbd")?.textContent || b.dataset.key}`, 1400);
    }
    closePopovers();
  });

  // Clipboard drawer
  $("#clipBtn").onclick = async () => {
    closePopovers();
    const wasHidden = $("#clipDrawer").hidden;
    closeDrawers();
    if (!wasHidden) return;
    $("#clipBadge").hidden = true;
    $("#clipDrawer").hidden = false;
    $("#clipBtn").classList.add("active");
    renderClipHistory();
    const box = $("#clipInput");
    box.value = "";
    try { const t = await navigator.clipboard.readText(); if (t) box.value = t; } catch {}
    box.focus();
  };
  $("#clipSendBtn").onclick = () => sendClip(false);
  $("#clipPasteBtn").onclick = () => sendClip(true);
  $("#clipCopyLatestBtn").onclick = async () => {
    if (!clipHistory.length) return;
    const ok = await copyLocal(clipHistory[0].text);
    toast(ok ? "📋 Tersalin ke clipboard MacBook" : "Gagal menyalin otomatis");
  };
  $("#clipHistory").addEventListener("click", async e => {
    const b = e.target.closest("[data-clip-idx]");
    if (!b) return;
    const item = clipHistory[+b.dataset.clipIdx];
    if (!item) return;
    const ok = await copyLocal(item.text);
    toast(ok ? "📋 Tersalin ke clipboard MacBook" : "Gagal menyalin otomatis");
  });
  $("#clipToastCopy").onclick = async () => {
    if (!clipHistory.length) return;
    const ok = await copyLocal(clipHistory[0].text);
    toast(ok ? "📋 Tersalin ke clipboard MacBook" : "Gagal menyalin otomatis");
    $("#clipToast").hidden = true;
  };
  $("#clipToastClose").onclick = () => ($("#clipToast").hidden = true);

  // Upload & Snapshot & Fullscreen
  $("#uploadBtn").onclick = () => $("#fileInput").click();
  $("#fileInput").addEventListener("change", e => {
    if (e.target.files.length) uploadFiles(e.target.files);
    e.target.value = "";
  });
  $("#snapBtn").onclick = takeSnapshot;
  $("#fullBtn").onclick = toggleFullscreen;

  // Settings drawer
  $("#settingsBtn").onclick = () => {
    closePopovers();
    const wasHidden = $("#settingsDrawer").hidden;
    closeDrawers();
    if (!wasHidden) return;
    syncSettingsUI();
    $("#settingsDrawer").hidden = false;
    $("#settingsBtn").classList.add("active");
  };
  $$("[data-close]").forEach(el => { el.onclick = closeDrawers; });

  // Overlay actions
  $("#retryBtn").onclick = () => { live.mode = "ws"; live.fails = 0; connect(); };
  $("#openAddBtn").onclick = () => {
    syncSettingsUI();
    $("#settingsDrawer").hidden = false;
    $("#addLink").focus();
  };

  // Device management
  $("#devList").addEventListener("click", e => {
    const u = e.target.closest("[data-use]");
    const d = e.target.closest("[data-del]");
    if (u) { switchDevice(+u.dataset.use); closeDrawers(); }
    if (d && confirm("Hapus Mac ini dari daftar?")) {
      S.devices.splice(+d.dataset.del, 1);
      store.set("devices", S.devices, "mr.");
      S.cur = Math.max(0, Math.min(S.cur, S.devices.length - 1));
      store.set("cur", S.cur, "mr.");
      if (dev()) switchDevice(S.cur, true);
      else { disconnect(); connect(); }
      renderDevices();
    }
  });

  $("#addForm").onsubmit = async e => {
    e.preventDefault();
    try {
      const raw = $("#addLink").value.trim();
      const u = new URL(raw);
      const token = u.searchParams.get("token");
      if (!token) throw new Error("Link tidak memiliki parameter ?token=");
      const r = await fetch(`${u.origin}/api/info?token=${encodeURIComponent(token)}`);
      const j = await r.json();
      if (!j.ok) throw new Error(j.error || "Gagal terhubung");
      addDevice(u.origin, token, j.name, true);
      $("#addLink").value = "";
      toast(`✓ ${j.name} ditambahkan`);
      closeDrawers();
    } catch (err) {
      toast("✗ " + err.message, 3500);
    }
  };

  // Settings bindings
  const bindSet = (id, key, conv, after) => $(id).addEventListener("change", e => {
    S[key] = conv(e.target.type === "checkbox" ? e.target.checked : e.target.value);
    store.set(key, S[key]);
    if (after) after();
  });
  bindSet("#setQuality", "quality", String, sendCfg);
  bindSet("#setFps", "fps", Number, sendCfg);
  $("#setMacRes").addEventListener("change", async e => {
    const val = e.target.value;
    const body = val === "restore" ? { d: S.display, restore: true }
      : { d: S.display, w: +val.split("x")[0], h: +val.split("x")[1] };
    const ws = live.ws;
    if (ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ t: "res", ...body }));
      toast("Mengubah resolusi layar Mac…", 1800);
      return;
    }
    try {
      const r = await fetch(api("/api/res"), { method: "POST", headers: { "Content-Type": "text/plain" }, body: JSON.stringify(body) });
      const j = await r.json();
      if (!j.ok) throw new Error(j.error || r.status);
      if (S.info && j.displays) applyInfo({ ...S.info, displays: j.displays });
      toast(`Resolusi Mac: ${j.w}×${j.h}`);
    } catch (err) { toast("✗ " + err.message, 3200); }
  });
  bindSet("#setKeepAlive", "keepAlive", Boolean);
  bindSet("#setAlertDisc", "alertDisc", Boolean);
  bindSet("#setHud", "showHud", Boolean, syncSettingsUI);
  bindSet("#setLockLeave", "lockLeave", Boolean, sendCfg);
  bindSet("#setCursorMode", "cursorMode", String, updateCursorVisibility);
  bindSet("#setScrollSpeed", "scrollSpeed", Number);
  bindSet("#setInvertScroll", "invertScroll", Boolean);
  bindSet("#setPinchMode", "pinchMode", String);

  // Outside click closes popovers
  document.addEventListener("click", e => {
    if (!e.target.closest("#shortcutsPop, #shortcutsBtn, #devPop, #devBtn")) closePopovers();
  });

  // Zen auto-hide bar reveal
  $("#revealZone").addEventListener("mouseenter", revealBar);
  $("#topbar").addEventListener("mouseenter", revealBar);
  $("#topbar").addEventListener("mouseleave", () => scheduleBarHide(1100));
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement && document.body.classList.contains("zen")) setZen(false);
    updateKeyboardLock();
  });

  // Resize & visibility
  let rz = null;
  window.addEventListener("resize", () => {
    fitCanvas();
    clearTimeout(rz);
    rz = setTimeout(sendCfg, 260);
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      releaseLocalPointers();
      if (!S.keepAlive) disconnect();
    } else if (dev() && !live.ws && live.mode === "ws") {
      connect();
    }
  });
}

// ---------------------------------------------------------------- boot
adoptLinkFromUrl();
bindScreenPointer();
bindKeyboard();
bindDragDrop();
bindUI();
setWatchOnly(S.watchOnly, true);
syncSettingsUI();
fitCanvas();
if (dev()) switchDevice(S.cur, true);
else connect();
placeCursor();
