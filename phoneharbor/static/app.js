/* PhoneExport interface. Plain JS, no build step. All device/backup text is escaped before display. */
"use strict";
const TOKEN = document.querySelector('meta[name="ph-token"]').content;
const DEMO = document.querySelector('meta[name="ph-demo"]').content === "true";
// words for the computer PhoneExport runs on
const ON_MAC = (document.querySelector('meta[name="ph-os"]') || {}).content !== "windows";
const PC = ON_MAC ? "Mac" : "PC";  // "this Mac" / "this PC"
const FILES = ON_MAC ? "Finder" : "File Explorer";
const BIN = ON_MAC ? "Trash" : "Recycle Bin";
const APPLE_APP = ON_MAC ? "Finder" : "Apple Devices";  // Apple's own app for iPhone backups
document.documentElement.dataset.os = ON_MAC ? "mac" : "windows";  // lets app.css adjust for Windows' taller font
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const main = $("#main");

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || (opts.body ? "POST" : "GET"),
    headers: { "X-PH-Token": TOKEN, ...(opts.body ? { "Content-Type": "application/json" } : {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (!res.ok) {
    const err = new Error((data && data.error) || `Something went wrong (${res.status}).`);
    err.data = data; err.status = res.status;
    throw err;
  }
  return data;
}
const post = (path, body = {}) => api(path, { method: "POST", body });
/* "Pictures › PhoneExport › 2026-11-26" instead of /Users/name/Pictures/PhoneExport/2026-11-26 (full path on hover) */
function friendlyPath(p) {
  if (!p) return "";
  const home = state.about && state.about.home;
  let rest = p;
  const win = p.includes("\\");  // Windows paths ignore letter case
  const same = (a, b) => (win ? a.toLowerCase() === b.toLowerCase() : a === b);
  if (home && p.length > home.length + 1 && same(p.slice(0, home.length), home) && "/\\".includes(p[home.length])) rest = p.slice(home.length + 1);
  const parts = rest.split(/[\\/]+/).filter(Boolean);
  if (rest === p && parts[0] === "Volumes" && parts.length > 1) parts.shift();  // an external drive: its name first
  if (!parts.length) return p;
  return (parts.length > 4 ? [parts[0], "…", ...parts.slice(-2)] : parts).join(" › ");
}
const pathHtml = (p) => `<b class="path" title="${esc(p || "")}">${esc(friendlyPath(p))}</b>`;
const destLine = (p, action, label = "Save to") => `<span class="muted small">${label} ${pathHtml(p)}</span> <button class="btn link small" data-action="${action}">Change…</button>`;
const authUrl = (u) => `${u}${u.includes("?") ? "&" : "?"}t=${encodeURIComponent(TOKEN)}`;

function newDataSlot() { return { session: null, device: "", ios: "", backupDate: null, counts: {}, labels: {}, tab: "contacts", items: {}, totals: {}, query: "", dest: null, includeChats: true, makePdf: true, recoverSource: "messages", recover: {}, chatapps: null, open: new Set(), files: { domains: null, domain: null, path: "", entries: null } }; }
function newChatSlot() { return { session: null, source: null, label: "", device: "", chats: [], chatId: null, checked: new Set(), query: "", preview: null, dest: null, attachments: true, makePdf: true }; }
const state = {
  page: "overview", devices: [], udid: null, deviceError: null, needsApple: false,
  info: null, infoFor: null, infoAt: 0, infoError: null,
  photos: null, photosFor: null, photosError: null, photoFilter: "all", selected: new Set(), anchor: null, shown: 600, photoDest: null,
  apps: null, appsFor: null, appsError: null, appsQuery: "",
  backups: null,
  chat: { messages: newChatSlot(), whatsapp: newChatSlot() },
  data: newDataSlot(),
  media: { tab: "music", music: null, books: null, sel: new Set(), for: null, error: null },
  xfer: { tile: "whatsapp", mode: "whatsapp", from: null, to: null, check: null, checking: false },
  conv: { paths: [], info: null, nextTo: false, dest: null, photo: "jpeg", video: "1080p" },
  opts: { convertHeic: false, includeLive: true },
  jobs: new Map(),
};

/* ---------------- formatting ---------------- */
function fmtBytes(n) {
  if (n == null) return "–";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; let v = Number(n);
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++; }
  return `${v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(1)} ${u[i]}`;
}
function fmtDate(iso, withTime = true) {
  if (!iso) return "–";
  const d = new Date(iso);
  return d.toLocaleString(undefined, withTime ? { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short", year: "numeric" });
}
function ago(iso) {
  if (!iso) return "never";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}
const device = () => state.devices.find((d) => d.udid === state.udid) || null;
const ready = () => device() && device().state === "ready";

/* ---------------- devices ---------------- */
async function refreshDevices() {
  try {
    const data = await api("/api/devices");
    const hadError = !!state.deviceError;
    state.deviceError = null;
    if (state.needsApple !== !!data.needs_apple_devices) { state.needsApple = !!data.needs_apple_devices; renderSide(); render(); }
    else if (hadError) renderSide();
    const pageSig = (list) => JSON.stringify(list.map((d) => [d.udid, d.state]));
    const sideSig = (list) => JSON.stringify(list.map((d) => [d.udid, d.state, d.connection, d.name, d.message]));
    const beforePage = pageSig(state.devices), beforeSide = sideSig(state.devices), prevUdid = state.udid, prev = device();
    state.devices = data.devices;
    if (prevUdid && !state.devices.some((d) => d.udid === prevUdid) && prev && prev.state === "ready") {
      state.lost = { udid: prevUdid, name: prev.name, at: Date.now() };  // e.g. a Wi-Fi drop: say so, keep its pages
    }
    const cameBack = !!(state.lost && state.devices.some((d) => d.udid === state.lost.udid));
    if (cameBack) {
      // the same phone again: keep its photos and selection, unless the user has picked another device meanwhile
      if (!state.udid || state.udid === state.lost.udid || !state.devices.some((d) => d.udid === state.udid)) state.udid = state.lost.udid;
      state.lost = null;
    }
    let expired = false;
    if (state.lost && Date.now() - state.lost.at > 60000) { state.lost = null; expired = true; }  // stop "Reconnecting…"
    if (!state.devices.some((d) => d.udid === state.udid)) {
      state.udid = (state.devices.find((d) => d.state === "ready") || state.devices[0] || {}).udid || null;
    }
    const pageChanged = beforePage !== pageSig(state.devices);
    if (pageChanged || expired) {
      state.info = null;
      if (state.udid !== prevUdid && !cameBack && !(state.lost && state.lost.udid === prevUdid)) { state.photos = null; state.apps = null; }
      renderSide(); render();
    } else if (beforeSide !== sideSig(state.devices)) renderSide();  // cable ↔ Wi-Fi or a new name: the sidebar only
  } catch (e) {
    state.deviceError = e.message; state.devices = [];
    renderSide(); if (state.page !== "backups" && state.page !== "messages") render();
  }
}

function renderSide() {
  const d = device();
  const card = $("#device-card");
  if (!d) {
    const hint = state.needsApple ? "Install Apple Devices first." : state.deviceError || "Connect it with a cable.";
    card.innerHTML = `<div class="dc">${deviceArt("", true, 30)}<div><div class="dname">No iPhone connected</div><div class="dmeta">${esc(hint)}</div></div></div>` + devicesButton();
  } else {
    const dot = d.state === "ready" ? "good" : d.state === "needs_trust" ? "watch" : "bad";
    const status = (d.state === "ready" ? `${esc(d.model || "")} · iOS ${esc(d.ios || "?")}` : d.state === "needs_trust" ? "Waiting for Trust" : esc(d.message || "Problem connecting"))
      + (onWifi(d) ? ' <span class="wifi-tag" title="Connected over Wi-Fi: slower, and the connection can drop. Plug in the cable for backups and copying.">Wi-Fi</span>' : "");
    card.innerHTML = `<div class="dc">${deviceArt("", d.state !== "ready", 30, wallFor(d))}<div><div class="dname"><span class="dot ${dot}"></span>${esc(d.name || "iPhone")}</div><div class="dmeta">${status}</div></div></div>` +
      (state.devices.length > 1  // the picker and "All devices" side by side: the sidebar fits 800 px
        ? `<div class="pick-row"><select id="pick" class="search" aria-label="Device">${state.devices.map((x) => `<option value="${esc(x.udid)}"${x.udid === state.udid ? " selected" : ""}>${esc(x.name || x.udid)}</option>`).join("")}</select><button class="btn small" data-action="devices" title="All devices, and how to add one">All ${state.devices.length}</button></div>`
        : devicesButton());
    const pick = $("#pick");
    if (pick) pick.onchange = () => switchDevice(pick.value);
  }
  $("#demo-badge").hidden = !DEMO;
}

/* ---------------- all devices: switch between them, and how to add another iPhone or iPad ---------------- */
function devicesButton() {
  const n = (state.devices || []).length;
  return `<button class="btn link small devices-btn" data-action="devices">${icon("transfer", 16)} ${n > 1 ? `All devices (${n})` : "Add an iPhone or iPad"}</button>`;
}
function switchDevice(udid) {
  if (!udid || udid === state.udid) return;
  state.lost = null;  // the user chose: don't jump back to a phone that drops in again later
  state.udid = udid; state.info = state.photos = state.apps = null; state.storage = null;
  renderSide(); render();
}
const connectionName = (x) => (onWifi(x) ? "Wi-Fi" : /usb/i.test(String(x.connection || "")) ? "Cable" : "");
function showDevices() {
  const list = state.devices || [];
  const rows = list.map((x) => {
    const st = x.state === "ready" ? `${esc(x.model || "")} · iOS ${esc(x.ios || "?")}` : x.state === "needs_trust" ? "Waiting for Trust on the device" : esc(x.message || "Problem connecting");
    const via = connectionName(x);
    return `<div class="dev-row${x.udid === state.udid ? " current" : ""}">${deviceArt("", x.state !== "ready", 26, wallFor(x))}
      <div><b>${esc(x.name || "iPhone")}</b>${via ? ` <span class="${via === "Wi-Fi" ? "wifi-tag" : "cable-tag"}">${via}</span>` : ""}<div class="muted small">${st}</div></div>
      <span class="spacer"></span>${x.udid === state.udid ? '<span class="badge">Showing</span>' : `<button class="btn small" data-action="devices-show" data-udid="${esc(x.udid)}">Show</button>`}</div>`;
  }).join("");
  showModal(`<h2 style="margin-top:0">Devices</h2>
    <p class="muted small">${list.length ? `PhoneExport can reach ${list.length === 1 ? "this device" : `these ${list.length} devices`} right now.` : "PhoneExport can't reach any iPhone or iPad right now."}</p>
    <div class="dev-list">${rows}</div>
    <h3 style="margin:18px 0 6px">Add another iPhone or iPad</h3>
    <div class="steps small">1. Plug it into this ${PC} with a cable and unlock it.<br>2. Tap <b>Trust</b> on it and enter its passcode. It appears in the list above.<br>3. Click <b>Show</b>, then turn on <b>Connect over Wi-Fi</b> on its Overview.<br>4. Unplug it: from now on it shows up here whenever it's on the same Wi-Fi as this ${PC} and awake.</div>
    <p class="muted small">iPhones and iPads only talk to computers they trust, and only by cable or Wi-Fi (not Bluetooth). Android phones aren't supported.</p>
    <div class="row" style="margin-top:12px"><button class="btn" data-action="devices-refresh">Look again</button><span class="spacer"></span><button class="btn primary" data-close>Done</button></div>`);
}

/* backup sizes in the unit people expect: 1.2 GB, 850 MB, 12 KB (never "0 GB") */
function fmtSize(n) {
  if (n == null) return "–";
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e11 ? 0 : n >= 1e10 ? 1 : 2)} GB`;
  if (n >= 1e6) return `${Math.round(n / 1e6)} MB`;
  return `${Math.max(1, Math.round(n / 1e3))} KB`;
}

/* over Wi-Fi only (no cable): pymobiledevice3 reports the connection as "Network" */
const onWifi = (d) => !!d && /network|wifi/i.test(String(d.connection || ""));

async function setWifi(d, enabled) {
  const btn = $("#wificard .switch"); if (btn) btn.disabled = true;
  try {
    const r = await post(`/api/devices/${encodeURIComponent(d.udid)}/wifi`, { enabled });
    state.wifi[d.udid] = r.enabled;
    toast(r.enabled ? `Wi-Fi connection is on for ${d.name}.` : `Wi-Fi connection is off for ${d.name}.`);
  } finally { renderWifiCard(); }
}

/* the connected iPhone's real wallpaper for the phone pictures */
const wallFor = (d) => (d && d.state === "ready" && !DEMO ? authUrl(`/api/devices/${encodeURIComponent(d.udid)}/wallpaper`) : null);

/* ---------------- shared states ---------------- */
function needDevice(pageName) {
  const d = device();
  if (!d && state.needsApple) {
    return `<div class="empty">${deviceArt("", true, 112)}<h1>One free app first</h1>
      <p class="sub">Windows needs Apple's own <b>Apple Devices</b> app to talk to an iPhone. PhoneExport uses its connection; you don't need to open it.</p>
      <div class="steps">1. Click the button below and install Apple Devices from the Microsoft Store.<br>2. Plug in the iPhone and unlock it.<br>3. Come back here. PhoneExport finds the iPhone by itself.</div><br>
      <button class="btn primary" data-action="get-apple-devices">Get Apple Devices</button>
      <p class="muted small">Already have iTunes from apple.com? That works too: just plug the iPhone in. ${pageName === "overview" ? 'Backups and Messages on this ' + PC + ' work without a phone. <button class="btn link" data-go="backups">Open Backups</button>' : ""}</p></div>`;
  }
  if (!d && state.lost && Date.now() - state.lost.at < 60000) {
    return `<div class="empty">${deviceArt("", true, 112)}<h1>Reconnecting to ${esc(state.lost.name || "the iPhone")}…</h1>
      <p class="sub"><span class="spin"></span> The connection dropped. Keep it unlocked and nearby: PhoneExport picks up where you left off when it's back.</p>
      <p class="muted small">If it was on Wi-Fi, check that it and this ${PC} are on the same Wi-Fi, or plug in the cable.</p></div>`;
  }
  if (!d) {
    return `<div class="empty">${deviceArt("", true, 112)}<h1>Connect your iPhone</h1>
      <p class="sub">Use a USB cable, then unlock the iPhone.</p>
      <div class="steps">1. Plug the iPhone into this ${PC}.<br>2. Unlock it with your passcode.<br>3. If asked, tap <b>Trust</b>.</div>
      <p class="muted small">${icon("wifi", 18)} Turned on <b>Connect over Wi-Fi</b> for it before? Then no cable is needed: keep it on the same Wi-Fi as this ${PC} and unlock it once.</p>
      <p class="muted small">${pageName === "overview" ? 'Backups and Messages on this ' + PC + ' work without a phone. <button class="btn link" data-go="backups">Open Backups</button>' : ""}</p></div>`;
  }
  if (d.state === "needs_trust") {
    const running = [...state.jobs.values()].some((j) => j.kind === "pair" && j.status === "running");
    return `<div class="empty">${deviceArt("", true, 112)}<h1>Trust this ${PC}</h1>
      <p class="sub">Your iPhone needs to allow this ${PC} before PhoneExport can read it.</p>
      <div class="steps">1. Keep the iPhone unlocked.<br>2. Click the button below.<br>3. On the iPhone, tap <b>Trust</b> and enter your passcode.</div><br>
      <button class="btn primary" data-action="pair" ${running ? "disabled" : ""}>${running ? '<span class="spin"></span> Waiting for your iPhone…' : "Trust this " + PC}</button></div>`;
  }
  if (d.state === "error") {
    return `<div class="empty">${deviceArt("", true, 112)}<h1>Can't reach the iPhone</h1><p class="sub">${esc(d.message)}</p>
      <button class="btn" data-action="retry">Try again</button></div>`;
  }
  return null;
}
const loading = (text) => `<p class="muted"><span class="spin"></span> ${esc(text)}</p>`;
const pageHead = (ic, title, sub = "", right = "") => `<div class="page-head">${icon(ic, 46)}<div><h1>${esc(title)}</h1>${sub ? `<p class="sub">${sub}</p>` : ""}</div><span class="spacer"></span>${right}</div>`;
const errorBox = (text, action = "retry") => `<div class="note">${esc(text)} <button class="btn small" data-action="${action}">Try again</button></div>`;

/* ---------------- pages ---------------- */
function render() {
  $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === state.page));
  ({ overview: renderOverview, backups: renderBackups, photos: renderPhotos, apps: renderApps, messages: () => renderChats("messages"), whatsapp: () => renderChats("whatsapp"), data: renderData, contacts: renderData, transfer: renderTransfer, convert: renderConvert, media: renderMedia }[state.page])();
}

/* one click from the Overview to every kind of data */
const SHORTCUTS = [["photos", "Photos", "photos"], ["media", "Music", "media"], ["messages", "Messages", "messages"], ["whatsapp", "WhatsApp", "whatsapp"],
  ["contacts", "Contacts", "contacts"], ["calls", "Calls", "data", "calls"], ["voicemail", "Voicemail", "data", "voicemail"], ["notes", "Notes", "data", "notes"],
  ["voicememos", "Voice Memos", "data", "voicememos"], ["calendar", "Calendar", "data", "calendar"], ["safari_history", "Safari", "data", "safari_history"]];
const VERDICTS = {
  battery: { good: "Healthy", watch: "Ageing", bad: "Service recommended", unknown: "Unknown" },
  storage: { good: "Plenty of room", watch: "Getting full", bad: "Almost full", unknown: "Unknown" },
  backup: { good: "Up to date", watch: "Due soon", bad: "Back up now", unknown: "Unknown" },
};

async function renderOverview() {
  const blocked = needDevice("overview");
  if (blocked) { main.innerHTML = blocked; return; }
  const d = device();
  if (!state.info || state.infoFor !== d.udid) {
    main.innerHTML = `<h1>${esc(d.name)}</h1><p class="sub">${esc(d.model)} · iOS ${esc(d.ios)}</p>` + (state.infoError ? errorBox(state.infoError) : loading("Reading your iPhone…"));
    if (state.infoError || state.infoLoading === d.udid) return;  // one request at a time, however often we render
    state.infoLoading = d.udid;
    try {
      state.info = await api(`/api/devices/${encodeURIComponent(d.udid)}/info`);
      state.infoFor = d.udid; state.infoAt = Date.now(); state.infoError = null;
    } catch (e) { state.infoError = e.message; }
    finally { state.infoLoading = null; }
    if (state.page === "overview") renderOverview();
    return;
  }
  const i = state.info;
  const backingUp = [...state.jobs.values()].find((j) => j.kind === "backup" && j.status === "running" && j.target === d.udid);
  const s = i.storage || {}; const b = i.battery || {};
  const usedPct = s.total_gb && s.used_gb != null ? Math.min(100, Math.round((100 * s.used_gb) / (s.total_gb || 1))) : 0;
  const hp = b.health_pct, lv = b.level;
  const lvlColor = (l) => ({ good: "var(--good)", watch: "var(--watch)", bad: "var(--bad)" }[l] || "var(--unknown)");
  const days = i.last_backup ? Math.max(0, Math.floor((Date.now() - new Date(i.last_backup)) / 86400000)) : null;
  // one card per subject, each with its gauge, verdict and (when useful) one action: no number shown twice
  const status = i.checkup.map((c) => {
    const verdict = (VERDICTS[c.key] || {})[c.level] || c.title;
    let gauge = "", extra = "", act = "";
    if (c.key === "battery") {
      gauge = ring(hp, lvlColor(c.level), hp != null ? hp + "%" : "–", "", 66);
      extra = lv != null ? `Charge now: ${lv}%${b.charging ? " · charging" : ""}` : "";
    } else if (c.key === "storage") {
      gauge = ring(usedPct, lvlColor(c.level), usedPct + "%", "", 66);
      extra = "used";
      if (c.action === "photos") act = `<button class="btn small" data-go="photos">Free up space</button>`;
    } else if (c.key === "backup") {
      gauge = ring(days == null ? 0 : c.level === "good" ? 100 : c.level === "watch" ? 55 : 20, lvlColor(c.level),
        days == null ? "–" : days === 0 ? "Today" : days + " d", "", 66);
      extra = i.last_backup ? esc(fmtDate(i.last_backup)) : "";
    }
    return `<div class="check ${esc(c.level)}"><div class="check-top">${gauge}<div><div class="label">${esc(c.title)}</div><div class="verdict">${esc(verdict)}</div>${extra ? `<div class="muted small">${extra}</div>` : ""}</div></div><p>${esc(c.text)}</p>${act}</div>`;
  }).join("");
  const fact = (k, v) => `<div class="fact"><div class="k">${esc(k)}</div><div class="v">${v}</div></div>`;
  const enc = i.backup_encryption === true ? "On – backups also keep saved passwords, Health and Wi-Fi data"
    : i.backup_encryption === false ? "Off – passwords and Health data are left out of backups" : "Unknown";
  main.innerHTML = `
    <div class="hero">
      <div class="hero-art">${deviceArt(i.name || d.name, false, 104, wallFor(d))}</div>
      <div class="hero-main">
        <h1>${esc(i.name || d.name)}</h1><p class="sub">${esc(i.model)} · iOS ${esc(i.ios)}${s.total_gb ? ` · ${esc(String(s.total_gb))} GB` : ""}</p>
        ${onWifi(d) ? '<div class="wifi-note">Connected over <b>Wi-Fi</b>: slower, and the connection can drop. Plug in the cable for backups and copying photos.</div>' : ""}
        <div class="hero-buttons">
          <button class="btn primary" data-action="backup" ${backingUp ? "disabled" : ""}>${backingUp ? '<span class="spin"></span> Backing up…' : "Back up now"}</button>
          <button class="btn" data-go="transfer">${icon("transfer", 18)} Move to another iPhone</button>
          <button class="btn" data-go="data">${icon("export", 18)} Export everything</button>
        </div>
        <div class="muted small">Last backup: ${i.last_backup ? esc(ago(i.last_backup)) : "never"} · <button class="btn link small" data-action="refresh-info">Refresh</button></div>
      </div>
    </div>
    <div class="shortcuts">${SHORTCUTS.map(([ic, label, page, tab]) => `<button class="shortcut" data-short="${page}" data-tab="${tab || ""}">${icon(ic, 44)}<span>${esc(label)}</span></button>`).join("")}</div>
    <h2>Check-up</h2>
    <div class="checkup">${status}</div>
    <div class="card wifi-card" id="wificard">${icon("wifi", 32)}<div><b>Connect over Wi-Fi</b><div class="muted small">Checking…</div></div></div>
    <h2>Storage by category</h2><div class="card" id="storagebar">${loading("Adding up… The iPhone measures every app, which can take a minute.")}</div>
    <h2>Details</h2>
    <div class="facts">
      ${fact("Battery cycles", b.cycles ? `${b.cycles} charges${b.health_pct ? ` · holds ≈${b.health_pct}% of its first charge` : ""}` : "–")}
      ${fact("iOS", `${esc(i.ios || "–")} <span class="muted small">(build ${esc(i.build || "–")})</span>`)}
      ${fact("Encrypted backups", esc(enc))}
      ${fact("Serial number", esc(i.serial || "–"))}
      ${fact("Phone number", esc(i.phone_number || "–"))}
      ${fact("IMEI", esc(i.imei || "–"))}
      ${fact("Wi-Fi address", esc(i.wifi_mac || "–"))}
    </div>
    <p class="muted small" style="margin-top:14px">Battery health is estimated from the battery's own charge data and can differ slightly from Settings › Battery.</p>`;
}

const _renderOverview = renderOverview;
renderOverview = async function () { await _renderOverview(); if (state.page === "overview" && state.info && $("#storagebar")) { renderStorageBar(); renderWifiCard(); } };

/* "Connect over Wi-Fi": the phone's own setting (Finder's "Show this iPhone when on Wi-Fi"). With it on, the
   phone shows up here on the same Wi-Fi without a cable, once it has trusted this computer. */
async function renderWifiCard(fresh) {
  const d = device(); const box = $("#wificard"); if (!d || !box) return;
  state.wifi = state.wifi || {};
  if (fresh || state.wifi[d.udid] == null) {
    try { state.wifi[d.udid] = (await api(`/api/devices/${encodeURIComponent(d.udid)}/wifi`)).enabled; }
    catch (_) { box.remove(); return; }
  }
  if (box !== $("#wificard")) return;
  const on = !!state.wifi[d.udid], viaWifi = onWifi(d);
  const kind = /ipad/i.test(d.model || "") ? "iPad" : "iPhone";
  const text = on
    ? (viaWifi ? `On: connected over Wi-Fi right now. Turning it off ends this connection until the cable is plugged in.`
               : `On: unplug the cable and this ${kind} still shows up here whenever it's on the same Wi-Fi as this ${PC}.`)
    : `Off: turn it on and this ${kind} shows up here on the same Wi-Fi, no cable needed. Backups and big copies are faster by cable.`;
  box.innerHTML = `${icon("wifi", 32)}<div><b>Connect over Wi-Fi</b><div class="muted small">${esc(text)}</div></div><span class="spacer"></span>
    <button class="switch${on ? " on" : ""}" role="switch" aria-checked="${on}" aria-label="Connect over Wi-Fi" data-action="wifi-toggle"><i></i></button>`;
}
async function renderBackups() {
  const d = device();
  const running = d && [...state.jobs.values()].find((j) => j.kind === "backup" && j.status === "running" && j.target === d.udid);
  let top = "";
  if (d && d.state === "ready") {
    top = `<div class="card loc">${deviceArt("", false, 34, wallFor(d))}<div><b>Back up ${esc(d.name)}</b><div class="muted small">A full backup in Apple's standard format. The next one only copies what changed.</div></div>
      <span class="spacer"></span><div class="stack-btns"><button class="btn primary" data-action="backup" ${running ? "disabled" : ""}>${running ? '<span class="spin"></span> Backing up…' : "Back up now"}</button>
      <button class="btn link small" data-action="sample-ask" title="Keeps messages, chats and other data plus a few photos: about 1–3 GB" ${running ? "disabled" : ""}>or a data-only backup…</button></div></div>`;
  } else {
    top = `<div class="card loc">${deviceArt("", true, 34)}<div><b>No iPhone connected</b><div class="muted small">Connect and unlock it to make a new backup. Backups already made are listed below.</div></div></div>`;
  }
  main.innerHTML = pageHead("backups", "Backups", `Full backups in Apple's standard format. ${APPLE_APP} can restore them too.`) +
    `<div class="grid2">${top}<div id="bloc" class="card loc">${loading("Checking…")}</div></div><div id="blist">${loading("Looking for backups…")}</div>`;
  try {
    state.backups = await api("/api/backups");
  } catch (e) { $("#blist").innerHTML = errorBox(e.message, "go-backups"); return; }
  if (state.page !== "backups") return;
  const B = state.backups;
  $("#bloc").outerHTML = locationCard(B.location);
  const rows = B.backups.map((b) => `<tr>
      <td><div class="row" style="flex-wrap:nowrap">${icon(b.source === "finder" ? "mac" : b.place && b.place !== "This " + PC ? "drive" : "backups", 34)}<div><b>${esc(b.name)}</b><div class="muted small">${esc(b.model)} · iOS ${esc(b.ios || "?")}${b.place ? " · " + esc(b.place) : ""}</div></div></div></td>
      <td>${esc(fmtDate(b.date))}<div class="muted small">${esc(ago(b.date))}</div></td>
      <td class="num">${b.size_bytes != null ? esc(fmtSize(b.size_bytes)) : "–"}</td>
      <td>${b.encrypted == null ? "" : b.encrypted ? `<span class="badge">${icon("lock", 12)} Encrypted</span>` : '<span class="badge">Not encrypted</span>'} <span class="badge ${b.source === "phoneharbor" ? "brand" : ""}">${b.sample ? "Data only · can't restore" : b.source === "phoneharbor" ? "PhoneExport" : `Made by ${APPLE_APP}`}</span>${b.complete ? "" : ' <span class="badge" title="This backup was interrupted. Back up again to finish it.">Incomplete</span>'}</td>
      <td class="num nowrap"><button class="btn small primary" data-action="source-use" data-path="${esc(b.path)}" ${b.complete ? "" : 'disabled title="This backup was interrupted. Back up again to finish it."'}>Look inside</button>
        <button class="btn small" data-action="reveal" data-path="${esc(b.path)}">Show in ${FILES}</button>
        <button class="btn small danger" data-action="delete-backup-ask" data-path="${esc(b.path)}" title="Move this backup to the ${BIN}">Delete…</button></td></tr>`).join("");
  const finderNote = B.finder_access === "denied"
    ? `<div class="note">Finder's backups are hidden from PhoneExport by macOS. To include them, open System Settings › Privacy &amp; Security › Full Disk Access and turn on PhoneExport, then reopen the app.</div>` : "";
  const unplugged = (B.unplugged || []).map((u) => `<div class="note">${icon("drive", 22)} Backups on <b>${esc(u.name)}</b> are not shown because the drive is not connected.</div>`).join("");
  $("#blist").innerHTML = unplugged + finderNote + (rows
    ? `<table class="list"><tr><th>Device</th><th>Date</th><th class="num">Size</th><th>Type</th><th></th></tr>${rows}</table>`
    : `<div class="card muted">No backups on this ${PC} yet.</div>`) +
    `<p class="muted small" style="margin-top:12px">New backups go to <button class="btn link small" data-action="reveal" data-path="${esc(B.phoneharbor_folder)}" title="${esc(B.phoneharbor_folder)}">${esc(friendlyPath(B.phoneharbor_folder))}</button></p>
    <p class="muted small">To put a backup back on an iPhone, open ${APPLE_APP}, choose the iPhone, then <b>Restore Backup</b>. To copy one phone onto another, use <button class="btn link small" data-go="transfer">Transfer</button>.</p>`;
}

/* ---- photos ---- */
let observer = null;
function visiblePhotos() {
  const all = state.photos || [];
  const list = state.photoFilter === "deleted" ? all.filter((p) => !p.live_motion && p.deleted)
    : all.filter((p) => !p.live_motion && !p.deleted && (state.photoFilter === "all" || p.kind === state.photoFilter));
  if (!list.some((p) => p.date)) return list;  // no dates (yet): the camera roll's own order
  const t = (p) => (p.t !== undefined ? p.t : (p.t = p.date ? Date.parse(p.date) || 0 : -1));  // parsed once per photo
  return [...list].sort((a, b) => t(b) - t(a));  // newest first; undated ones at the end
}
/* the grid with a heading per month (once dates are known) */
function gridHtml(list) {
  const dated = list.some((p) => p.date);
  let out = "", month = null;
  for (const p of list) {
    if (dated) {
      const m = p.date ? new Date(p.date).toLocaleDateString(undefined, { month: "long", year: "numeric" }) : "Date unknown";
      if (m !== month) { out += `<div class="grid-h">${esc(m)}</div>`; month = m; }
    }
    out += tile(p);
  }
  return out;
}
async function renderPhotos() {
  const blocked = needDevice("photos");
  if (blocked) { main.innerHTML = blocked; return; }
  const d = device();
  if (!state.photos || state.photosFor !== d.udid) {
    main.innerHTML = pageHead("photos", "Photos", `Copy photos and videos from the iPhone to this ${PC}.`) + (state.photosError ? errorBox(state.photosError, "reload-photos") : loading("Reading the camera roll…"));
    if (state.photosError) return;
    try {
      const r = await api(`/api/devices/${encodeURIComponent(d.udid)}/photos`);
      state.photos = r.photos; state.photosFor = d.udid; state.photoDest = state.photoDest || r.default_dest; state.photosError = null;
      state.selected.clear(); state.shown = 600; state.deletedCheck = "checking";
      watchDeleted(d.udid);
    } catch (e) { state.photosError = e.message; }
    if (state.page === "photos") renderPhotos();
    return;
  }
  const vis = visiblePhotos();
  const live = (state.photos || []).filter((p) => !p.live_motion && !p.deleted);
  const counts = { all: live.length, photo: live.filter((p) => p.kind === "photo").length, video: live.filter((p) => p.kind === "video").length,
                   deleted: state.photos.filter((p) => !p.live_motion && p.deleted).length };
  if (state.photoFilter === "deleted" && !counts.deleted) state.photoFilter = "all";
  const n = state.selected.size;
  const exporting = [...state.jobs.values()].some((j) => j.kind === "photos" && j.status === "running");
  main.innerHTML = `
    ${pageHead("photos", "Photos", `${counts.all} items in the iPhone's camera roll. Copies keep their original dates; nothing is removed from the iPhone.`,
      `<button class="btn primary" data-action="export-photos" ${!n || exporting ? "disabled" : ""}>${exporting ? '<span class="spin"></span> Copying…' : n ? `Copy ${n} to ${PC}` : "Select items to copy"}</button>`)}
    <div class="toolbar">
      <div class="seg">${["all", "photo", "video", ...(counts.deleted ? ["deleted"] : [])].map((f) => `<button data-filter="${f}" class="${state.photoFilter === f ? "on" : ""}">${{ all: "All", photo: "Photos", video: "Videos", deleted: "Recently Deleted" }[f]} ${counts[f]}</button>`).join("")}</div>
      ${state.deletedCheck === "checking" ? '<span class="muted small"><span class="spin"></span> Checking Recently Deleted…</span>' : ""}
      <button class="btn small" data-action="select-all">Select all</button>
      ${n ? `<button class="btn small" data-action="select-none">Clear</button>` : ""}
      <span class="spacer"></span>
      <label class="toggle"><input type="checkbox" data-opt="convertHeic" ${state.opts.convertHeic ? "checked" : ""}> Save HEIC as JPEG</label>
      <label class="toggle"><input type="checkbox" data-opt="includeLive" ${state.opts.includeLive ? "checked" : ""}> Include Live Photo motion</label>
    </div>
    <div class="dest-under">${destLine(state.photoDest || "", "choose-photo-dest")}</div>
    ${state.photoFilter === "deleted" ? `<div class="note info">You deleted these on the iPhone. They wait in its <b>Recently Deleted</b> album until iOS removes them for good, 30 days after deletion. Until then you can still copy them to this ${PC}.</div>` : ""}
    <div class="grid" id="grid">${gridHtml(vis.slice(0, state.shown))}</div>
    ${vis.length > state.shown ? `<p style="text-align:center"><button class="btn" data-action="more">Show more (${vis.length - state.shown} left)</button></p>` : ""}
    ${vis.length ? "" : `<div class="card muted">${state.photoFilter === "deleted" ? "Nothing in Recently Deleted." : "No photos or videos in this iPhone's camera roll. Photos kept only in iCloud aren't stored on the phone."}</div>`}`;
  lazyThumbs();
}
/* Recently Deleted is worked out in the background (the iPhone's Photos library is large); apply it when it arrives */
async function watchDeleted(udid) {
  let last = "";
  for (let i = 0; i < 120 && state.photosFor === udid; i++) {
    let r; try { r = await api(`/api/devices/${encodeURIComponent(udid)}/photos/deleted`); } catch (_) { break; }
    const sig = `${r.ready}|${r.checking}|${r.ids.length}|${r.ids[0] || ""}|${r.ids[r.ids.length - 1] || ""}`;
    if (sig === last) { await new Promise((res) => setTimeout(res, 5000)); continue; }  // nothing new: don't redraw the grid
    last = sig;
    if (r.ready) {
      const ids = new Set(r.ids);
      const byId = new Map(state.photos.map((p) => [p.id, p]));
      for (const p of state.photos) p.deleted = ids.has(p.id);
      for (const p of state.photos) if (p.deleted && p.live_companion && byId.has(p.live_companion)) byId.get(p.live_companion).deleted = true;
      for (const id of [...state.selected]) if ((byId.get(id) || {}).deleted && state.photoFilter !== "deleted") state.selected.delete(id);
    }
    state.deletedCheck = r.checking ? "checking" : "done";
    if (r.ready && r.dated && state.photosDated !== `${udid}|${r.dated}`) {  // when each photo was taken: month headings
      try {
        const dd = (await api(`/api/devices/${encodeURIComponent(udid)}/photos/dates`)).dates || {};
        if (state.photosFor === udid) { for (const p of state.photos) if (dd[p.id]) { p.date = dd[p.id]; delete p.t; } state.photosDated = `${udid}|${r.dated}`; }
      } catch (_) {}
    }
    if (state.page === "photos") renderPhotos();
    if (!r.checking) break;
    await new Promise((res) => setTimeout(res, 5000));
  }
  if (state.deletedCheck === "checking") state.deletedCheck = "done";
  if (state.page === "photos") renderPhotos();
}
function tile(p) {
  const sel = state.selected.has(p.id) ? " sel" : "";
  const badge = p.kind === "video" ? '<span class="kind">▶ Video</span>' : p.live_companion ? '<span class="kind">Live</span>' : "";
  return `<div class="tile${sel}" data-id="${esc(p.id)}" title="${esc(p.name)}" tabindex="0" role="button" aria-pressed="${sel ? "true" : "false"}"><img alt="" data-src="${esc(authUrl(`/api/devices/${encodeURIComponent(state.udid)}/photos/thumb?id=${encodeURIComponent(p.id)}`))}"><span class="tick">✓</span>${badge}</div>`;
}
function lazyThumbs() {
  if (observer) observer.disconnect();
  observer = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      const img = e.target.querySelector("img[data-src]");
      if (img) {
        img.onerror = () => { const t = img.closest(".tile"); img.remove(); if (t && !t.querySelector(".ph")) t.insertAdjacentHTML("afterbegin", `<div class="ph">${t.querySelector(".kind") && t.querySelector(".kind").textContent.includes("Video") ? "▶" : "🖼"}</div>`); };
        img.src = img.dataset.src; img.removeAttribute("data-src");
      }
      observer.unobserve(e.target);
    }
  }, { root: main, rootMargin: "300px" });
  $$(".tile", main).forEach((t) => observer.observe(t));
}

/* ---- apps ---- */
async function renderApps() {
  const blocked = needDevice("apps");
  if (blocked) { main.innerHTML = blocked; return; }
  const d = device();
  if (!state.apps || state.appsFor !== d.udid) {
    main.innerHTML = pageHead("apps", "Apps", "Every app you installed, biggest first.") + (state.appsError ? errorBox(state.appsError, "reload-apps") : loading("Measuring apps… this can take a few seconds."));
    if (state.appsError) return;
    try {
      state.apps = (await api(`/api/devices/${encodeURIComponent(d.udid)}/apps`)).apps; state.appsFor = d.udid; state.appsError = null;
    } catch (e) { state.appsError = e.message; }
    if (state.page === "apps") renderApps();
    return;
  }
  const q = state.appsQuery.toLowerCase();
  const list = state.apps.filter((a) => !q || a.name.toLowerCase().includes(q) || a.bundle_id.toLowerCase().includes(q));
  const total = state.apps.reduce((s, a) => s + (a.total_bytes || 0), 0);
  main.innerHTML = `${pageHead("apps", "Apps", `${state.apps.length} apps use ${fmtBytes(total)} including their data, biggest first.`)}
    <div class="toolbar"><input class="search" id="appq" placeholder="Search apps" value="${esc(state.appsQuery)}"><span class="spacer"></span><button class="btn small" data-action="reload-apps">Refresh</button></div>
    <table class="list"><tr><th></th><th>App</th><th>Version</th><th class="num">App size</th><th class="num">Documents &amp; data</th><th class="num">Total</th><th></th></tr>
    ${list.map((a) => `<tr><td style="width:46px"><img class="appicon" loading="lazy" alt="" src="${esc(authUrl(`/api/devices/${encodeURIComponent(d.udid)}/apps/${encodeURIComponent(a.bundle_id)}/icon`))}"></td>
      <td title="${esc(a.bundle_id)}"><b>${esc(a.name)}</b></td><td>${esc(a.version || "")}</td>
      <td class="num">${fmtBytes(a.app_bytes)}</td><td class="num">${fmtBytes(a.data_bytes)}</td><td class="num"><b>${fmtBytes(a.total_bytes)}</b></td><td class="num row-acts">${a.file_sharing ? `<button class="btn small" data-action="app-files" data-bid="${esc(a.bundle_id)}" data-name="${esc(a.name)}">${icon("files", 16)} Copy files…</button>` : ""}<button class="btn small" data-action="app-move" data-bid="${esc(a.bundle_id)}" title="Move ${esc(a.name)}'s data to another iPhone">Move…</button></td></tr>`).join("")}
    </table>
    <p class="muted small" style="margin-top:12px">PhoneExport can't remove apps. To free space, touch and hold an app on the iPhone, then choose Remove App.</p>`;
  const box = $("#appq");
  box.oninput = () => { state.appsQuery = box.value; const pos = box.selectionStart; renderApps(); const nb = $("#appq"); nb.focus(); nb.setSelectionRange(pos, pos); };
}

/* ---- reading data straight from the connected iPhone (via a backup PhoneExport makes for you) ---- */
function readFromPhoneCard(page, list) {
  const d = device();
  if (!d || d.state !== "ready") return list.length ? "" : `<div class="card"><b>No backups on this ${PC} yet.</b>
      <div class="steps small" style="margin-top:8px">1. Connect the iPhone with a cable and unlock it.<br>2. Tap <b>Trust</b> if it asks.<br>3. Come back here and click <b>Read from iPhone</b>.</div>
      <div class="row" style="margin-top:10px"><button class="btn small" data-go="backups">Open Backups</button></div></div>`;
  if (list.some((b) => b.udid === d.udid)) return "";  // this iPhone already has a backup to open below
  const what = { messages: "your messages", whatsapp: "your WhatsApp chats", data: "contacts, calls, notes, calendar and more", contacts: "your contacts" }[page];
  const running = [...state.jobs.values()].find((j) => j.kind === "backup" && j.status === "running" && j.target === d.udid);
  return `<div class="card readphone"><div class="row" style="gap:14px;flex-wrap:nowrap">${icon(page, 44)}
      <div><b>Read ${what} from ${esc(d.name)}</b>
      <div class="muted small">iOS only hands these out inside a backup, so PhoneExport makes one for you: one click, and this page opens the data by itself when it's ready.</div></div></div>
    <div class="row" style="margin-top:12px"><span class="muted small">The iPhone asks for its passcode at the start: enter it within 30 seconds. A full iPhone can take hours, so keep it connected.</span><span class="spacer"></span>
      <button class="btn primary" data-action="read-from-phone" data-page="${page}" ${running ? "disabled" : ""}>${running ? '<span class="spin"></span> Reading the iPhone…' : "Read from iPhone"}</button></div></div>`;
}
function autoOpenAfterBackup(j) {
  const want = state.autoOpen;
  if (!want || j.target !== want.udid || j.status !== "done" || !j.result || !j.result.folder) return;
  state.autoOpen = null;
  const d = device();
  useSource({ path: j.result.folder, name: (d && d.name) || "iPhone", model: d && d.model, date: new Date().toISOString(), encrypted: !!j.result.encrypted, sample: !!j.result.sample }, want.page);
}

/* ---- one backup for all data pages (Messages, WhatsApp, Contacts, Your data) ----
   Picked once (the newest backup of the connected phone, else the newest one), opened by each page by itself,
   and its password asked once and kept in this window's memory until PhoneExport closes. */
const KIND_OF = { messages: "messages", whatsapp: "whatsapp", contacts: "data", data: "data" };
function srcFrom(b) { return { path: b.path, name: b.name, model: b.model, date: b.date, encrypted: b.encrypted, sample: b.sample }; }
const waWanted = () => { const W = chatSlot("whatsapp"); return W.wantSource || W.source || "whatsapp"; };
function pickSource(list) {
  if (state.source && list.some((b) => b.path === state.source.path)) return state.source;
  const d = device();
  const mine = d ? list.filter((b) => b.udid === d.udid) : [];
  const b = (mine.length ? mine : list)[0];  // the server lists the newest first
  state.source = b ? srcFrom(b) : null;
  state.sourceError = {}; state.opening = {};  // a different backup: earlier errors don't apply to it
  return state.source;
}
function sourceBar(page) {
  const S = state.source; if (!S) return "";
  const d = device();
  return `<div class="card source-bar">${icon("backups", 30)}<div><b>${esc(S.name || "iPhone")}</b>${S.encrypted ? ` ${icon("lock", 14)}` : ""}
      <div class="muted small">Backup from ${esc(fmtDate(S.date))} · ${esc(ago(S.date))}${S.sample ? " · data only" : ""}</div></div>
    <span class="spacer"></span>
    ${page === "whatsapp" ? `<button class="btn link small" data-action="wa-switch">${waWanted() === "whatsapp_business" ? "Show WhatsApp" : "Show WhatsApp Business"}</button>` : ""}
    <button class="btn small" data-action="source-change">Change backup</button>
    ${d && d.state === "ready" ? `<button class="btn small" data-action="read-from-phone" data-page="${page}">Make a newer backup</button>` : ""}</div>`;
}
function openingBox(kind) {
  const err = (state.sourceError || {})[kind];
  if (err) {
    return `<div class="card">${err.needsPassword ? `${icon("lock", 28)} <b>This backup is encrypted.</b> <span class="muted">Type its backup password to look inside.</span>`
      : `<b>Couldn't open this backup.</b> <span class="muted">${esc(err.message)}</span>`}
      <div class="row" style="margin-top:10px">${err.needsPassword || /password/i.test(err.message || "") ? '<button class="btn primary small" data-action="source-unlock">Enter password</button>' : '<button class="btn primary small" data-action="source-retry">Try again</button>'}
      <button class="btn small" data-action="source-change">Change backup</button></div></div>`;
  }
  return `<div class="card">${loading(state.source && state.source.encrypted ? "Opening the backup… Unlocking an encrypted backup can take up to a minute." : "Opening the backup…")}</div>`;
}
/* start opening the chosen backup for this page (once; the job's end redraws the page) */
function openSourceFor(page) {
  const kind = KIND_OF[page], S = state.source;
  state.opening = state.opening || {}; state.sourceError = state.sourceError || {};
  if (!S || state.opening[kind] || state.sourceError[kind]) return;
  state.opening[kind] = true;
  if (kind === "data") openData(S.path, S.password);
  else openBackup(S.path, kind === "whatsapp" ? waWanted() : "messages", S.password);
}
function askSourcePassword(kind, message) {
  showModal(`<h2 style="margin-top:0">${icon("lock", 26)} Encrypted backup</h2><p class="muted">${esc(message || "Type the password set for encrypted backups of this iPhone (not its passcode).")}</p>
    <form id="pwform"><input type="password" id="pw" placeholder="Backup password" autocomplete="off">
    <div class="row"><span class="spacer"></span><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Unlock</button></div></form>
    <p class="muted small">PhoneExport keeps it only until you close the app, so Messages, WhatsApp, Contacts and Your data don't ask again. It is never written to disk.</p>`);
  $("#pwform").onsubmit = (ev) => {
    ev.preventDefault(); const pw = $("#pw").value; hideModal();
    if (!pw || !state.source) return;
    state.source.password = pw;
    state.sourceError = {};  // try every page again with the password
    render();
  };
}
/* switch every data page to another backup */
function useSource(src, page) {
  closeQuietly("messages", chatSlot("messages").session, null);
  closeQuietly("messages", chatSlot("whatsapp").session, null);
  closeQuietly("data", state.data.session, null);
  for (const k of ["messages", "whatsapp"]) Object.assign(chatSlot(k), { session: null, chats: [], chatId: null, preview: null, checked: new Set(), autoOpened: false, exportIds: null });
  const keep = { tab: state.data.tab, dest: state.data.dest };
  state.data = Object.assign(newDataSlot(), keep);
  if (state.source && src.path === state.source.path && state.source.password) src.password = state.source.password;  // same backup: keep its password
  chatSlot("whatsapp").wantSource = null;
  state.source = src; state.sourceError = {}; state.opening = {};
  if (page) go(page); else render();
}
function showSourcePicker() {
  const list = ((state.backups || {}).backups || []).filter((b) => b.complete);
  showModal(`<h2 style="margin-top:0">Choose a backup</h2><p class="muted small">Messages, WhatsApp, Contacts and Your data all show this backup.</p>
    <div class="dev-list">${list.map((b) => `<div class="dev-row${state.source && b.path === state.source.path ? " current" : ""}">${icon(b.source === "finder" ? "mac" : "backups", 28)}
      <div><b>${esc(b.name)}</b> ${b.encrypted ? icon("lock", 13) : ""}<div class="muted small">${esc(b.model)} · ${esc(fmtDate(b.date))} · ${esc(ago(b.date))}${b.sample ? " · data only" : ""}</div></div>
      <span class="spacer"></span>${state.source && b.path === state.source.path ? '<span class="badge">Showing</span>' : `<button class="btn small primary" data-action="source-use" data-path="${esc(b.path)}">Use this</button>`}</div>`).join("") || '<p class="muted">No finished backups yet.</p>'}</div>
    <div class="row" style="margin-top:12px"><span class="spacer"></span><button class="btn" data-close>Close</button></div>`);
}

/* ---- chats: Messages and WhatsApp share one screen ---- */
const CHAT_PAGES = {
  messages: { title: "Messages", sub: `Read and export your SMS and iMessage chats from a backup on this ${PC}.`, sources: [["messages", "Open"]] },
  whatsapp: { title: "WhatsApp", sub: `Read and export WhatsApp chats, photos and voice notes from a backup on this ${PC}.`, sources: [["whatsapp", "Open WhatsApp"], ["whatsapp_business", "Business"]] },
};
const isChatPage = (p = state.page) => p in CHAT_PAGES;
const chatSlot = (p = state.page) => state.chat[p];
const pageForSource = (src) => (src === "messages" ? "messages" : "whatsapp");

async function renderChats(page) {
  const M = chatSlot(page); const P = CHAT_PAGES[page];
  if (!M.session) {
    main.innerHTML = `${pageHead(page, P.title, esc(P.sub))}<div id="mlist">${loading("Looking for backups…")}</div>`;
    try { state.backups = await api("/api/backups"); } catch (e) { $("#mlist").innerHTML = errorBox(e.message, "go-" + page); return; }
    if (state.page !== page || M.session) return;
    const list = state.backups.backups.filter((b) => b.complete);
    if (!list.length) { $("#mlist").innerHTML = readFromPhoneCard(page, list); return; }
    pickSource(list);
    $("#mlist").innerHTML = sourceBar(page) + readFromPhoneCard(page, list) + openingBox(KIND_OF[page]);
    openSourceFor(page);
    return;
  }
  const q = M.query.toLowerCase();
  const chats = M.chats.filter((c) => !q || c.title.toLowerCase().includes(q) || c.people.join(" ").toLowerCase().includes(q));
  const exporting = [...state.jobs.values()].some((j) => j.kind === "messages" && j.status === "running");
  const n = M.checked.size;
  const exportBtn = `<button class="btn primary" data-action="chat-export" ${exporting || !M.chats.length ? "disabled" : ""}>${exporting ? '<span class="spin"></span> Exporting…' : n ? `Export ${n} selected…` : "Export all…"}</button>`;
  main.innerHTML = `
    ${pageHead(page, M.label || P.title, `${M.chats.length} conversation${M.chats.length === 1 ? "" : "s"}${n ? ` · ${n} selected` : ""}`, exportBtn)}
    ${sourceBar(page)}
    ${page === "whatsapp" && !M.chats.length ? `<div class="note info">No WhatsApp chats in this backup. If WhatsApp's own “End-to-end encrypted backup” is on (WhatsApp › Settings › Chats › Chat Backup), WhatsApp leaves its chats out of ${PC} backups: switch it off, wait a minute, then make a new backup.</div>` : ""}
    <div class="msgs">
      <div class="chatlist"><div style="padding:10px;border-bottom:1px solid var(--line)"><input class="search" id="chatq" placeholder="Search conversations" style="width:100%;min-width:0" value="${esc(M.query)}"></div>
        ${chats.map((c) => `<div class="chat${c.id === M.chatId ? " on" : ""}" data-chat="${c.id}"><input type="checkbox" data-check="${c.id}" ${M.checked.has(c.id) ? "checked" : ""}>
          <div><div class="t">${esc(c.title)}</div><div class="m">${c.count} message${c.count === 1 ? "" : "s"} · ${esc(fmtDate(c.last, false))}${c.group ? " · group" : c.service ? " · " + esc(c.service) : ""}</div></div></div>`).join("") || '<p class="muted" style="padding:12px">No conversations.</p>'}
      </div>
      <div class="convo" id="convo">${M.chatId ? (M.preview ? convoHtml(M.preview) : convoHead() + loading("Loading…")) : '<p class="muted">Choose a conversation to read it here.</p>'}</div>
    </div>`;
  const box = $("#chatq");
  box.oninput = () => { M.query = box.value; const pos = box.selectionStart; renderChats(page); const nb = $("#chatq"); nb.focus(); nb.setSelectionRange(pos, pos); };
  const convo = $("#convo"); stickToEnd(convo);
  // open the newest conversation by itself, once per opened backup (like the Messages app)
  if (!M.chatId && !M.autoOpened && !M.autoPending && chats.length && !q) {
    M.autoPending = true;
    const newest = chats.reduce((a, c) => ((c.last || "") > (a.last || "") ? c : a), chats[0]);
    setTimeout(() => {
      M.autoPending = false;
      if (state.page === page && chatSlot(page) === M && !M.chatId) { M.autoOpened = true; openChat(newest.id); }
    }, 0);
  }
}
/* keep a conversation scrolled to its newest message while its photos load, unless the reader scrolled up */
function stickToEnd(c) {
  if (!c) return;
  c.scrollTop = c.scrollHeight; c.dataset.stick = "1";
  c.onscroll = () => { c.dataset.stick = c.scrollHeight - c.scrollTop - c.clientHeight < 60 ? "1" : "0"; };
}
function convoHead() {
  const M = chatSlot(); const chat = M.chats.find((c) => c.id === M.chatId);
  if (!chat) return "";
  return `<div class="convo-head"><div><b>${esc(chat.title)}</b><div class="muted small">${chat.count} message${chat.count === 1 ? "" : "s"}${chat.group ? " · group" : chat.service ? " · " + esc(chat.service) : ""}</div></div>
    <span class="spacer"></span><button class="btn small" data-action="export-one">Export this chat…</button></div>`;
}
const isPhoto = (a) => /^image\//.test(a.mime || "") || a.mime === "Photo" || a.mime === "Sticker" || /\.(jpe?g|png|heic|heif|gif|webp|tiff?)$/i.test(a.name || "");
const attKind = (a) => (isPhoto(a) ? "Photo" : /^video\//.test(a.mime || "") || a.mime === "Video" ? "Video" : /^audio\//.test(a.mime || "") || a.mime === "Voice message" ? "Voice note" : "File");
function attHtml(a) {
  const M = chatSlot();
  if (a.rel && isPhoto(a) && /\.(jpe?g|png|heic|heif|gif|webp|tiff?)$/i.test(a.rel)) {
    const u = `/api/messages/${encodeURIComponent(M.session)}/image?domain=${encodeURIComponent(a.domain)}&rel=${encodeURIComponent(a.rel)}`;
    return `<img class="att-img" loading="lazy" alt="${esc(a.name)}" data-name="${esc(a.name)}" data-big="${esc(authUrl(u + "&big=1"))}" src="${esc(authUrl(u))}">`;
  }
  return `<div class="att">${icon("files", 14)} ${esc(attKind(a))} · ${esc(a.name)}</div>`;
}
function showChatExport(ids) {
  const M = chatSlot(); M.exportIds = ids;
  const one = ids.length === 1 ? M.chats.find((c) => c.id === ids[0]) : null;
  const what = one ? `“${one.title}”` : ids.length ? `${ids.length} conversations` : `all ${M.chats.length} conversations`;
  showModal(`<div id="chat-export"><h2 style="margin-top:0">Export ${esc(what)}</h2>
    <p class="muted">${one ? "It becomes a page" : "Each conversation becomes a page"} that opens in any browser, with its photos and files next to it.</p>
    <div style="margin:12px 0">${destLine(M.dest, "choose-msg-dest")}</div>
    <div><label class="toggle"><input type="checkbox" data-mopt="attachments" ${M.attachments ? "checked" : ""}> Include photos &amp; files</label></div>
    <div style="margin-top:6px"><label class="toggle"><input type="checkbox" data-mopt="makePdf" ${M.makePdf ? "checked" : ""}> Also make a PDF${one ? "" : " of each conversation"}</label></div>
    <div class="row" style="margin-top:18px"><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-action="export-messages">Export</button></div></div>`);
  const go = $("#modal .btn.primary"); if (go) go.focus();
}
function convoHtml(msgs) {
  const M = chatSlot();
  const chat = M.chats.find((c) => c.id === M.chatId) || {};
  let lastDay = null; let out = convoHead() + (msgs.length >= 400 ? '<p class="muted small" style="text-align:center">Showing the latest 400 messages. The export includes all of them.</p>' : "");
  for (const m of msgs) {
    const t = m.time ? new Date(m.time) : null;
    const day = t ? t.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" }) : "Unknown date";
    if (day !== lastDay) { out += `<div class="day">${esc(day)}</div>`; lastDay = day; }
    const who = chat.group && !m.from_me ? `<span class="who">${esc(m.sender)}</span>` : "";
    const atts = m.attachments.map(attHtml).join("");
    out += `<div class="bub${m.from_me ? " me" : ""}"><div>${who}${esc(m.text)}${atts}<span class="tm">${t ? esc(t.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })) : ""}</span></div></div>`;
  }
  return msgs.length ? out : out + '<p class="muted">No messages.</p>';
}

function showDataExport() {
  const D = state.data;
  showModal(`<div id="data-export"><h2 style="margin-top:0">Export everything</h2>
    <p class="muted" id="data-export-what">${dataExportWhat()}</p>
    <div style="margin:12px 0">${destLine(D.dest || "", "choose-data-dest")}</div>
    <div><label class="toggle"><input type="checkbox" data-dopt="includeChats" ${D.includeChats ? "checked" : ""}> Include Messages &amp; WhatsApp</label></div>
    <div style="margin-top:6px"><label class="toggle"><input type="checkbox" data-dopt="makePdf" ${D.makePdf ? "checked" : ""}> Also make PDFs</label></div>
    <div class="row" style="margin-top:18px"><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-action="export-data-all">Export</button></div></div>`);
  const go = $("#modal .btn.primary"); if (go) go.focus();
}
const dataExportWhat = () => `One folder you can open in any browser: contacts (.vcf), calendar (.ics), notes, calls, voicemail, memos and Safari${state.data.includeChats ? ", plus Messages and WhatsApp" : ""}.`;
/* ---- your data: contacts, calls, notes, voicemail, memos, calendar, Safari, Expert mode ---- */
const isDataPage = () => state.page === "data" || state.page === "contacts";
const DATA_TABS = ["contacts", "calls", "notes", "voicemail", "voicememos", "calendar", "reminders", "places", "health", "safari_history", "safari_bookmarks", "recover", "chatapps", "files"];
const SPECIAL_TABS = { recover: "Recover deleted", chatapps: "Other chat apps", files: "Files (Expert)" };
const fmtDur = (s) => (s == null ? "" : s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`);
async function renderData() {
  const D = state.data;
  if (!D.session) {
    main.innerHTML = state.page === "contacts"
      ? `${pageHead("contacts", "Contacts", `See, search and download your contacts, or ${ON_MAC ? "add them to the Mac's Contacts app" : "open them in your contacts app"}.`)}<div id="dlist">${loading("Looking for backups…")}</div>`
      : `${pageHead("data", "Your data", `Contacts, calls, notes, voicemail, Voice Memos, calendar and Safari from a backup on this ${PC}, plus every file inside it.`)}<div id="dlist">${loading("Looking for backups…")}</div>`;
    try { state.backups = await api("/api/backups"); } catch (e) { $("#dlist").innerHTML = errorBox(e.message, "go-data"); return; }
    if (!isDataPage() || D.session) return;
    const list = state.backups.backups.filter((b) => b.complete);
    const pg = state.page === "contacts" ? "contacts" : "data";
    if (!list.length) { $("#dlist").innerHTML = readFromPhoneCard(pg, list); return; }
    pickSource(list);
    $("#dlist").innerHTML = sourceBar(pg) + readFromPhoneCard(pg, list) + openingBox("data");
    openSourceFor(pg);
    return;
  }
  const exporting = [...state.jobs.values()].some((j) => j.kind === "export-data" && j.status === "running");
  if (state.page === "contacts") D.tab = "contacts";
  const tabLabel = (k) => SPECIAL_TABS[k] || D.labels[k] || k;
  // categories down the left (like a mail app), the tools in their own group below
  const cat = (k) => `<button data-dtab="${k}" class="${D.tab === k ? "on" : ""}" aria-pressed="${D.tab === k}">${icon(k, 22)}<span>${esc(tabLabel(k))}</span>${!SPECIAL_TABS[k] && D.counts[k] != null ? `<span class="n">${D.counts[k]}</span>` : ""}</button>`;
  const cats = `<div class="data-cats">${DATA_TABS.filter((k) => !SPECIAL_TABS[k]).map(cat).join("")}<div class="cats-h">Tools</div>${DATA_TABS.filter((k) => SPECIAL_TABS[k]).map(cat).join("")}</div>`;
  const contactsMode = state.page === "contacts";
  main.innerHTML = contactsMode ? `
    ${pageHead("contacts", "Contacts", `${D.counts.contacts ?? 0} contacts`)}
    ${sourceBar("contacts")}
    <div class="card row export-all">${icon("export", 44)}
      <div><b>Keep or move your contacts</b><div class="muted small"><b>Download</b> saves a vCard (.vcf, opens in Contacts, Gmail, Outlook or on another phone) and an Excel-ready CSV.
        ${ON_MAC ? "<b>Add to Mac Contacts</b> opens them in the Contacts app, which asks before importing; with iCloud Contacts on, they then reach your other iPhone and iPad too." : "<b>Open in contacts app</b> hands them to the app Windows uses for contacts (usually Outlook), which asks before importing."}</div>
        <div style="margin-top:4px">${destLine(D.dest || "", "choose-data-dest")}</div></div>
      <span class="spacer"></span>
      <button class="btn" data-action="contacts-to-mac">${ON_MAC ? "Add to Mac Contacts" : "Open in contacts app"}</button>
      <button class="btn primary" data-action="contacts-export" ${exporting ? "disabled" : ""}>${exporting ? '<span class="spin"></span> Saving…' : "Download"}</button>
    </div>
    <div id="dtab">${loading("Loading…")}</div>` : `
    ${pageHead("data", "Your data", `Everything in this backup, from contacts to every file`,
      `<button class="btn primary" data-action="data-export-dialog" ${exporting ? "disabled" : ""}>${exporting ? '<span class="spin"></span> Exporting…' : "Export everything…"}</button>`)}
    ${sourceBar("data")}
    <div class="dest-under">${destLine(D.dest || "", "choose-data-dest")}</div>
    <div class="data-layout">${cats}<div id="dtab">${loading("Loading…")}</div></div>`;
  if (D.tab === "files") return renderFiles();
  if (D.tab === "recover") return renderRecover();
  if (D.tab === "chatapps") return renderChatApps();
  const kind = D.tab;
  if (!D.items[kind]) {
    try { const r = await api(`/api/data/${D.session}/items/${kind}`); D.items[kind] = r.items; D.totals[kind] = r.total; }
    catch (e) { $("#dtab").innerHTML = errorBox(e.message, "go-data"); return; }
    if (isDataPage() && state.data.tab === kind) renderData();
    return;
  }
  const q = D.query.toLowerCase();
  const words = (it) => Object.values(it).map((v) => (typeof v === "string" ? v : Array.isArray(v) ? JSON.stringify(v) : "")).join(" ").toLowerCase();
  const items = D.items[kind].filter((it) => !q || words(it).includes(q));  // values only: "name" no longer matches every row
  const more = D.totals[kind] > D.items[kind].length ? `<p class="muted small">Showing the first ${D.items[kind].length} of ${D.totals[kind]}. The export includes all of them.</p>` : "";
  const tools = `<div class="toolbar"><input class="search" id="dq" placeholder="Search ${esc(tabLabel(kind).toLowerCase())}" value="${esc(D.query)}">
      <span class="spacer"></span>${["voicemail", "voicememos"].includes(kind) ? '<audio id="player" controls style="height:32px"></audio>' : ""}
      <button class="btn small" data-action="export-data-kind" data-kind="${kind}" ${exporting || !D.items[kind].length ? "disabled" : ""}>Export ${esc(tabLabel(kind))}</button></div>`;
  let body = "";
  if (!D.items[kind].length) body = `<div class="card muted">Not in this backup.${kind === "voicemail" ? " Visual voicemail is only kept when your carrier supports it." : kind === "health" ? " Health and Apple Watch data are only saved in <b>encrypted</b> backups: turn on “Encrypt local backup” for this iPhone in " + APPLE_APP + ", make a new backup, and open it here." : kind === "places" ? " Places come from photos that have a location." : ""}</div>`;
  else if (kind === "notes") {
    body = items.map((n) => `<div class="card" style="margin-bottom:10px;cursor:pointer" data-note="${n.id}"><div class="row"><b>${esc(n.title)}</b>${n.locked ? ' <span class="badge">🔒 Locked</span>' : ""}<span class="spacer"></span><span class="muted small">${esc(n.folder)} · ${esc(fmtDate(n.modified))}</span></div>
      <div style="white-space:pre-wrap;margin-top:6px;${D.open.has(n.id) ? "" : "max-height:3.1em;overflow:hidden;color:var(--muted)"}">${esc(n.text)}</div></div>`).join("");
  } else {
    const COLS = {
      contacts: [["Name", (c) => `<b>${esc(c.name)}</b>${c.title || (c.org && c.org !== c.name) ? `<div class="muted small">${esc([c.title, c.org !== c.name ? c.org : ""].filter(Boolean).join(", "))}</div>` : ""}`], ["Phones", (c) => c.phones.map(([l, v]) => `${l ? `<span class="muted small">${esc(l)}</span> ` : ""}${esc(v)}`).join("<br>")], ["E-mails", (c) => c.emails.map(([, v]) => esc(v)).join("<br>")], ["Birthday", (c) => esc(c.birthday)]],
      calls: [["Time", (c) => esc(fmtDate(c.time))], ["Who", (c) => `<b>${esc(c.who)}</b>${c.who !== c.number ? `<div class="muted small">${esc(c.number)}</div>` : ""}`], ["", (c) => `<span class="badge ${c.direction === "Missed" ? "" : "brand"}" style="${c.direction === "Missed" ? "color:var(--bad)" : ""}">${esc(c.direction)}</span>`], ["Type", (c) => esc(c.type)], ["Length", (c) => esc(fmtDur(c.duration_s))]],
      voicemail: [["Time", (v) => esc(fmtDate(v.time))], ["From", (v) => `<b>${esc(v.who)}</b>`], ["Length", (v) => esc(fmtDur(v.duration_s))], ["", (v) => `<button class="btn small" data-action="play" data-kind="voicemail" data-id="${v.id}">▶ Play</button>`]],
      voicememos: [["Title", (v) => `<b>${esc(v.title)}</b>`], ["Recorded", (v) => esc(fmtDate(v.time))], ["Length", (v) => esc(fmtDur(v.duration_s))], ["", (v) => `<button class="btn small" data-action="play" data-kind="voicememos" data-id="${v.id}">▶ Play</button>`]],
      calendar: [["Starts", (e) => esc(fmtDate(e.start, !e.all_day)) + (e.all_day ? ' <span class="badge">All day</span>' : "")], ["Event", (e) => `<b>${esc(e.title)}</b>${e.location ? `<div class="muted small">${esc(e.location)}</div>` : ""}`], ["Calendar", (e) => esc(e.calendar)], ["Repeats", (e) => esc((e.repeats || "").replace(/^FREQ=/, "").replace(/;.*/, "").toLowerCase())]],
      places: [["Taken", (p) => esc(fmtDate(p.time))], ["Photo", (p) => `<b>${esc(p.file)}</b>`], ["Where", (p) => `${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}`]],
      health: [["Day", (d) => `<b>${esc(d.date)}</b>`], ["Steps", (d) => d.steps != null ? d.steps.toLocaleString() : ""], ["Distance", (d) => d.distance_km != null ? `${d.distance_km} km` : ""],
        ["Active energy", (d) => d.active_kcal != null ? `${d.active_kcal} kcal` : ""], ["Flights", (d) => d.flights ?? ""], ["Heart rate", (d) => d.hr_avg != null ? `${d.hr_avg} bpm <span class="muted small">(${d.hr_min}–${d.hr_max})</span>` : ""]],
      reminders: [["", (r) => (r.done ? '<span class="badge brand">✓ Done</span>' : "")], ["Reminder", (r) => `<b>${esc(r.title)}</b>${r.flagged ? ' <span style="color:var(--watch)">⚑</span>' : ""}${r.notes ? `<div class="muted small">${esc(r.notes)}</div>` : ""}`], ["List", (r) => esc(r.list)], ["Due", (r) => esc(fmtDate(r.due))]],
      safari_history: [["Time", (h) => esc(fmtDate(h.time))], ["Page", (h) => `<b>${esc(h.title || h.url)}</b><div class="muted small">${esc(h.url)}</div>`]],
      safari_bookmarks: [["Folder", (b) => esc(b.folder)], ["Bookmark", (b) => `<b>${esc(b.title)}</b><div class="muted small">${esc(b.url)}</div>`]],
    }[kind];
    body = `<table class="list"><tr>${COLS.map(([h]) => `<th>${esc(h)}</th>`).join("")}</tr>${items.map((it) => `<tr>${COLS.map(([, f]) => `<td>${f(it)}</td>`).join("")}</tr>`).join("")}</table>`;
  }
  $("#dtab").innerHTML = tools + more + body;
  const box = $("#dq");
  box.oninput = () => { D.query = box.value; const pos = box.selectionStart; renderData(); const nb = $("#dq"); if (nb) { nb.focus(); nb.setSelectionRange(pos, pos); } };
}
async function renderFiles() {
  const D = state.data; const F = D.files;
  if (!F.domains) {
    try { F.domains = (await api(`/api/data/${D.session}/domains`)).domains; } catch (e) { $("#dtab").innerHTML = errorBox(e.message, "go-data"); return; }
  }
  if (F.domain && !F.entries) {
    try { F.entries = (await api(`/api/data/${D.session}/files?domain=${encodeURIComponent(F.domain)}&path=${encodeURIComponent(F.path)}`)).entries; }
    catch (e) { $("#dtab").innerHTML = errorBox(e.message, "go-data"); return; }
  }
  if (!isDataPage() || D.tab !== "files") return;
  const crumbs = F.domain ? [`<button class="btn link" data-action="file-root">All areas</button>`, `<button class="btn link" data-action="file-dir" data-path="">${esc(F.domain)}</button>`,
    ...F.path.split("/").filter(Boolean).map((part, i, arr) => `<button class="btn link" data-action="file-dir" data-path="${esc(arr.slice(0, i + 1).join("/"))}">${esc(part)}</button>`)].join(" › ") : "";
  const q = D.query.toLowerCase();
  const html = !F.domain
    ? `<p class="muted small">Every app and system area in the backup. Read-only: nothing here changes the backup.</p>
       <table class="list"><tr><th>Area</th><th class="num">Files</th></tr>${F.domains.filter((d) => !q || d.domain.toLowerCase().includes(q)).map((d) => `<tr><td><button class="btn link" data-action="file-domain" data-domain="${esc(d.domain)}">${esc(d.domain)}</button></td><td class="num">${d.files}</td></tr>`).join("")}</table>`
    : `<div class="row" style="margin-bottom:10px">${crumbs}</div>
       <table class="list"><tr><th>Name</th><th class="num">Size</th><th>Modified</th><th></th></tr>${F.entries.filter((e) => !q || e.name.toLowerCase().includes(q)).map((e) => e.dir
        ? `<tr><td>${icon("files", 16)} <button class="btn link" data-action="file-dir" data-path="${esc(e.path)}">${esc(e.name)}</button></td><td></td><td></td><td></td></tr>`
        : `<tr><td>${icon("data", 16)} <button class="btn link" data-action="file-view" data-path="${esc(e.path)}">${esc(e.name)}</button></td><td class="num">${fmtBytes(e.size)}</td><td>${esc(fmtDate(e.modified))}</td><td class="num"><button class="btn small" data-action="file-save" data-path="${esc(e.path)}">Save to ${PC}</button></td></tr>`).join("") || '<tr><td colspan="4" class="muted">Empty folder.</td></tr>'}</table>`;
  $("#dtab").innerHTML = `<div class="toolbar"><input class="search" id="dq" placeholder="Filter" value="${esc(D.query)}"></div>` + html;
  const box = $("#dq");
  box.oninput = () => { D.query = box.value; const pos = box.selectionStart; renderFiles(); const nb = $("#dq"); if (nb) { nb.focus(); nb.setSelectionRange(pos, pos); } };
}
async function openData(path, password) {
  try {
    const job = await post("/api/data/open", password == null ? { path } : { path, password });
    state.openJobs = state.openJobs || {}; state.openJobs[job.id] = { kind: "data", path, password };
    watchJob(job);
  } catch (e) {
    if (e.data && e.data.needs_password) { sourceFailed("data", e.message, true, password); askSourcePassword("data", e.message); }
    else sourceFailed("data", e.message, false, password);
  }
}

/* ---- backup place: this Mac or an external drive ---- */
function locationCard(L) {
  if (!L) return "";
  return `<div id="bloc" class="card loc">${icon(L.external ? "drive" : "mac", 42)}<div><div class="muted small">Backups go to</div><b>${esc(L.name)}</b>
    <div class="muted small">${L.connected ? `${L.free_gb} GB free of ${L.total_gb} GB` : "Not connected"}</div>${L.warning ? `<span class="warn small">${esc(L.warning)}</span>` : ""}</div>
    <span class="spacer"></span><button class="btn small" data-action="choose-location">Change…</button></div>`;
}
async function showLocationPicker() {
  const r = await api("/api/backup-location");
  if (!r.drives.some((x) => x.path === r.current.path)) r.drives.push({ ...r.current, usable: r.current.connected && !r.current.warning });  // a folder you picked yourself
  const ext = r.drives.filter((x) => x.external);
  showModal(`<div class="row" style="gap:12px;flex-wrap:nowrap">${icon("drive", 42)}<h2 style="margin:0">Where should backups go?</h2></div>
    <p class="muted">Choose this ${PC} or an external SSD or hard drive. Backups already made stay where they are and keep showing in the list.</p>
    <div class="drive-list">${r.drives.map((x) => `<button class="drive-opt${x.path === r.current.path ? " on" : ""}" data-action="set-location" data-path="${esc(x.external ? x.path : "")}" ${x.usable === false ? "disabled" : ""}>
      ${icon(x.external ? "drive" : "mac", 38)}<span><b>${esc(x.name)}${x.path === r.current.path ? " ✓" : ""}</b><span class="muted small">${x.free_gb != null ? `${x.free_gb} GB free` : ""}${x.filesystem ? ` · ${esc(x.filesystem)}` : ""}</span>${x.warning ? `<span class="warn small">${esc(x.warning)}</span>` : ""}</span></button>`).join("")}</div>
    ${ext.length ? "" : `<div class="note info">No external drive found. Plug in an SSD or hard drive (${ON_MAC ? "APFS" : "NTFS"} or exFAT), then <button class="btn link" data-action="choose-location">look again</button>.</div>`}
    <div class="row" style="margin-top:14px"><button class="btn" data-action="pick-folder-location">Choose a folder…</button><span class="spacer"></span><button class="btn primary" data-close>Done</button></div>`);
}
async function startBackup(force) {
  const d = device();
  if (state.startingBackup) return;  // a double-click must not ask for two backups
  state.startingBackup = true;
  try {
    watchJob(await post(`/api/devices/${encodeURIComponent(d.udid)}/backup${force ? "?force=true" : ""}`));
    render();
  } catch (e) {
    if (e.status === 409 && e.data && e.data.needs_space) {
      const c = e.data.check; const L = c.location;
      const pct = L.free_gb != null ? Math.min(100, Math.round((100 * L.free_gb) / Math.max(c.needed_gb, 0.1))) : 0;
      showModal(`<div class="row" style="gap:12px;flex-wrap:nowrap">${icon("warning", 42)}<h2 style="margin:0">Not enough space</h2></div>
        <p>${esc(e.message)}</p>
        <div class="space"><div class="row small"><span>Free on ${esc(L.name)}</span><span class="spacer"></span><b>${L.free_gb ?? 0} GB</b></div><div class="bar"><i style="width:${pct}%;background:var(--bad)"></i></div>
          <div class="row small" style="margin-top:6px"><span>Backup needs ${c.exact ? "about" : "up to"}</span><span class="spacer"></span><b>${c.needed_gb} GB</b></div><div class="bar"><i style="width:100%"></i></div></div>
        <div class="row" style="margin-top:16px"><button class="btn" data-close>Cancel</button><button class="btn" data-action="backup-force">Back up anyway</button><span class="spacer"></span><button class="btn primary" data-action="choose-location">${L.external ? "Choose another drive" : "Choose an external drive"}</button></div>
        <div class="note info" style="margin-top:14px">Only need your messages, chats and contacts? A <b>data-only backup</b> keeps those (about 1–3 GB) and skips photos and videos. <button class="btn link" data-action="sample-ask">Make a data-only backup</button></div>`);
    } else throw e;
  } finally { state.startingBackup = false; }
}

/* ---- Phase 2b: recover deleted, other chat apps, file viewer, app files ---- */
const RECOVER_SOURCES = [["messages", "Messages"], ["whatsapp", "WhatsApp"], ["notes", "Notes"], ["calls", "Call history"]];
async function renderRecover() {
  const D = state.data; const src = D.recoverSource;
  const seg = `<div class="seg" style="margin-bottom:12px">${RECOVER_SOURCES.map(([k, l]) => `<button data-action="recover-src" data-src="${k}" class="${src === k ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`;
  if (!D.recover[src]) {
    $("#dtab").innerHTML = seg + loading("Looking for leftovers of deleted text…");
    try { D.recover[src] = await api(`/api/data/${D.session}/recover/${src}`); } catch (e) { $("#dtab").innerHTML = seg + errorBox(e.message, "go-data"); return; }
    if (isDataPage() && D.tab === "recover") renderRecover();
    return;
  }
  const r = D.recover[src]; const q = D.query.toLowerCase();
  const items = r.items.filter((i) => !q || i.text.toLowerCase().includes(q));
  $("#dtab").innerHTML = seg + `<div class="note info">${icon("recover", 22)} ${esc(r.note || "")}</div>` +
    `<div class="toolbar"><input class="search" id="dq" placeholder="Search recovered text" value="${esc(D.query)}"><span class="spacer"></span>
      <button class="btn small" data-action="recover-save" ${r.items.length ? "" : "disabled"}>Save as text file</button></div>` +
    (!r.found ? `<div class="card muted">This backup has no ${esc(r.label)} database.</div>`
      : !items.length ? `<div class="card muted">Nothing deleted was found here.</div>`
      : `<table class="list"><tr><th>Recovered text</th><th>Found in</th></tr>${items.map((i) => `<tr><td style="white-space:pre-wrap">${esc(i.text)}</td><td><span class="badge">${esc(i.where)}</span></td></tr>`).join("")}</table>`);
  const box = $("#dq"); box.oninput = () => { D.query = box.value; const pos = box.selectionStart; renderRecover(); const nb = $("#dq"); if (nb) { nb.focus(); nb.setSelectionRange(pos, pos); } };
}
async function renderChatApps() {
  const D = state.data;
  if (D.appView) return renderAppChats();
  if (!D.chatapps) {
    $("#dtab").innerHTML = loading("Looking for other chat apps…");
    try { D.chatapps = (await api(`/api/data/${D.session}/chatapps`)).apps; } catch (e) { $("#dtab").innerHTML = errorBox(e.message, "go-data"); return; }
    if (isDataPage() && D.tab === "chatapps") renderChatApps();
    return;
  }
  $("#dtab").innerHTML = `<div class="note info">${icon("chatapps", 22)} These apps keep chats in their own formats. PhoneExport reads their chats automatically, so some names or messages can be missing; you can always save the app's raw files too.</div>` +
    (D.chatapps.length ? `<div class="app-cards">${D.chatapps.map((a) => `<div class="card loc">${icon("chatapps", 40)}<div><b>${esc(a.app)}</b><div class="muted small">${a.files} files · ${fmtBytes(a.size)}${a.databases.length ? ` · ${a.databases.length} database${a.databases.length === 1 ? "" : "s"}` : ""}</div></div><span class="spacer"></span>${a.databases.length ? `<button class="btn small primary" data-action="chatapp-read" data-app="${esc(a.app)}">Read messages</button>` : ""}<button class="btn small" data-action="chatapp-save" data-app="${esc(a.app)}">Save raw data</button></div>`).join("")}</div>`
      : `<div class="card muted">None of the 14 chat apps PhoneExport knows (Viber, LINE, Telegram, Signal, WeChat, Messenger, Kik, Snapchat, Skype, Discord, Instagram, Tinder, Tango, Hike) are in this backup.</div>`);
}
async function openViewer(domain, path) {
  const D = state.data;
  showModal(loading("Opening…"));
  let v;
  try { v = await api(`/api/data/${D.session}/view?domain=${encodeURIComponent(domain)}&path=${encodeURIComponent(path)}`); }
  catch (e) { showModal(`<p>${esc(e.message)}</p><div class="row"><span class="spacer"></span><button class="btn primary" data-close>Close</button></div>`); return; }
  const head = `<div class="row" style="gap:10px;flex-wrap:nowrap">${icon("files", 34)}<div style="min-width:0"><b>${esc(v.name)}</b><div class="muted small" style="word-break:break-all">${esc(domain)} › ${esc(path)} · ${fmtBytes(v.size)}</div></div></div>`;
  const foot = `<div class="row" style="margin-top:12px"><button class="btn" data-action="file-save" data-path="${esc(path)}">Save to ${PC}</button><span class="spacer"></span><button class="btn primary" data-close>Close</button></div>`;
  let body = "";
  if (v.kind === "sqlite") {
    body = `<p class="muted small">Database with ${v.tables.length} tables. Choose one to look inside.</p><div class="tablist">${v.tables.map((t) => `<button class="btn small" data-action="view-table" data-domain="${esc(domain)}" data-path="${esc(path)}" data-table="${esc(t.name)}" data-offset="0">${esc(t.name)} <span class="muted">${t.rows ?? "?"}</span></button>`).join("")}</div><div id="tbl"></div>`;
  } else if (v.kind === "plist") body = `<pre class="viewer">${esc(JSON.stringify(v.value, null, 2))}</pre>`;
  else if (v.kind === "text") body = `<pre class="viewer">${esc(v.text)}${v.truncated ? "\n…" : ""}</pre>`;
  else if (v.kind === "image") body = `<img class="viewer-img" src="${esc(authUrl(`/api/data/${D.session}/image?domain=${encodeURIComponent(domain)}&path=${encodeURIComponent(path)}`))}" alt="">`;
  else body = `<p class="muted small">Not a format PhoneExport can show. First bytes:</p><pre class="viewer">${esc((v.hex || "").replace(/(.{64})/g, "$1\n"))}</pre>`;
  showModal(head + body + foot);
  $("#modal .card").classList.add("wide-modal");
}
async function viewTable(domain, path, table, offset) {
  const r = await api(`/api/data/${state.data.session}/table?domain=${encodeURIComponent(domain)}&path=${encodeURIComponent(path)}&table=${encodeURIComponent(table)}&offset=${offset}&limit=50`);
  const nav = `<div class="row small" style="margin:8px 0"><b>${esc(table)}</b><span class="muted">rows ${r.total ? offset + 1 : 0}–${Math.min(offset + 50, r.total)} of ${r.total}</span><span class="spacer"></span>
    <button class="btn small" data-action="view-table" data-domain="${esc(domain)}" data-path="${esc(path)}" data-table="${esc(table)}" data-offset="${Math.max(0, offset - 50)}" ${offset ? "" : "disabled"}>‹ Previous</button>
    <button class="btn small" data-action="view-table" data-domain="${esc(domain)}" data-path="${esc(path)}" data-table="${esc(table)}" data-offset="${offset + 50}" ${offset + 50 < r.total ? "" : "disabled"}>Next ›</button></div>`;
  $("#tbl").innerHTML = nav + `<div class="tblwrap"><table class="list small"><tr>${r.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>${r.rows.map((row) => `<tr>${row.map((c) => `<td>${esc(c ?? "")}</td>`).join("")}</tr>`).join("")}</table></div>`;
}
async function showAppFiles(bid, name, path) {
  const d = device();
  showModal(loading("Opening the app's files…"));
  let r;
  try { r = await api(`/api/devices/${encodeURIComponent(d.udid)}/apps/${encodeURIComponent(bid)}/files?path=${encodeURIComponent(path)}`); }
  catch (e) { showModal(`<p>${esc(e.message)}</p><div class="row"><span class="spacer"></span><button class="btn primary" data-close>Close</button></div>`); return; }
  const parts = path.split("/").filter(Boolean);
  const crumbs = parts.map((p, i) => `<button class="btn link" data-action="app-files" data-bid="${esc(bid)}" data-name="${esc(name)}" data-path="/${esc(parts.slice(0, i + 1).join("/"))}">${esc(p)}</button>`).join(" › ");
  showModal(`<div class="row" style="gap:10px;flex-wrap:nowrap">${icon("files", 38)}<div><b>${esc(name)}</b><div class="muted small">Files this app shares with computers</div></div></div>
    <div class="row small" style="margin:10px 0">${crumbs}</div>
    <table class="list">${r.entries.map((e) => e.dir
      ? `<tr><td>${icon("files", 16)} <button class="btn link" data-action="app-files" data-bid="${esc(bid)}" data-name="${esc(name)}" data-path="${esc(e.path)}">${esc(e.name)}</button></td><td></td><td></td></tr>`
      : `<tr><td>${icon("data", 16)} ${esc(e.name)}</td><td class="num">${fmtBytes(e.size)}</td><td class="num"><button class="btn small" data-action="app-file-save" data-bid="${esc(bid)}" data-path="${esc(e.path)}">Save to ${PC}</button></td></tr>`).join("") || '<tr><td class="muted">Empty folder.</td></tr>'}</table>
    <div class="row" style="margin-top:12px"><span class="spacer"></span><button class="btn primary" data-close>Done</button></div>`);
  $("#modal .card").classList.add("wide-modal");
}
function savedToast(title, path) {
  watchJob({ id: "saved-" + Date.now(), kind: "file", title, status: "done", progress: 100, detail: "", result: { folder: path }, error: null });
}

/* ---- phone-to-phone transfer ---- */
/* What to move: one tile per chat app (the way people look for it), "Other app" for the rest, and Everything.
   mode = what the server does; bundle = the app for app tiles. */
const XFER_TILES = [
  { k: "whatsapp", mode: "whatsapp", bundle: "net.whatsapp.WhatsApp", ic: "whatsapp", t: "WhatsApp", sub: "Chats, photos and voice notes" },
  { k: "whatsapp_business", mode: "whatsapp_business", bundle: "net.whatsapp.WhatsAppSMB", ic: "whatsapp", t: "WhatsApp Business", sub: "The business app's chats" },
  { k: "viber", mode: "app", bundle: "com.viber", ic: "viber", t: "Viber", sub: "Chats, photos and stickers" },
  { k: "wechat", mode: "app", bundle: "com.tencent.xin", ic: "wechat", t: "WeChat", sub: "Chats, photos and voice" },
  { k: "line", mode: "app", bundle: "jp.naver.line", ic: "line", t: "LINE", sub: "Chats, photos and stickers" },
  { k: "kik", mode: "app", bundle: "com.kik.chat", ic: "kik", t: "Kik", sub: "Chats and photos" },
  { k: "other", mode: "app", bundle: null, ic: "apps", t: "Other app", sub: "Tango and any other app" },
  { k: "everything", mode: "everything", bundle: null, ic: "transfer", t: "Everything", sub: "Apps, photos, messages, settings" },
];
const TILE_BUNDLES = new Set(XFER_TILES.filter((x) => x.bundle).map((x) => x.bundle));
const xferTile = (X) => XFER_TILES.find((x) => x.k === X.tile) || XFER_TILES[0];
/* a check belongs to exactly what was checked: change the app, a device or the mode and it no longer counts */
const xferKey = (X) => `${X.mode}|${X.from}|${X.to}|${X.mode === "app" ? X.app : ""}`;
const xferLabel = (X) => {
  const tl = xferTile(X);
  return tl.k === "other" ? ((X.apps || []).find((a) => a.bundle === X.app) || {}).name || "the app" : tl.t;
};
const otherApps = (X) => (X.apps || []).filter((a) => !TILE_BUNDLES.has(a.bundle));
/* "Other app": keep the app chosen before, else the first one that can move (chat apps first) */
function pickOtherApp(X) {
  const list = otherApps(X);
  if (list.some((a) => a.bundle === X.app)) return;
  const keep = X.otherApp && list.some((a) => a.bundle === X.otherApp) ? X.otherApp : null;
  X.app = keep || (list.find((a) => a.chat && a.on_target !== false && !a.note) || {}).bundle || null;  // else "Choose an app"
}
/* the sending phone's apps (sizes, and whether the receiving one has them): for the tiles and the "Other app" list */
function xferLoadApps(X, to) {
  const key = `${X.from}|${X.to}|${to && to.state === "ready" ? 1 : 0}`;  // read again once the receiving one trusts this computer
  if (!X.from || X.appsFor === key) return;
  X.appsFor = key; X.apps = null; X.appsError = null;
  api(`/api/transfer/apps?source=${encodeURIComponent(X.from)}&target=${encodeURIComponent(X.to || "")}`)
    .then((r) => { if (state.xfer.appsFor !== key) return; X.apps = r.apps; X.appsError = null;
      if (X.tile === "other") pickOtherApp(X);
      if (state.page === "transfer") renderTransfer(); })
    .catch((e) => { if (state.xfer.appsFor !== key) return; X.apps = []; X.appsError = e.message; if (state.page === "transfer") renderTransfer(); });
}
function xferTileHtml(X, tl, from) {
  const a = tl.bundle && X.apps ? X.apps.find((x) => x.bundle === tl.bundle) : null;
  let sub = tl.sub, dim = false;
  if (from && X.apps && !X.appsError) {
    if (tl.bundle) { if (a) sub = a.data_bytes ? `${fmtBytes(a.data_bytes)} on ${from.name}` : `On ${from.name}`; else { sub = `Not on ${from.name}`; dim = true; } }
    else if (tl.k === "other") { const n = otherApps(X).length; sub = n ? `${n} more app${n === 1 ? "" : "s"} on ${from.name}` : `No other apps on ${from.name}`; }
  }
  // the app's real icon from the phone when it is there; PhoneExport's own drawing underneath (and when it isn't)
  const pic = a && from ? `<img alt="" loading="lazy" src="${esc(authUrl(`/api/devices/${encodeURIComponent(from.udid)}/apps/${encodeURIComponent(a.bundle)}/icon`))}">` : "";
  return `<button class="mode-opt${X.tile === tl.k ? " on" : ""}${dim ? " dim" : ""}" data-action="xfer-tile" data-tile="${tl.k}" aria-pressed="${X.tile === tl.k}">
    <span class="tile-ico-wrap">${icon(tl.ic, 34)}${pic}</span><span><b>${esc(tl.t)}</b><span class="muted small">${esc(sub)}</span></span></button>`;
}
/* under the tiles: what the chosen tile does, or the app list for "Other app" */
function xferDetail(X, from, to) {
  const tl = xferTile(X);
  const recv = to ? to.name : "the receiving iPhone";
  if (tl.k === "everything") return `<p class="muted small xfer-note">${esc(recv)} becomes a copy of the sending device: what is on it now is replaced.</p>`;
  if (tl.k !== "other") return `<p class="muted small xfer-note">Only ${esc(tl.t)} changes on ${esc(recv)}; everything else on it stays as it is.${tl.mode === "app" ? ` Install ${esc(tl.t)} there from the App Store first, but don't sign in yet.` : ""}</p>`;
  if (!from) return `<div class="card app-pick muted">Connect the sending iPhone to see its apps.</div>`;
  if (from.state !== "ready") return `<div class="card app-pick muted">Trust this ${PC} on ${esc(from.name)} first to see its apps.</div>`;
  if (X.appsError) return `<div class="card app-pick"><div class="row"><span class="muted">${esc(X.appsError)}</span><span class="spacer"></span><button class="btn small" data-action="xfer-apps-retry">Try again</button></div></div>`;
  if (!X.apps) return `<div class="card app-pick">${loading(`Reading the apps on ${from.name}… this can take a minute.`)}</div>`;
  const list = otherApps(X);
  if (!list.length) return `<div class="card app-pick muted">No other apps on ${esc(from.name)}.</div>`;
  const movable = list.some((a) => !a.note);
  const opt = (a) => `<option value="${esc(a.bundle)}"${a.bundle === X.app ? " selected" : ""}>${esc(a.name)} · ${esc(fmtBytes(a.data_bytes))}${a.note ? ` · ${esc(a.note)}` : a.on_target === false && to ? ` · not on ${esc(to.name)} yet` : ""}</option>`;
  const chats = list.filter((a) => a.chat), others = list.filter((a) => !a.chat);
  return `<div class="card app-pick"><label class="small muted" for="xapp">App to move</label>
    <select id="xapp" class="search" data-xapp="1">${X.app ? "" : '<option value="" selected disabled>Choose an app</option>'}${chats.length ? `<optgroup label="Chat apps">${chats.map(opt).join("")}</optgroup>` : ""}${others.length ? `<optgroup label="Other apps">${others.map(opt).join("")}</optgroup>` : ""}</select>
    ${movable ? "" : `<p class="warn small" style="margin:8px 0 0">None of these apps can be moved this way.</p>`}
    <p class="muted small" style="margin:8px 0 0">Only that app changes on ${esc(recv)}. Install it there first, but don't sign in yet. Telegram needs no moving (its chats are online); Signal can only be moved with Signal's own transfer.</p></div>`;
}
function deviceTile(d, role) {
  if (!d) return `<div class="dev-tile empty-tile">${deviceArt("", true, 46)}<div><b>${role}</b><div class="muted small">Connect a device</div></div></div>`;
  return `<div class="dev-tile">${deviceArt("", d.state !== "ready", 46, wallFor(d))}<div><div class="muted small">${role}</div><b>${esc(d.name)}</b><div class="muted small">${esc(d.model || "")} · iOS ${esc(d.ios || "?")}</div>
    ${d.state !== "ready" ? '<span class="warn small">Not trusted yet: <button class="btn link small" data-go="overview">trust this ' + PC + ' on the Overview</button></span>' : ""}</div></div>`;
}
async function renderTransfer() {
  const X = state.xfer; const devs = state.devices;
  const ids = devs.map((d) => d.udid);
  if (!ids.includes(X.from)) X.from = ids[0] || null;
  if (!ids.includes(X.to) || X.to === X.from) X.to = ids.find((u) => u !== X.from) || null;
  const from = devs.find((d) => d.udid === X.from), to = devs.find((d) => d.udid === X.to);
  if (X.check && X.checkKey !== xferKey(X)) X.check = null;  // a device was unplugged, swapped or another app chosen
  const running = [...state.jobs.values()].find((j) => j.kind === "transfer" && j.status === "running");
  if (from && from.state === "ready" && !running) xferLoadApps(X, to);
  else if (!from || from.state !== "ready") { X.apps = null; X.appsFor = null; X.appsError = null; }
  const tiles = XFER_TILES.map((tl) => xferTileHtml(X, tl, from)).join("");
  const pick = (role, cur) => devs.length > 2 ? `<select class="search" data-xpick="${role}" style="min-width:0;width:100%;margin-top:8px">${devs.map((d) => `<option value="${esc(d.udid)}"${d.udid === cur ? " selected" : ""}>${esc(d.name)}</option>`).join("")}</select>` : "";
  let checkHtml = "";
  if (X.checking) checkHtml = loading("Checking both devices…");
  else if (X.check) {
    const ico = { ok: "✓", info: "ℹ", warn: "⚠", error: "✕" };
    checkHtml = `<div class="checklist">${X.check.checks.map((c) => `<div class="ck lvl-${c.level}"><span>${ico[c.level]}</span>${esc(c.text)}</div>`).join("")}</div>
      <div class="row" style="margin-top:14px"><span class="spacer"></span><button class="btn primary" data-action="xfer-start" ${X.check.ok && !running ? "" : "disabled"}>${running ? '<span class="spin"></span> Moving…' : "Start transfer"}</button></div>`;
  }
  main.innerHTML = pageHead("transfer", "Transfer", `Move WhatsApp, another app's data, or everything from one iPhone or iPad to another, with both connected to this ${PC}.`) +
    (devs.length < 2 ? `<div class="card loc" style="margin-bottom:14px">${deviceArt("", true, 40)}${deviceArt("", true, 40)}<div><b>Connect both devices</b><div class="muted small">Plug the sending and the receiving iPhone (or iPad) into this ${PC}, unlock both and tap Trust on each. ${devs.length} connected now.</div></div></div>` : "") +
    `<h2 class="step-h"><span>1</span> What to move</h2><div class="mode-list tiles">${tiles}</div>${xferDetail(X, from, to)}
    <h2 class="step-h"><span>2</span> From and to</h2>
    <div class="xfer-row">${deviceTile(from, "From")}${pick("from", X.from)}<button class="btn swap" data-action="xfer-swap" title="Swap" ${devs.length < 2 ? "disabled" : ""}>⇄</button>${deviceTile(to, "To")}${pick("to", X.to)}</div>
    <h2 class="step-h"><span>3</span> Check, then start</h2>
    <div class="card"><div class="row"><b>Before anything is changed</b><span class="spacer"></span>
      <button class="btn" data-action="xfer-check" ${from && to && from.udid !== to.udid && (X.mode !== "app" || X.app) ? "" : "disabled"}>Check both devices</button></div>
      <p class="muted small" style="margin:6px 0 10px">PhoneExport checks both devices first, makes a safety backup of the receiving device, and only then moves anything.</p>${checkHtml}</div>
    <p class="muted small" style="margin-top:12px">Tip: between two iPhones, WhatsApp can also move chats by itself over Wi-Fi (WhatsApp › Settings › Chats › Transfer Chats).</p>`;
}
async function runXferCheck() {
  const X = state.xfer; const key = xferKey(X); X.checking = true; X.check = null; renderTransfer();
  let check;
  try { check = await post("/api/transfer/check", { source: X.from, target: X.to, mode: X.mode, app: X.mode === "app" ? X.app : null }); }
  catch (e) { check = { ok: false, checks: [{ level: "error", text: e.message }] }; }
  X.checking = false;
  if (xferKey(X) === key) { X.check = check; X.checkKey = key; }  // the selection changed while checking: that answer is stale
  if (state.page === "transfer") renderTransfer();
}
function confirmXfer() {
  const X = state.xfer; const c = X.check; const t = c.target; const s = c.source;
  const everything = X.mode === "everything"; const lbl = (c.app && c.app.name) || xferLabel(X);
  showModal(`<div class="row" style="gap:12px;flex-wrap:nowrap">${icon("warning", 42)}<h2 style="margin:0">${everything ? `Replace everything on ${esc(t.name)}?` : `Move ${esc(lbl)} to ${esc(t.name)}?`}</h2></div>
    <p>${everything ? `All data on <b>${esc(t.name)}</b> is replaced by the data from <b>${esc(s.name)}</b>.` : `What ${esc(lbl)} has on <b>${esc(t.name)}</b> is replaced by what it has on <b>${esc(s.name)}</b>. Everything else on ${esc(t.name)} stays as it is.`}
      A safety backup of ${esc(t.name)} is made first. ${esc(t.name)} restarts at the end.</p>
    <form id="xform">${everything && s.encrypted ? `<label class="small muted">Backup password of ${esc(s.name)}</label><input type="password" id="xpw" autocomplete="off">` : ""}
      <label class="small muted">Type <b>${esc(t.name)}</b> to confirm</label><input id="xname" autocomplete="off" placeholder="${esc(t.name)}">
      <div class="row"><span class="spacer"></span><button type="button" class="btn" data-close>Cancel</button><button class="btn primary" id="xgo" disabled>Start transfer</button></div></form>`);
  const name = $("#xname"), go = $("#xgo");
  name.oninput = () => { go.disabled = name.value.trim().toLowerCase() !== t.name.trim().toLowerCase(); };
  $("#xform").onsubmit = async (ev) => {
    ev.preventDefault();
    const pw = $("#xpw") ? $("#xpw").value : null;
    hideModal();
    if (X.check !== c || X.checkKey !== xferKey(X)) { toast("The devices changed. Check both devices again."); renderTransfer(); return; }
    // exactly what was checked and confirmed, not whatever is selected by now
    try { watchJob(await post("/api/transfer/start", { source: s.udid, target: t.udid, mode: X.mode, app: X.mode === "app" ? (c.app || {}).bundle : null, confirm: name.value, password: pw })); renderTransfer(); }
    catch (e) { if (e.data && e.data.needs_pro) { showPro(e.data); return; } showModal(`<h2 style="margin-top:0">The transfer did not start</h2><p>${esc(e.message)}</p><div class="row"><span class="spacer"></span><button class="btn primary" data-close>Close</button></div>`); }
  };
}

/* ---- converter ---- */
async function renderConvert() {
  const C = state.conv; const I = C.info;
  const running = [...state.jobs.values()].some((j) => j.kind === "convert" && j.status === "running");
  main.innerHTML = pageHead("convert", "Converter", "Turn iPhone photos (HEIC) and videos (HEVC) into JPEG and MP4 that every computer and phone opens. Originals are never changed.") +
    `<div class="card drop">${icon("convert", 54)}<div><b>Choose what to convert</b><div class="muted small">Photos, videos, or a whole folder (for example one you copied from the Photos page). You can also drag them onto this window.</div>
      <div class="row" style="margin-top:10px"><button class="btn primary" data-action="conv-files">Choose photos or videos…</button><button class="btn" data-action="conv-folder">Choose a folder…</button>${C.paths.length ? '<button class="btn link" data-action="conv-clear">Clear</button>' : ""}</div></div></div>` +
    (I ? `<div class="grid2" style="margin-top:14px"><div class="card"><b>${I.total} file${I.total === 1 ? "" : "s"}</b> <span class="muted small">· ${I.photos} photos · ${I.videos} videos</span>
        <div class="conv-list">${I.files.slice(0, 200).map((f) => `<div class="row small" style="flex-wrap:nowrap">${icon(f.kind === "video" ? "voicememos" : "photos", 18)}<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</span><span class="spacer"></span><span class="muted">${fmtBytes(f.size)}</span></div>`).join("")}${I.total > 200 ? `<div class="muted small">…and ${I.total - 200} more</div>` : ""}</div></div>
      <div class="card"><b>Settings</b>
        <div class="small muted" style="margin-top:10px">Photos become</div><div class="seg">${[["jpeg", "JPEG"], ["png", "PNG"]].map(([k, l]) => `<button data-action="conv-photo" data-v="${k}" class="${C.photo === k ? "on" : ""}">${l}</button>`).join("")}</div>
        <div class="small muted" style="margin-top:10px">Videos become MP4 (H.264)</div><div class="seg">${[["720p", "720p"], ["1080p", "1080p"], ["4k", "4K"]].map(([k, l]) => `<button data-action="conv-video" data-v="${k}" class="${C.video === k ? "on" : ""}">${l}</button>`).join("")}</div>
        <div class="small muted" style="margin-top:10px">Save</div>
        <label class="toggle"><input type="checkbox" data-copt="nextTo" ${C.nextTo ? "checked" : ""}> Next to the originals</label>
        ${C.nextTo ? "" : `<div class="small" style="margin-top:4px">In ${C.dest ? pathHtml(C.dest) : "<b>Pictures › PhoneExport Converted</b>"} <button class="btn link small" data-action="conv-dest">Change…</button></div>`}
        <div class="row" style="margin-top:14px"><span class="spacer"></span><button class="btn primary" data-action="conv-go" ${I.total && !running ? "" : "disabled"}>${running ? '<span class="spin"></span> Converting…' : `Convert ${I.total} file${I.total === 1 ? "" : "s"}`}</button></div></div></div>` : "");
}
// files dropped on the window (the Mac app passes their real paths); they go to the Converter
window.phDropped = async (paths) => {
  if (state.page !== "convert") go("convert");
  try { await addConvertPaths(paths); if (state.conv.info && !state.conv.info.total) toast("PhoneExport converts photos and videos; those files aren't either."); }
  catch (e) { toast(e.message); }
};
async function addConvertPaths(paths) {
  const C = state.conv; C.paths = [...new Set([...C.paths, ...paths])];
  C.info = await post("/api/convert/describe", { paths: C.paths }); renderConvert();
}

async function renderAppChats() {
  const D = state.data; const V = D.appView;
  if (!V.chats) {
    $("#dtab").innerHTML = loading(`Looking for ${V.app} messages…`);
    try { V.chats = (await api(`/api/data/${D.session}/chatapps/${encodeURIComponent(V.app)}/chats`)).chats; } catch (e) { $("#dtab").innerHTML = errorBox(e.message, "go-data"); return; }
    if (isDataPage() && D.tab === "chatapps") renderAppChats();
    return;
  }
  const exporting = [...state.jobs.values()].some((j) => j.kind === "export-data" && j.status === "running");
  $("#dtab").innerHTML = `<div class="row" style="margin-bottom:10px">${icon("chatapps", 30)}<b>${esc(V.app)}</b><span class="muted small">${V.chats.length} conversations · read automatically, so names may be missing</span>
      <span class="spacer"></span><label class="toggle"><input type="checkbox" data-vopt="makePdf" ${V.makePdf ? "checked" : ""}> Also make PDFs</label>
      <button class="btn small primary" data-action="chatapp-export" ${V.chats.length && !exporting ? "" : "disabled"}>Export all</button><button class="btn small" data-action="chatapp-back">‹ All apps</button></div>` +
    (!V.chats.length ? `<div class="card muted">PhoneExport could not find readable messages in ${esc(V.app)}'s data. Use “Save raw data” to keep the files.</div>` :
    `<div class="msgs"><div class="chatlist">${V.chats.map((c) => `<div class="chat${c.key === V.key ? " on" : ""}" data-appchat="${esc(c.key)}"><div><div class="t">${esc(c.title)}</div><div class="m">${c.count} message${c.count === 1 ? "" : "s"} · ${esc(fmtDate(c.last, false))}</div></div></div>`).join("")}</div>
      <div class="convo" id="convo">${V.key ? (V.msgs ? appConvoHtml(V.msgs) : loading("Loading…")) : '<p class="muted">Choose a conversation.</p>'}</div></div>`);
  const c = $("#convo"); if (c) c.scrollTop = c.scrollHeight;
}
function appConvoHtml(msgs) {
  let lastDay = null, out = "";
  for (const m of msgs) {
    const t = m.time ? new Date(m.time) : null;
    const day = t ? t.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" }) : "Unknown date";
    if (day !== lastDay) { out += `<div class="day">${esc(day)}</div>`; lastDay = day; }
    out += `<div class="bub${m.from_me ? " me" : ""}"><div>${!m.from_me && m.sender && m.sender !== "Them" ? `<span class="who">${esc(m.sender)}</span>` : ""}${esc(m.text)}<span class="tm">${t ? esc(t.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })) : ""}</span></div></div>`;
  }
  return out || '<p class="muted">No messages.</p>';
}

/* ---- music & books on the phone ---- */
async function renderMedia() {
  if (state.about === undefined) { state.about = null; api("/api/about").then((a) => { state.about = a; if (state.page === "media") renderMedia(); }).catch(() => {}); }
  const blocked = needDevice("media");
  if (blocked) { main.innerHTML = blocked; return; }
  const d = device(); const M = state.media;
  if (M.for !== d.udid) Object.assign(M, { music: null, books: null, sel: new Set(), for: d.udid, error: null });
  const tab = M.tab; const key = tab === "music" ? "music" : "books";
  const tabs = `<div class="seg" style="margin-bottom:12px">${[["music", "Music"], ["books", "Books"]].map(([k, l]) => `<button data-action="media-tab" data-tab="${k}" class="${tab === k ? "on" : ""}">${l}${M[k] ? ` ${M[k].length}` : ""}</button>`).join("")}</div>`;
  if (!M[key]) {
    main.innerHTML = pageHead("media", "Music & Books", `Copy songs and books from the iPhone to this ${PC}.`) + tabs + (M.error ? errorBox(M.error, "media-reload") : loading("Reading the library…"));
    if (M.error) return;
    try { M[key] = (await api(`/api/devices/${encodeURIComponent(d.udid)}/${key}`)).items; } catch (e) { M.error = e.message; }
    if (state.page === "media") renderMedia();
    return;
  }
  const items = M[key]; const n = [...M.sel].filter((id) => items.some((i) => i.id === id)).length;
  const running = [...state.jobs.values()].some((j) => j.kind === "media" && j.status === "running");
  const rows = tab === "music"
    ? items.map((i) => `<tr><td style="width:30px"><input type="checkbox" data-msel="${esc(i.id)}" ${M.sel.has(i.id) ? "checked" : ""}></td><td><b>${esc(i.title)}</b><div class="muted small">${esc(i.artist)}</div></td><td>${esc(i.album)}</td><td class="num">${fmtBytes(i.size)}</td></tr>`).join("")
    : items.map((i) => `<tr><td style="width:30px"><input type="checkbox" data-msel="${esc(i.id)}" ${M.sel.has(i.id) ? "checked" : ""}></td><td><b>${esc(i.title)}</b><div class="muted small">${esc(i.author)}</div></td><td><span class="badge">${esc(i.kind.toUpperCase())}</span></td></tr>`).join("");
  main.innerHTML = pageHead("media", "Music & Books", `Copy songs and books from the iPhone to this ${PC}.`) + tabs +
    `<div class="toolbar"><button class="btn small" data-action="media-all">Select all</button>${n ? '<button class="btn small" data-action="media-none">Clear</button>' : ""}
      ${destLine(M.dest || (state.about ? `${state.about.data_export}${ON_MAC ? "/" : "\\"}${tab === "music" ? "Music" : "Books"}` : "Documents"), "media-dest")}<span class="spacer"></span>
      <button class="btn primary" data-action="media-copy" ${n && !running ? "" : "disabled"}>${running ? '<span class="spin"></span> Copying…' : n ? `Copy ${n} to ${PC}` : "Select items to copy"}</button></div>` +
    (items.length ? `<table class="list"><tr><th></th><th>${tab === "music" ? "Song" : "Book"}</th><th>${tab === "music" ? "Album" : "Type"}</th>${tab === "music" ? '<th class="num">Size</th>' : ""}</tr>${rows}</table>`
      : `<div class="card muted">No ${tab === "music" ? "songs" : "books"} stored on this iPhone.${tab === "music" ? " Songs from Apple Music downloads are protected and only play in the Music app." : ""}</div>`) +
    (tab === "music" ? '<p class="muted small" style="margin-top:10px">Songs you bought or added yourself play anywhere. Apple Music downloads are copy-protected by Apple.</p>' : "");
}
function loadStorage(udid) {
  // The iPhone needs up to a minute to measure every app, so keep one request per phone and reuse it for 2 minutes.
  const c = state.storage;
  if (c && c.udid === udid && (c.pending || Date.now() - c.at < 120000)) return c.promise;
  const promise = api(`/api/devices/${encodeURIComponent(udid)}/storage`);
  state.storage = { udid, promise, pending: true, at: Date.now() };
  promise.then(() => { if (state.storage && state.storage.promise === promise) { state.storage.pending = false; state.storage.at = Date.now(); } },
               () => { if (state.storage && state.storage.promise === promise) state.storage = null; });
  return promise;
}
async function renderStorageBar() {
  const d = device(); const box = $("#storagebar"); if (!box || !d) return;
  try {
    const r = await loadStorage(d.udid);
    if (box !== $("#storagebar")) return;  // the page was redrawn meanwhile; the new render shows it
    const total = r.total_gb || 1;
    box.innerHTML = `<div class="sbar">${r.categories.map((c) => `<i title="${esc(c.name)} ${c.gb} GB" style="width:${(100 * c.gb) / total}%;background:${c.color}"></i>`).join("")}</div>
      <div class="slegend">${r.categories.map((c) => `<span><i style="background:${c.color}"></i>${esc(c.name)} <b>${c.gb} GB</b></span>`).join("")}<span><i style="background:#e7ecf0"></i>Free <b>${r.free_gb} GB</b></span></div>
      <div class="muted small">${esc(r.note)}</div>`;
  } catch (_) { box.innerHTML = ""; }
}

/* ---------------- jobs ---------------- */
function watchJob(job) { state.jobs.set(job.id, job); renderJobs(); pollJobs(); }
let polling = false;
async function pollJobs() {
  if (polling) return; polling = true;
  try {
    while ([...state.jobs.values()].some((j) => j.status === "running")) {
      await new Promise((r) => setTimeout(r, 700));
      for (const j of [...state.jobs.values()].filter((x) => x.status === "running")) {
        try {
          const fresh = await api(`/api/jobs/${j.id}`);
          state.jobs.set(j.id, fresh);
          if (fresh.status !== "running") onJobFinished(fresh);
        } catch (_) { /* keep polling */ }
      }
      renderJobs();
    }
  } finally { polling = false; }
}
/* When another backup is opened, close the one shown before, so its decrypted working copies don't stay
   on disk until PhoneExport quits. The server refuses while an export still reads it; that's fine. */
function closeQuietly(kind, oldSession, newSession) {
  if (oldSession && oldSession !== newSession) post(`/api/${kind}/${oldSession}/close`).catch(() => {});
}
function sourceFailed(kind, message, needsPassword = false, usedPassword) {
  state.opening = state.opening || {}; state.sourceError = state.sourceError || {};
  state.opening[kind] = false;
  // a wrong password: forget it, but only if it is still the one in use (a slower job may report an older one)
  if (/password/i.test(message || "") && state.source && state.source.password === usedPassword) state.source.password = undefined;
  // the backup needs its password: every page shows "Enter password" instead of asking again by itself
  for (const k of needsPassword ? ["messages", "whatsapp", "data"] : [kind]) state.sourceError[k] = { message, needsPassword };
  if (KIND_OF[state.page] === kind || needsPassword) render();
}
/* did this finished open belong to the backup (and app) the pages show now? */
function openStillWanted(info) {
  if (!info || !state.source || info.path !== state.source.path) return false;
  return info.kind !== "whatsapp" || info.source === waWanted();
}
function onJobFinished(j) {
  if (j.kind === "pair") { state.jobs.delete(j.id); refreshDevices(); return; }
  if (j.kind === "backup") { state.info = null; if (["backups", "overview"].includes(state.page)) render(); autoOpenAfterBackup(j); }
  if (j.kind === "open") {
    state.jobs.delete(j.id);
    if (j.status === "done") {
      const page = pageForSource(j.result.source);
      const slot = state.chat[page];
      const info = (state.openJobs || {})[j.id];
      (state.opening || {})[page] = false;
      if (info && !openStillWanted(info)) { closeQuietly("messages", j.result.session, null); render(); return; }  // the user moved on to another backup
      closeQuietly("messages", slot.session, j.result.session);  // the backup opened before: free its working copies
      Object.assign(slot, { session: j.result.session, source: j.result.source, label: j.result.label, device: j.result.device, chats: j.result.chats, chatId: null, checked: new Set(), preview: null, query: "", autoOpened: false, exportIds: null, dest: slot.dest || j.result.default_dest });
      if (state.page === page) render();
    } else {
      const info = (state.openJobs || {})[j.id] || { kind: "messages" };
      if (j.status === "cancelled" || (!openStillWanted(info) && state.source && info.path)) { (state.opening || {})[info.kind] = false; if (j.status === "cancelled") (state.sourceError || (state.sourceError = {}))[info.kind] = { message: "Opening was stopped." }; render(); return; }
      sourceFailed(info.kind, j.error || "Couldn't open the backup.", false, info.password);
    }
    return;
  }
  if (j.kind === "open-data") {
    state.jobs.delete(j.id);
    if (j.status === "done") {
      const r = j.result;
      const info = (state.openJobs || {})[j.id];
      (state.opening || {}).data = false;
      if (info && !openStillWanted(info)) { closeQuietly("data", r.session, null); render(); return; }  // the user moved on to another backup
      closeQuietly("data", state.data.session, r.session);
      state.data = Object.assign(newDataSlot(), { session: r.session, device: r.device, ios: r.ios, backupDate: r.backup_date, counts: r.counts, labels: r.labels, dest: state.data.dest || r.default_dest, tab: state.data.tab });
      if (isDataPage()) render();
    } else {
      const info = (state.openJobs || {})[j.id] || { kind: "data" };
      if (j.status === "cancelled" || (!openStillWanted(info) && state.source && info.path)) { (state.opening || {}).data = false; if (j.status === "cancelled") (state.sourceError || (state.sourceError = {})).data = { message: "Opening was stopped." }; render(); return; }
      sourceFailed("data", j.error || "Couldn't open the backup.", false, info.password);
    }
    return;
  }
  if (j.kind === "export-data" && isDataPage()) renderData();
  if (j.kind === "photos" && state.page === "photos") renderPhotos();
  if (j.kind === "transfer") { refreshDevices(); if (state.page === "transfer") renderTransfer(); }
  if (j.kind === "convert" && state.page === "convert") renderConvert();
  if (j.kind === "messages" && isChatPage()) render();
}
function renderJobs() {
  const box = $("#jobs");
  for (const j of state.jobs.values()) {  // finished cards close by themselves after a while (failures stay)
    if (j.status === "done" && !j.doneAt && !["backup", "transfer"].includes(j.kind) && !(j.result && j.result.failed && j.result.failed.length)) {  // those stay: their result matters
      j.doneAt = Date.now();
      const later = () => setTimeout(() => {
        const x = state.jobs.get(j.id); if (!x || x.status !== "done") return;
        if (box.matches(":hover") || document.hidden) { later(); return; }  // being read, or the window is away: wait
        state.jobs.delete(j.id); renderJobs();
      }, 15000);
      later();
    }
  }
  box.innerHTML = [...state.jobs.values()].map((j) => {
    const pct = j.progress == null ? null : Math.round(j.progress);
    const detail = j.status === "failed" ? j.error : j.status === "done" ? doneText(j) : j.detail || "Working…";
    const bar = j.status === "running" ? `<div class="bar"><i style="width:${pct == null ? 100 : pct}%;${pct == null ? "opacity:.35" : ""}"></i></div>` : "";
    const acts = j.status === "running"
      ? (j.kind === "pair" ? "" : j.cancellable === false ? '<span class="muted small">Can\'t be stopped now: keep both devices connected.</span>'
        : `<button class="btn small" data-job-cancel="${j.id}">Stop</button>`)
      : `${j.result && j.result.folder ? `<button class="btn small primary" data-action="reveal" data-path="${esc(j.result.folder)}">Show in ${FILES}</button>` : ""}<button class="btn small" data-job-dismiss="${j.id}">Close</button>`;
    const jic = { backup: "backups", photos: "photos", messages: "messages", "export-data": "export", pair: "trust", open: "lock", "open-data": "data", file: "files", transfer: "transfer", convert: "convert", media: "media" }[j.kind] || "overview";
    return `<div class="job ${esc(j.status)}"><div class="row">${icon(jic, 28)}<span class="jt">${esc(j.title)}</span><span class="spacer"></span>${pct != null && j.status === "running" ? `<span class="muted small">${pct}%</span>` : ""}</div>
      <div class="jd">${esc(detail)}</div>${bar}<div class="row" style="margin-top:8px">${acts}</div></div>`;
  }).join("");
}
function doneText(j) {
  const r = j.result || {};
  if (j.kind === "backup" && r.sample) return `Data-only backup finished: kept ${r.kept_gb} GB (${r.kept_files} files), skipped ${r.skipped_files} files.`;
  if (j.kind === "backup") return `Backup finished${r.encrypted ? " (encrypted)" : ""}.`;
  if (j.kind === "photos") return `Copied ${r.count} item${r.count === 1 ? "" : "s"}${r.converted ? `, ${r.converted} saved as JPEG` : ""}.`;
  if (j.kind === "media") return `Copied ${r.count} item${r.count === 1 ? "" : "s"}.${r.failed && r.failed.length ? ` ${r.failed.length} could not be copied (${r.failed[0].name}: ${r.failed[0].reason})` : ""}`;
  if (j.kind === "export-data" && r.chats != null) return `Exported ${r.chats} conversation${r.chats === 1 ? "" : "s"} (${r.messages} messages).`;
  if (j.kind === "export-data") return r.files != null ? `Saved ${r.files} files.` : `Exported ${r.sections} section${r.sections === 1 ? "" : "s"}.`;
  if (j.kind === "file") return "Saved.";
  if (j.kind === "transfer") return `Done. ${r.next || ""}`;
  if (j.kind === "convert") return `Converted ${r.converted}${r.skipped ? `, ${r.skipped} already in that format` : ""}${r.failed && r.failed.length ? `, ${r.failed.length} could not be converted (${r.failed[0].name}: ${r.failed[0].reason})` : ""}.`;
  if (j.kind === "messages" && r.pdfs) return `Exported ${r.chats} conversation${r.chats === 1 ? "" : "s"} with ${r.pdfs} PDF${r.pdfs === 1 ? "" : "s"}${r.pdf_failed ? ` (${r.pdf_failed} PDF failed)` : ""}.`;
  if (j.kind === "messages") return `Exported ${r.chats} conversation${r.chats === 1 ? "" : "s"} (${r.messages} messages)${r.missing_attachments ? `. ${r.missing_attachments} attachment(s) were not in the backup` : ""}.`;
  return "Done.";
}

/* ---------------- PhoneExport Pro ---------------- */
const PRO_ADDS = ["Save Messages and WhatsApp chats, with photos and PDFs", "Save contacts, calls, notes, voicemail and calendar",
  "Phone-to-phone transfer", "The photo and video converter", "Copy music, books and files from apps"];
async function refreshLicence() {
  try { state.licence = await api("/api/licence"); } catch (_) { return; }
  const L = state.licence, b = $("#pro-badge");
  b.hidden = false;
  b.className = "pro-badge" + (L.licensed ? " on" : L.beta ? " beta" : "");
  b.textContent = L.licensed ? "PhoneExport Pro ✓" : L.beta ? "Beta: everything is free" : `Free version · Get Pro`;
}
function showPro(info) {
  const L = { ...(state.licence || {}), ...(info || {}) };
  const why = info && info.error ? `<p class="pro-why">${esc(info.error)}</p>` : "";
  const buy = L.shop_open ? `<button class="btn primary" data-action="pro-buy">Get Pro · ${esc(L.price)} once</button>`
    : `<span class="muted small">The shop opens when the beta ends.</span>`;
  showModal(`<div class="row" style="gap:12px;flex-wrap:nowrap">${icon("trust", 42)}<h2 style="margin:0">PhoneExport Pro</h2></div>${why}
    <p>One payment of <b>${esc(L.price || "")}</b>, yours to keep. No subscription. All your own iPhones and iPads.</p>
    <ul class="small">${PRO_ADDS.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
    <p class="muted small">Backups, photos, the check-up and looking through your chats stay free.</p>
    <div class="row" style="margin-top:14px">${buy}<span class="spacer"></span><button class="btn" data-action="pro-key">I have a key</button></div>`);
}
function showProKey() {
  showModal(`<h2 style="margin-top:0">Enter your Pro key</h2>
    <p class="muted small">It's in the email from the shop. PhoneExport checks it once over the internet; after that Pro works offline.</p>
    <form id="keyform"><input id="prokey" class="search" style="width:100%" placeholder="Your key" autocomplete="off" spellcheck="false">
    <div class="row" style="margin-top:12px"><span class="spacer"></span><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Activate</button></div></form>`);
  $("#keyform").onsubmit = async (ev) => {
    ev.preventDefault();
    const btn = $("#keyform .btn.primary"); btn.disabled = true; btn.textContent = "Checking…";
    try { await post("/api/licence/activate", { key: $("#prokey").value }); hideModal(); await refreshLicence(); toast("PhoneExport Pro is on. Thank you!"); }
    catch (err) { btn.disabled = false; btn.textContent = "Activate"; toast(err.message); }
  };
}
function showProInfo() {
  const L = state.licence || {};
  if (!L.licensed) return showPro();
  showModal(`<div class="row" style="gap:12px;flex-wrap:nowrap">${icon("trust", 42)}<h2 style="margin:0">PhoneExport Pro</h2></div>
    <p>Pro is on for this computer${L.since ? ` since ${esc(fmtDate(L.since))}` : ""}. Key ${esc(L.key_hint)}.</p>
    <p class="muted small">Moving to another computer? Remove the key here first, then enter it there.</p>
    <div class="row" style="margin-top:14px"><button class="btn danger" data-action="pro-remove">Remove key on this computer</button><span class="spacer"></span><button class="btn primary" data-close>Close</button></div>`);
}

/* ---------------- help ---------------- */
async function showHelp() {
  let a = {}; try { a = await api("/api/about"); } catch (_) { /* show what we can */ }
  showModal(`<h2 style="margin-top:0">PhoneExport ${esc(a.version || "")}</h2>
    <p class="muted small">Everything stays on this ${PC}: PhoneExport talks to your iPhone directly. The only thing it ever sends online is a Pro key, once, to check it.</p>
    <ul class="small"><li>Connect an iPhone or iPad with a cable the first time and tap <b>Trust</b>. With <b>Connect over Wi-Fi</b> on, it works without the cable afterwards.</li>
    <li>Messages, WhatsApp, Contacts and Your data are read from a backup: use <b>Read from iPhone</b> on those pages.</li>
    <li>Something not working? The log file helps find out why.</li></ul>
    <div class="row" style="margin-top:12px">${a.log ? `<button class="btn" data-action="reveal" data-path="${esc(a.log)}">Show the log file in ${FILES}</button>` : ""}<span class="spacer"></span><button class="btn primary" data-close>Close</button></div>`);
}

/* ---------------- toast ---------------- */
function toast(text) {
  const t = document.createElement("div"); t.className = "toast"; t.textContent = text; document.body.appendChild(t);
  setTimeout(() => t.classList.add("gone"), 5000); setTimeout(() => t.remove(), 5600);
}

/* ---------------- modal ---------------- */
let modalReturnFocus = null;
function showModal(html) {
  const m = $("#modal");
  if (m.hidden) modalReturnFocus = document.activeElement;
  m.innerHTML = `<div class="card" role="dialog" aria-modal="true"><button class="modal-x" data-close title="Close (Esc)" aria-label="Close">×</button>${html}</div>`;
  m.hidden = false;
  const f = $("input:not([type=hidden])", m) || $(".card .btn.primary:not(.danger)", m) || $(".card [data-close]:not(.modal-x)", m) || $(".modal-x", m);
  if (f) f.focus();
}
function hideModal() {
  const m = $("#modal"); m.hidden = true; m.innerHTML = "";
  if (modalReturnFocus && document.contains(modalReturnFocus)) modalReturnFocus.focus();
  modalReturnFocus = null;
}
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal" || e.target.closest("[data-close]")) hideModal(); });
document.addEventListener("keydown", (e) => {
  const m = $("#modal");
  if (e.key === "Escape" && !m.hidden) { hideModal(); return; }  // Esc = Cancel, as on the Mac
  if (e.key === "Tab" && !m.hidden) {  // keep Tab inside the open dialog
    const f = [...m.querySelectorAll("button, input, select, textarea, a[href], [tabindex]")].filter((x) => !x.disabled && x.offsetParent !== null);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    else if (!m.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    return;
  }
  // the sidebar and photo tiles work with Enter / Space too
  if ((e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches("#nav a[data-page], .tile")) { e.preventDefault(); e.target.click(); }
});

async function openBackup(path, source, password) {
  const kind = pageForSource(source);
  try {
    const job = await post("/api/messages/open", password == null ? { path, source } : { path, source, password });
    state.openJobs = state.openJobs || {}; state.openJobs[job.id] = { kind, path, source, password };  // to check its result still applies
    watchJob(job);
  } catch (e) {
    if (e.data && e.data.needs_password) { sourceFailed(kind, e.message, true, password); askSourcePassword(kind, e.message); }
    else sourceFailed(kind, e.message, false, password);
  }
}

/* ---------------- events ---------------- */
function go(page) { state.page = page; main.scrollTop = 0; render(); }
$("#nav").addEventListener("click", (e) => { const a = e.target.closest("a[data-page]"); if (a) go(a.dataset.page); });

document.addEventListener("click", async (e) => {
  const goto = e.target.closest("[data-go]");
  if (goto) { go(goto.dataset.go); return; }
  const cancel = e.target.closest("[data-job-cancel]");
  if (cancel) {
    const jid = cancel.dataset.jobCancel, job = state.jobs.get(jid);
    if (job && job.kind === "backup") {
      showModal(`<h2 style="margin-top:0">Stop this backup?</h2><p>If it's the first backup of this iPhone here, the unfinished copy is removed. An earlier backup stays as it was. Nothing on the iPhone changes.</p>
        <div class="row"><span class="spacer"></span><button class="btn" data-close>Keep going</button><button class="btn primary danger" data-action="job-stop" data-job="${esc(jid)}">Stop backup</button></div>`);
      return;
    }
    try { await post(`/api/jobs/${jid}/cancel`); } catch (err) { toast(err.message); } return;
  }
  const dismiss = e.target.closest("[data-job-dismiss]");
  if (dismiss) { state.jobs.delete(dismiss.dataset.jobDismiss); renderJobs(); return; }
  const f = e.target.closest("[data-filter]");
  if (f) { state.photoFilter = f.dataset.filter; state.shown = 600; renderPhotos(); return; }
  const t = e.target.closest(".tile");
  if (t) { toggleTile(t, e.shiftKey); return; }
  const dtab = e.target.closest("[data-dtab]");
  if (dtab) { state.data.tab = dtab.dataset.dtab; state.data.query = ""; renderData(); return; }
  const note = e.target.closest("[data-note]");
  if (note) { const id = Number(note.dataset.note); state.data.open.has(id) ? state.data.open.delete(id) : state.data.open.add(id); renderData(); return; }
  const appchat = e.target.closest("[data-appchat]");
  if (appchat) { const V = state.data.appView; V.key = appchat.dataset.appchat; V.msgs = null; renderAppChats(); try { V.msgs = (await api(`/api/data/${state.data.session}/chatapps/${encodeURIComponent(V.app)}/messages?key=${encodeURIComponent(V.key)}`)).messages; } catch (err) { V.msgs = []; } renderAppChats(); return; }
  const msel = e.target.closest("[data-msel]");
  if (msel) { const id = msel.dataset.msel; msel.checked ? state.media.sel.add(id) : state.media.sel.delete(id); renderMedia(); return; }
  const chk = e.target.closest("[data-check]");
  if (chk) { const id = Number(chk.dataset.check); chk.checked ? chatSlot().checked.add(id) : chatSlot().checked.delete(id); render(); return; }
  const chat = e.target.closest("[data-chat]");
  if (chat && !e.target.closest("[data-check]")) { openChat(Number(chat.dataset.chat)); return; }
  const im = e.target.closest("img.att-img");
  if (im) { showModal(`<div class="photo-view"><img src="${esc(im.dataset.big)}" alt="${esc(im.dataset.name || "")}"><div class="row" style="margin-top:10px"><span class="muted small">${esc(im.dataset.name || "")}</span><span class="spacer"></span><button class="btn primary" data-close>Close</button></div></div>`); return; }
  const sc = e.target.closest("[data-short]");
  if (sc) { if (sc.dataset.tab) state.data.tab = sc.dataset.tab; go(sc.dataset.short); return; }
  const btn = e.target.closest("[data-action]");
  if (!btn || btn.disabled) return;
  const d = device();
  const act = btn.dataset.action;
  try {
    if (act === "pair") { watchJob(await post(`/api/devices/${encodeURIComponent(d.udid)}/pair`)); render(); }
    else if (act === "retry") { state.infoError = state.photosError = state.appsError = null; await refreshDevices(); render(); }
    else if (act === "refresh-info") { state.info = null; state.storage = null; renderOverview(); }
    else if (act === "backup") { await startBackup(false); }
    else if (act === "job-stop") { hideModal(); try { await post(`/api/jobs/${btn.dataset.job}/cancel`); } catch (err) { toast(err.message); } }
    else if (act === "help") { await showHelp(); }
    else if (act === "devices") { showDevices(); }
    else if (act === "devices-show") { hideModal(); switchDevice(btn.dataset.udid); }
    else if (act === "devices-refresh") { await refreshDevices(); showDevices(); }
    else if (act === "wifi-toggle") {
      const want = !state.wifi[d.udid];
      if (!want && onWifi(d)) {
        showModal(`<h2 style="margin-top:0">Turn off Wi-Fi connection?</h2><p>${esc(d.name)} is connected over Wi-Fi right now. It disconnects from PhoneExport until you plug in the cable.</p>
          <div class="row"><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-action="wifi-off-confirmed">Turn off</button></div>`);
        return;
      }
      await setWifi(d, want);
    }
    else if (act === "wifi-off-confirmed") { hideModal(); await setWifi(d, false); }
    else if (act === "read-from-phone") {
      state.autoOpen = { page: btn.dataset.page, udid: d.udid };
      let check = null; try { check = await api(`/api/devices/${encodeURIComponent(d.udid)}/backup-check`); } catch (_) { /* decide in the dialog */ }
      const fits = !check || check.ok;
      showModal(`<h2 style="margin-top:0">Read the iPhone's data</h2>
        <p class="muted">iOS hands out messages, chats, contacts and notes only inside a backup. The iPhone sends everything either way, so both choices take about as long; they differ in what stays on this ${PC}.</p>
        <label class="choice"><input type="radio" name="rmode" value="data" ${fits ? "" : "checked"}><div><b>Data only</b> <span class="badge">Small</span>
          <div class="muted small">Messages, WhatsApp, contacts, calls, notes, calendar, Safari and other apps' data, plus a few photos: about 1–3 GB. It can't restore a phone.</div></div></label>
        <label class="choice"><input type="radio" name="rmode" value="full" ${fits ? "checked" : ""}><div><b>Full backup</b>
          <div class="muted small">Everything, so this iPhone can be restored from it later.${check ? ` Needs ${check.exact ? "about" : "up to"} ${check.needed_gb} GB; ${check.location.free_gb} GB free on ${esc(check.location.name)}.` : ""}${fits ? "" : " <b>Not enough space here.</b>"}</div></div></label>
        <div class="row" style="margin-top:16px"><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-action="read-start">Start</button></div>`);
    }
    else if (act === "read-start") {
      const mode = ($("input[name=rmode]:checked", $("#modal")) || {}).value;
      hideModal();
      if (mode === "data") watchJob(await post(`/api/devices/${encodeURIComponent(d.udid)}/sample-backup`));
      else await startBackup(false);
      render();
    }
    else if (act === "backup-force") { hideModal(); await startBackup(true); }
    else if (act === "delete-backup-ask") {
      const b = (state.backups.backups || []).find((x) => x.path === btn.dataset.path);
      if (!b) return;
      showModal(`<div class="row" style="gap:12px;flex-wrap:nowrap">${icon("warning", 42)}<h2 style="margin:0">Delete this backup?</h2></div>
        <p><b>${esc(b.name)}</b> · ${esc(fmtDate(b.date))}${b.size_bytes != null ? ` · ${esc(fmtSize(b.size_bytes))}` : ""}${b.sample ? " · data only" : ""}</p>
        <ul class="small"><li>It moves to the <b>${BIN}</b>, so you can put it back until you empty the ${BIN}.</li>
        <li>The space comes back when you empty the ${BIN}.</li>
        ${b.complete && !b.sample ? "<li>Without it, this iPhone can't be restored from this backup. Nothing on the iPhone itself changes.</li>" : "<li>Nothing on the iPhone changes.</li>"}
        ${b.source === "finder" ? `<li>${APPLE_APP} will no longer list it either.</li>` : ""}</ul>
        <div class="row" style="margin-top:16px"><span class="spacer"></span><button class="btn" data-close>Cancel</button>
        <button class="btn primary danger" data-action="delete-backup" data-path="${esc(b.path)}">Move to ${BIN}</button></div>`);
    }
    else if (act === "delete-backup") {
      const r = await post("/api/backups/delete", { path: btn.dataset.path });
      const gone = new Set(r.closed || []);  // views of the deleted backup were closed
      if (gone.has(state.data.session)) state.data = newDataSlot();
      for (const k of Object.keys(state.chat)) if (gone.has(state.chat[k].session)) state.chat[k] = newChatSlot();
      hideModal(); toast(`Moved the backup of ${r.name || "the iPhone"} to the ${BIN}. Empty the ${BIN} to get the space back.`);
      renderBackups();
    }
    else if (act === "sample-ask") {
      showModal(`<div class="row" style="gap:12px;flex-wrap:nowrap">${icon("backups", 42)}<h2 style="margin:0">Data-only backup</h2></div>
        <p>Keeps <b>Messages, WhatsApp, contacts, calls, notes, calendar, Safari</b> and other apps' data, plus a few photos and attachments: about 1–3 GB on this ${PC}.</p>
        <ul class="small"><li>The iPhone still sends everything and PhoneExport keeps only the data, so it takes as long as a full backup: <b>hours</b> for a full phone. Keep it connected.</li>
        <li>Nothing on the iPhone is changed.</li>
        <li>It is for reading and exporting only. It <b>cannot restore</b> a phone, so keep making real backups when you can.</li></ul>
        <div class="row" style="margin-top:16px"><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-action="sample-start">Start data-only backup</button></div>`);
    }
    else if (act === "sample-start") {
      hideModal();
      watchJob(await post(`/api/devices/${encodeURIComponent(device().udid)}/sample-backup`));
      render();
    }
    else if (act === "choose-location") { await showLocationPicker(); }
    else if (act === "set-location") { await post("/api/backup-location", { path: btn.dataset.path || null }); hideModal(); render(); }
    else if (act === "pick-folder-location") { const r = await post("/api/choose-folder"); if (r.path) { await post("/api/backup-location", { path: r.path }); hideModal(); render(); } }
    else if (act === "reveal") { await post("/api/reveal", { path: btn.dataset.path }); }
    else if (act === "go-backups") go("backups");
    else if (act === "go-messages") go("messages");
    else if (act === "go-whatsapp") go("whatsapp");
    else if (act === "go-data") go("data");
    else if (act === "chatapp-read") { state.data.appView = { app: btn.dataset.app, chats: null, key: null, msgs: null, makePdf: false }; renderData(); }
    else if (act === "chatapp-back") { state.data.appView = null; renderData(); }
    else if (act === "chatapp-export") { const V = state.data.appView; watchJob(await post(`/api/data/${state.data.session}/chatapps/${encodeURIComponent(V.app)}/export`, { make_pdf: V.makePdf, dest: state.data.dest })); renderAppChats(); }
    else if (act === "media-tab") { state.media.tab = btn.dataset.tab; state.media.sel = new Set(); renderMedia(); }
    else if (act === "media-reload") { state.media.error = null; renderMedia(); }
    else if (act === "media-none") { state.media.sel.clear(); renderMedia(); }
    else if (act === "media-dest") { const r = await post("/api/choose-folder"); if (r.path) { state.media.dest = r.path; renderMedia(); } }
    else if (act === "media-all") { const M = state.media; (M[M.tab === "music" ? "music" : "books"] || []).forEach((i) => M.sel.add(i.id)); renderMedia(); }
    else if (act === "media-copy") { const M = state.media; const items = M[M.tab === "music" ? "music" : "books"]; watchJob(await post(`/api/devices/${encodeURIComponent(d.udid)}/media/copy`, { kind: M.tab === "music" ? "music" : "book", dest: M.dest || null, ids: items.filter((i) => M.sel.has(i.id)).map((i) => i.id) })); renderMedia(); }
    else if (act === "xfer-tile") {
      const X = state.xfer; const tl = XFER_TILES.find((x) => x.k === btn.dataset.tile) || XFER_TILES[0];
      X.tile = tl.k; X.mode = tl.mode; X.check = null;
      if (tl.mode === "app") { if (tl.bundle) X.app = tl.bundle; else { X.app = null; pickOtherApp(X); } }
      renderTransfer();
    }
    else if (act === "app-move") {  // Apps › Move…: open Transfer with this app chosen
      const X = state.xfer; const bid = btn.dataset.bid; const tl = XFER_TILES.find((x) => x.bundle === bid);
      if (tl) { X.tile = tl.k; X.mode = tl.mode; if (tl.mode === "app") X.app = bid; }
      else { X.tile = "other"; X.mode = "app"; X.app = X.otherApp = bid; }
      X.from = state.udid; X.check = null; go("transfer");
    }
    else if (act === "xfer-apps-retry") { const X = state.xfer; X.appsFor = null; X.apps = null; X.appsError = null; renderTransfer(); }
    else if (act === "xfer-swap") { const X = state.xfer; [X.from, X.to] = [X.to, X.from]; X.check = null; renderTransfer(); }
    else if (act === "xfer-check") { await runXferCheck(); }
    else if (act === "xfer-start") { confirmXfer(); }
    else if (act === "conv-files") { const r = await post("/api/choose-files"); if (r.paths.length) await addConvertPaths(r.paths); }
    else if (act === "conv-folder") { const r = await post("/api/choose-folder"); if (r.path) await addConvertPaths([r.path]); }
    else if (act === "conv-clear") { Object.assign(state.conv, { paths: [], info: null }); renderConvert(); }
    else if (act === "conv-photo") { state.conv.photo = btn.dataset.v; renderConvert(); }
    else if (act === "conv-video") { state.conv.video = btn.dataset.v; renderConvert(); }
    else if (act === "conv-dest") { const r = await post("/api/choose-folder"); if (r.path) { state.conv.dest = r.path; renderConvert(); } }
    else if (act === "conv-go") { const C = state.conv; watchJob(await post("/api/convert", { paths: C.paths, next_to_originals: C.nextTo, dest: C.dest, photo_format: C.photo, video_preset: C.video })); renderConvert(); }
    else if (act === "source-change") { if (!state.backups) state.backups = await api("/api/backups"); showSourcePicker(); }
    else if (act === "source-use") { const b = ((state.backups || {}).backups || []).find((x) => x.path === btn.dataset.path); hideModal(); if (b) useSource(srcFrom(b), isDataPage() || isChatPage() ? null : "data"); }
    else if (act === "source-unlock") { askSourcePassword(KIND_OF[state.page]); }
    else if (act === "source-retry") { delete (state.sourceError || {})[KIND_OF[state.page]]; render(); }
    else if (act === "wa-switch") { const W = chatSlot("whatsapp"); W.wantSource = waWanted() === "whatsapp_business" ? "whatsapp" : "whatsapp_business"; (state.opening || {}).whatsapp = false; closeQuietly("messages", W.session, null); Object.assign(W, { session: null, chats: [], chatId: null, preview: null, checked: new Set(), autoOpened: false, exportIds: null }); delete (state.sourceError || {}).whatsapp; render(); }
    else if (act === "open-data") { const b = ((state.backups || {}).backups || []).find((x) => x.path === btn.dataset.path); if (b) useSource(srcFrom(b), "data"); }
    else if (act === "contacts-export") { watchJob(await post(`/api/data/${state.data.session}/export`, { kinds: ["contacts"], dest: state.data.dest, include_chats: false, make_pdf: false })); }
    else if (act === "pro-info") showProInfo();
    else if (act === "pro-key") showProKey();
    else if (act === "pro-buy") { await post("/api/licence/buy"); toast("The shop opened in your browser. Your key arrives by email."); }
    else if (act === "pro-remove") { await post("/api/licence/deactivate"); hideModal(); await refreshLicence(); toast("Removed the Pro key from this computer."); }
    else if (act === "get-apple-devices") { await post("/api/open-apple-devices"); toast("Opened Apple Devices in the Microsoft Store. Install it, then plug in the iPhone."); }
    else if (act === "contacts-to-mac") { const r = await post(`/api/data/${state.data.session}/contacts-to-mac`); toast(`Opened ${r.count} contacts in ${ON_MAC ? "the Contacts app" : "your contacts app"}. Confirm the import there.`); }
    else if (act === "close-data") { showSourcePicker(); }
    else if (act === "choose-data-dest") { const r = await post("/api/choose-folder"); if (r.path) { state.data.dest = r.path; if ($("#data-export")) { showDataExport(); if (isDataPage()) renderData(); } else renderData(); } }
    else if (act === "data-export-dialog") { showDataExport(); }
    else if (act === "export-data-all") { hideModal(); watchJob(await post(`/api/data/${state.data.session}/export`, { kinds: [], dest: state.data.dest, include_chats: state.data.includeChats, make_pdf: state.data.makePdf })); renderData(); }
    else if (act === "export-data-kind") { watchJob(await post(`/api/data/${state.data.session}/export`, { kinds: [btn.dataset.kind], dest: state.data.dest, include_chats: false, make_pdf: state.data.makePdf })); renderData(); }
    else if (act === "play") { const pl = $("#player"); if (pl) { pl.src = authUrl(`/api/data/${state.data.session}/audio/${btn.dataset.kind}/${btn.dataset.id}`); pl.play().catch(() => {}); } }
    else if (act === "file-root") { Object.assign(state.data.files, { domain: null, path: "", entries: null }); state.data.query = ""; renderData(); }
    else if (act === "file-domain") { Object.assign(state.data.files, { domain: btn.dataset.domain, path: "", entries: null }); state.data.query = ""; renderData(); }
    else if (act === "file-dir") { Object.assign(state.data.files, { path: btn.dataset.path, entries: null }); state.data.query = ""; renderData(); }
    else if (act === "file-save") {
      const r = await post(`/api/data/${state.data.session}/files/save`, { domain: state.data.files.domain, path: btn.dataset.path, dest: state.data.dest ? state.data.dest + "/Files" : null });
      savedToast("Saved from the backup", r.saved);
    }
    else if (act === "file-view") { await openViewer(state.data.files.domain, btn.dataset.path); }
    else if (act === "view-table") { await viewTable(btn.dataset.domain, btn.dataset.path, btn.dataset.table, Number(btn.dataset.offset)); }
    else if (act === "recover-src") { state.data.recoverSource = btn.dataset.src; state.data.query = ""; renderRecover(); }
    else if (act === "recover-save") { const r = await post(`/api/data/${state.data.session}/recover/${state.data.recoverSource}/save`, { path: state.data.dest }); savedToast(`Saved ${r.count} recovered items`, r.saved); }
    else if (act === "chatapp-save") { watchJob(await post(`/api/data/${state.data.session}/chatapps/save`, { app: btn.dataset.app, dest: state.data.dest })); }
    else if (act === "app-files") { await showAppFiles(btn.dataset.bid, btn.dataset.name, btn.dataset.path || "/Documents"); }
    else if (act === "app-file-save") { const r = await post(`/api/devices/${encodeURIComponent(d.udid)}/apps/${encodeURIComponent(btn.dataset.bid)}/files/save`, { path: btn.dataset.path }); savedToast("Saved from the app", r.saved); }
    else if (act === "select-all") { visiblePhotos().forEach((p) => state.selected.add(p.id)); renderPhotos(); }
    else if (act === "select-none") { state.selected.clear(); renderPhotos(); }
    else if (act === "more") { state.shown += 600; renderPhotos(); }
    else if (act === "reload-photos") { state.photos = null; state.photosError = null; renderPhotos(); }
    else if (act === "reload-apps") { state.apps = null; state.appsError = null; renderApps(); }
    else if (act === "choose-photo-dest") { const r = await post("/api/choose-folder"); if (r.path) { state.photoDest = r.path; renderPhotos(); } }
    else if (act === "choose-msg-dest") { const r = await post("/api/choose-folder"); if (r.path) { chatSlot().dest = r.path; if ($("#chat-export")) showChatExport(chatSlot().exportIds || []); else render(); } }
    else if (act === "chat-export") { showChatExport([...chatSlot().checked]); }
    else if (act === "export-one") { const M = chatSlot(); if (M.chatId != null) showChatExport([M.chatId]); }
    else if (act === "export-photos") {
      const job = await post(`/api/devices/${encodeURIComponent(d.udid)}/photos/export`, { ids: [...state.selected], dest: state.photoDest, convert_heic: state.opts.convertHeic, include_live: state.opts.includeLive });
      watchJob(job); renderPhotos();
    }
    else if (act === "open-chats") { const b = ((state.backups || {}).backups || []).find((x) => x.path === btn.dataset.path); const page = pageForSource(btn.dataset.source); if (btn.dataset.source === "whatsapp_business") chatSlot("whatsapp").wantSource = "whatsapp_business"; if (b) useSource(srcFrom(b), page); }
    else if (act === "close-backup") { showSourcePicker(); }
    else if (act === "export-messages") {
      const M = chatSlot(); const ids = M.exportIds || [...M.checked];
      hideModal(); M.exportIds = null;
      watchJob(await post(`/api/messages/${M.session}/export`, { chat_ids: ids, dest: M.dest, include_attachments: M.attachments, make_pdf: M.makePdf }));
      render();
    }
  } catch (err) {
    if (err.data && err.data.needs_pro) { showPro(err.data); return; }
    showModal(`<h2 style="margin-top:0">That didn't work</h2><p>${esc(err.message)}</p><div class="row"><span class="spacer"></span><button class="btn primary" data-close>Close</button></div>`);
  }
});
document.addEventListener("change", (e) => {
  const o = e.target.closest("[data-opt]"); if (o) state.opts[o.dataset.opt] = o.checked;
  const m = e.target.closest("[data-mopt]"); if (m && isChatPage()) chatSlot()[m.dataset.mopt] = m.checked;
  const xp = e.target.closest("[data-xpick]"); if (xp) { state.xfer[xp.dataset.xpick] = xp.value; state.xfer.check = null; renderTransfer(); }
  const xa = e.target.closest("[data-xapp]"); if (xa) { state.xfer.app = state.xfer.otherApp = xa.value; state.xfer.check = null; renderTransfer(); }
  const vopt = e.target.closest("[data-vopt]"); if (vopt && state.data.appView) state.data.appView[vopt.dataset.vopt] = vopt.checked;
  const copt = e.target.closest("[data-copt]"); if (copt) { state.conv[copt.dataset.copt] = copt.checked; renderConvert(); }
  const dopt = e.target.closest("[data-dopt]"); if (dopt) { state.data[dopt.dataset.dopt] = dopt.checked; const w = $("#data-export-what"); if (w) w.textContent = dataExportWhat(); else if (isDataPage()) renderData(); }
});

function toggleTile(t, shift) {
  const id = t.dataset.id; const vis = visiblePhotos().map((p) => p.id);
  if (shift && state.anchor && vis.includes(state.anchor)) {
    const [a, b] = [vis.indexOf(state.anchor), vis.indexOf(id)].sort((x, y) => x - y);
    vis.slice(a, b + 1).forEach((x) => state.selected.add(x));
    $$(".tile", main).forEach((el) => { const on = state.selected.has(el.dataset.id); el.classList.toggle("sel", on); el.setAttribute("aria-pressed", String(on)); });
  } else {
    state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
    t.classList.toggle("sel", state.selected.has(id)); t.setAttribute("aria-pressed", String(state.selected.has(id))); state.anchor = id;
  }
  const n = state.selected.size; const b = $('[data-action="export-photos"]');
  const exporting = [...state.jobs.values()].some((j) => j.kind === "photos" && j.status === "running");
  if (b && !exporting) { b.disabled = !n; b.textContent = n ? `Copy ${n} to ${PC}` : "Select items to copy"; }
}
async function openChat(id) {
  const M = chatSlot(); if (!M) return;
  M.chatId = id; M.preview = null; render();
  const here = () => M.chatId === id && chatSlot() === M;  // still this chat, on this page (not WhatsApp vs Messages)
  try {
    const r = await api(`/api/messages/${M.session}/chats/${id}?limit=400`);
    if (M.chatId === id) M.preview = r.messages;
    if (here()) { const c = $("#convo"); if (c) { c.innerHTML = convoHtml(r.messages); stickToEnd(c); } }
  } catch (e) { if (here()) { const c = $("#convo"); if (c) c.innerHTML = errorBox(e.message, "go-" + state.page); } }
}

document.addEventListener("error", (e) => {
  const im = e.target;
  if (im && im.classList && im.classList.contains("att-img")) im.outerHTML = `<div class="att">${icon("files", 14)} Photo · ${esc(im.dataset.name || "")} <span class="muted">(not in this backup)</span></div>`;
}, true);
document.addEventListener("load", (e) => {
  if (e.target && e.target.classList && e.target.classList.contains("att-img")) { const c = $("#convo"); if (c && c.dataset.stick === "1") c.scrollTop = c.scrollHeight; }
}, true);
/* ---- search across the app: pages, apps, conversations and contacts that are already loaded ---- */
const SEARCH_PAGES = [["overview", "Overview", "battery storage check-up wi-fi serial imei details"], ["photos", "Photos", "camera roll videos recently deleted"],
  ["apps", "Apps", "app sizes files move"], ["media", "Music & Books", "songs audiobooks pdf epub"], ["backups", "Backups", "back up restore drive"],
  ["messages", "Messages", "sms imessage texts"], ["whatsapp", "WhatsApp", "chats business"], ["contacts", "Contacts", "vcard address book phone numbers"],
  ["data", "Your data", "export everything files expert"], ["transfer", "Transfer", "move viber wechat line kik another iphone ipad"], ["convert", "Converter", "heic jpeg mp4 hevc video"]];
const SEARCH_TABS = [["calls", "Call history"], ["notes", "Notes"], ["voicemail", "Voicemail"], ["voicememos", "Voice Memos"], ["calendar", "Calendar"],
  ["reminders", "Reminders"], ["places", "Places"], ["health", "Health"], ["safari_history", "Safari history"], ["safari_bookmarks", "Safari bookmarks"], ["recover", "Recover deleted"]];
function searchResults(q) {
  q = q.trim().toLowerCase(); if (!q) return [];
  const hit = (...xs) => xs.some((x) => (x || "").toLowerCase().includes(q));
  const out = [];
  SEARCH_PAGES.forEach(([pg, label, words]) => { if (hit(label, words)) out.push({ kind: "Page", label, run: () => go(pg) }); });
  SEARCH_TABS.forEach(([tab, label]) => { if (hit(label)) out.push({ kind: "Your data", label, run: () => { state.data.tab = tab; go("data"); } }); });
  (state.apps && state.appsFor === state.udid ? state.apps : []).filter((a) => hit(a.name)).slice(0, 5)
    .forEach((a) => out.push({ kind: "App", label: a.name, run: () => { state.appsQuery = a.name; go("apps"); } }));
  ["messages", "whatsapp"].forEach((pg) => {
    const M = chatSlot(pg); if (!M || !M.session) return;
    M.chats.filter((c) => hit(c.title, (c.people || []).join(" "))).slice(0, 5)
      .forEach((c) => out.push({ kind: pg === "whatsapp" ? "WhatsApp" : "Messages", label: c.title, run: () => { go(pg); openChat(c.id); } }));
  });
  ((state.data.items || {}).contacts || []).filter((c) => hit(c.name, c.org, (c.phones || []).map((x) => (Array.isArray(x) ? x[1] : x)).join(" "))).slice(0, 5)
    .forEach((c) => out.push({ kind: "Contact", label: c.name || c.org || "", run: () => { state.data.query = c.name || ""; go("contacts"); } }));
  return out.slice(0, 14);
}
function renderSearch() {
  const box = $("#gsearch"), panel = $("#gresults"); if (!box || !panel) return;
  const res = searchResults(box.value); state.searchRes = res;
  state.searchSel = Math.min(state.searchSel || 0, Math.max(0, res.length - 1));
  panel.hidden = !box.value.trim();
  panel.innerHTML = res.length ? res.map((r, i) => `<button class="gres${i === state.searchSel ? " on" : ""}" data-gres="${i}"><span>${esc(r.label)}</span><span class="muted small">${esc(r.kind)}</span></button>`).join("")
    : `<div class="muted small" style="padding:8px 10px">Nothing found. Open a backup on Messages, WhatsApp or Contacts to search inside it.</div>`;
}
function runSearch(i) {
  const r = (state.searchRes || [])[i]; if (!r) return;
  const box = $("#gsearch"); box.value = ""; $("#gresults").hidden = true; box.blur(); r.run();
}
(function setupSearch() {
  const side = $(".side .brand"); if (!side) return;
  side.insertAdjacentHTML("afterend", `<div class="gsearch-wrap"><input id="gsearch" class="search" placeholder="Search  ${ON_MAC ? "⌘K" : "Ctrl+K"}" aria-label="Search PhoneExport" autocomplete="off"><div id="gresults" class="gresults" hidden></div></div>`);
  const box = $("#gsearch");
  box.addEventListener("input", () => { state.searchSel = 0; renderSearch(); });
  box.addEventListener("focus", renderSearch);
  box.addEventListener("blur", () => setTimeout(() => { const p = $("#gresults"); if (p && !p.contains(document.activeElement)) p.hidden = true; }, 150));
  box.addEventListener("keydown", (e) => {
    const n = (state.searchRes || []).length;
    if (e.key === "ArrowDown" && n) { e.preventDefault(); state.searchSel = (state.searchSel + 1) % n; renderSearch(); }
    else if (e.key === "ArrowUp" && n) { e.preventDefault(); state.searchSel = (state.searchSel - 1 + n) % n; renderSearch(); }
    else if (e.key === "Enter") { e.preventDefault(); runSearch(state.searchSel || 0); }
    else if (e.key === "Escape") { e.stopPropagation(); box.value = ""; $("#gresults").hidden = true; box.blur(); }
  });
  $("#gresults").addEventListener("mousedown", (e) => { const b = e.target.closest("[data-gres]"); if (b) { e.preventDefault(); runSearch(Number(b.dataset.gres)); } });
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && (e.key === "k" || e.key === "K") && $("#modal").hidden) { e.preventDefault(); box.focus(); box.select(); }
  });
})();
/* ---------------- start ---------------- */
(async function start() {
  $$("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon, 24); });
  renderSide();
  refreshLicence();
  api("/api/about").then((a) => { state.about = a; if (state.page !== "overview") render(); }).catch(() => {});
  await refreshDevices();
  render();
  try { const r = await api("/api/jobs"); r.jobs.filter((j) => j.status === "running").forEach(watchJob); } catch (_) {}
  setInterval(() => { if (!document.hidden) refreshDevices(); }, 3000);
})();
