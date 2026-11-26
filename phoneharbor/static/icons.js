/* PhoneHarbor's own icon set: gradient tiles with white line glyphs, an iPhone illustration and ring gauges.
   All original artwork drawn as SVG (no images from other apps). */
"use strict";
const PH_ICONS = {
  wifi: { g: ["#38bdf8", "#0369a1"], d: '<path d="M4.5 10.2a10.6 10.6 0 0 1 15 0"/><path d="M7.4 13.2a6.4 6.4 0 0 1 9.2 0"/><path d="M10.2 16.1a2.5 2.5 0 0 1 3.6 0"/><circle cx="12" cy="18.7" r="1.1" fill="#fff" stroke="none"/>' },
  overview: { g: ["#2dd4bf", "#0e7490"], d: '<path d="M5 15.5a7 7 0 1 1 14 0"/><path d="M12 15.5l3.6-4.2"/><circle cx="12" cy="15.5" r="1.3" fill="#fff" stroke="none"/>' },
  backups: { g: ["#818cf8", "#4338ca"], d: '<path d="M12 4v10"/><path d="M8 10.5l4 4 4-4"/><path d="M5 15.5v2.6A1.9 1.9 0 0 0 6.9 20h10.2a1.9 1.9 0 0 0 1.9-1.9v-2.6"/>' },
  photos: { g: ["#fb923c", "#e11d48"], d: '<rect x="4" y="5" width="16" height="14" rx="3"/><circle cx="9" cy="10" r="1.7"/><path d="M5 17.5l4.5-4.5 3 3 2.5-2.5 4 4"/>' },
  apps: { g: ["#c084fc", "#7c3aed"], d: '<rect x="5" y="5" width="6" height="6" rx="1.7"/><rect x="13" y="5" width="6" height="6" rx="1.7"/><rect x="5" y="13" width="6" height="6" rx="1.7"/><rect x="13" y="13" width="6" height="6" rx="1.7"/>' },
  messages: { g: ["#4ade80", "#15803d"], d: '<path d="M5 7a2.6 2.6 0 0 1 2.6-2.6h8.8A2.6 2.6 0 0 1 19 7v5.8a2.6 2.6 0 0 1-2.6 2.6H11l-4 3.4v-3.4a2.6 2.6 0 0 1-2-2.6z"/><circle cx="9" cy="10" r=".9" fill="#fff" stroke="none"/><circle cx="12" cy="10" r=".9" fill="#fff" stroke="none"/><circle cx="15" cy="10" r=".9" fill="#fff" stroke="none"/>' },
  whatsapp: { g: ["#34d399", "#047857"], d: '<path d="M4 7a2.5 2.5 0 0 1 2.5-2.5h7A2.5 2.5 0 0 1 16 7v4a2.5 2.5 0 0 1-2.5 2.5H9l-3 2.6v-2.6A2.5 2.5 0 0 1 4 11z"/><path d="M18.2 9.3h.3a1.5 1.5 0 0 1 1.5 1.5v4.4a1.5 1.5 0 0 1-1.5 1.5H18v2.2l-2.7-2.2h-3"/>' },
  data: { g: ["#38bdf8", "#1d4ed8"], d: '<path d="M12 4l8 4-8 4-8-4z"/><path d="M4 12l8 4 8-4"/><path d="M4 16l8 4 8-4"/>' },
  contacts: { g: ["#fbbf24", "#d97706"], d: '<circle cx="12" cy="9" r="3.3"/><path d="M5.8 19.2c.9-3.3 3.4-5.1 6.2-5.1s5.3 1.8 6.2 5.1"/>' },
  calls: { g: ["#4ade80", "#0f766e"], d: '<path d="M7.2 4.6h2.4l1.5 3.9-2 1.3a10 10 0 0 0 5.1 5.1l1.3-2 3.9 1.5v2.4a2 2 0 0 1-2.2 2A14.2 14.2 0 0 1 5.2 6.8a2 2 0 0 1 2-2.2z"/>' },
  notes: { g: ["#fde047", "#ca8a04"], d: '<rect x="6" y="4" width="12" height="16" rx="2.6"/><path d="M9 9h6M9 12.5h6M9 16h3.8"/>' },
  voicemail: { g: ["#a78bfa", "#6d28d9"], d: '<circle cx="7.5" cy="12.5" r="3.1"/><circle cx="16.5" cy="12.5" r="3.1"/><path d="M7.5 15.6h9"/>' },
  voicememos: { g: ["#fb7185", "#be123c"], d: '<path d="M4.5 12h1M7.5 9v6M10.5 6v12M13.5 8.5v7M16.5 10v4M19.5 11.5v1"/>' },
  calendar: { g: ["#f87171", "#b91c1c"], d: '<rect x="4.5" y="5.5" width="15" height="14" rx="2.6"/><path d="M4.5 10h15M9 3.6v3.8M15 3.6v3.8"/><circle cx="12" cy="14.6" r="1.4" fill="#fff" stroke="none"/>' },
  reminders: { g: ["#fb923c", "#ea580c"], d: '<circle cx="7" cy="7.5" r="1.4"/><circle cx="7" cy="12" r="1.4"/><circle cx="7" cy="16.5" r="1.4"/><path d="M11 7.5h7M11 12h7M11 16.5h5"/>' },
  recover: { g: ["#f472b6", "#9d174d"], d: '<path d="M5.5 12a6.5 6.5 0 1 0 2-4.7"/><path d="M5 4.8v3.4h3.4"/><path d="M12 9v3.4l2.4 1.5"/>' },
  chatapps: { g: ["#22d3ee", "#0e7490"], d: '<circle cx="8" cy="9" r="3.6"/><circle cx="16" cy="9" r="3.6"/><path d="M5 18.5c.6-2.4 2.4-3.7 4.6-3.7M19 18.5c-.6-2.4-2.4-3.7-4.6-3.7M9.4 18.5c.5-1.9 1.4-2.8 2.6-2.8s2.1.9 2.6 2.8"/>' },
  viber: { g: ["#a78bfa", "#6d28d9"], d: '<path d="M5 7a2.6 2.6 0 0 1 2.6-2.6h8.8A2.6 2.6 0 0 1 19 7v5.8a2.6 2.6 0 0 1-2.6 2.6H11l-4 3.4v-3.4a2.6 2.6 0 0 1-2-2.6z"/><circle cx="9" cy="10" r=".9" fill="#fff" stroke="none"/><circle cx="12" cy="10" r=".9" fill="#fff" stroke="none"/><circle cx="15" cy="10" r=".9" fill="#fff" stroke="none"/>' },
  wechat: { g: ["#a3e635", "#3f6212"], d: '<ellipse cx="10" cy="9.6" rx="5.6" ry="4.4"/><path d="M15.4 11.4c2 .3 3.6 1.7 3.6 3.4 0 1-.5 1.8-1.3 2.4l.3 1.6-1.7-.9c-.5.1-1 .2-1.5.2-2 0-3.7-1.1-4.2-2.6"/>' },
  line: { g: ["#4ade80", "#166534"], d: '<ellipse cx="12" cy="10.6" rx="7.6" ry="5.8"/><path d="M10.4 16.2l-.6 2.8 3-2.4"/><circle cx="9" cy="10.6" r=".9" fill="#fff" stroke="none"/><circle cx="12" cy="10.6" r=".9" fill="#fff" stroke="none"/><circle cx="15" cy="10.6" r=".9" fill="#fff" stroke="none"/>' },
  kik: { g: ["#5eead4", "#115e59"], d: '<path d="M5 7a2.6 2.6 0 0 1 2.6-2.6h8.8A2.6 2.6 0 0 1 19 7v5.8a2.6 2.6 0 0 1-2.6 2.6H11l-4 3.4v-3.4a2.6 2.6 0 0 1-2-2.6z"/><path d="M8.6 8.8h6.8M8.6 11.6h4.4"/>' },
  transfer: { g: ["#a78bfa", "#4f46e5"], d: '<rect x="3.5" y="5" width="6" height="12" rx="1.6"/><rect x="14.5" y="7" width="6" height="12" rx="1.6"/><path d="M10.6 9.4h3.2M12.4 7.8l1.6 1.6-1.6 1.6M13.4 14.6h-3.2M11.6 13l-1.6 1.6 1.6 1.6"/>' },
  convert: { g: ["#f472b6", "#db2777"], d: '<path d="M6 9.5a6 6 0 0 1 10.7-2.7"/><path d="M17.3 4.3v2.9h-2.9"/><path d="M18 14.5a6 6 0 0 1-10.7 2.7"/><path d="M6.7 19.7v-2.9h2.9"/>' },
  places: { g: ["#34d399", "#0f766e"], d: '<path d="M12 20s-6-5.6-6-10.2A6 6 0 0 1 18 9.8C18 14.4 12 20 12 20z"/><circle cx="12" cy="9.8" r="2.2"/>' },
  health: { g: ["#fb7185", "#e11d48"], d: '<path d="M12 19s-7-4.4-7-9.6A3.9 3.9 0 0 1 12 7a3.9 3.9 0 0 1 7 2.4C19 14.6 12 19 12 19z"/><path d="M7.5 12h2.2l1.2-2 2 4 1.2-2h2.4"/>' },
  media: { g: ["#f472b6", "#7c3aed"], d: '<path d="M9.5 16.8V6.6l8-1.8v10.2"/><circle cx="7.6" cy="16.8" r="2"/><circle cx="15.6" cy="15" r="2"/>' },
  safari_history: { g: ["#60a5fa", "#1e40af"], d: '<circle cx="12" cy="12" r="7.6"/><path d="M12 7.8v4.6l3.1 2"/>' },
  safari_bookmarks: { g: ["#fb923c", "#c2410c"], d: '<path d="M7.5 4.5h9v15.2l-4.5-3.6-4.5 3.6z"/>' },
  files: { g: ["#94a3b8", "#334155"], d: '<path d="M4 8.2a2 2 0 0 1 2-2h3.6l2 2H18a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/>' },
  battery: { g: ["#4ade80", "#15803d"], d: '<rect x="3.6" y="8" width="14.4" height="8" rx="2.3"/><path d="M20.2 10.8v2.4"/><rect x="5.8" y="10.1" width="7" height="3.8" rx="1" fill="#fff" stroke="none"/>' },
  storage: { g: ["#60a5fa", "#4338ca"], d: '<circle cx="12" cy="12" r="7.6"/><path d="M12 12V4.4A7.6 7.6 0 0 1 19.6 12z" fill="#fff" stroke="none"/>' },
  drive: { g: ["#94a3b8", "#1f2937"], d: '<rect x="3.8" y="7" width="16.4" height="10" rx="2.6"/><circle cx="16.6" cy="12" r="1.1" fill="#fff" stroke="none"/><path d="M7 12h5.2"/>' },
  mac: { g: ["#94a3b8", "#475569"], d: '<rect x="5" y="5.6" width="14" height="9.4" rx="1.6"/><path d="M3.4 18.2h17.2"/>' },
  trust: { g: ["#2dd4bf", "#0f766e"], d: '<path d="M12 4l6.5 2.5V11c0 4.2-2.8 7.4-6.5 8.5C8.3 18.4 5.5 15.2 5.5 11V6.5z"/><path d="M9 12l2.1 2.1L15.2 10"/>' },
  export: { g: ["#38bdf8", "#0369a1"], d: '<path d="M12 15V4.5"/><path d="M8 8.3l4-3.8 4 3.8"/><path d="M5 13v4.6A2 2 0 0 0 7 19.6h10a2 2 0 0 0 2-2V13"/>' },
  lock: { g: ["#fbbf24", "#b45309"], d: '<rect x="6" y="10.5" width="12" height="9" rx="2.2"/><path d="M8.6 10.5V8a3.4 3.4 0 0 1 6.8 0v2.5"/>' },
  warning: { g: ["#fbbf24", "#c2410c"], d: '<path d="M12 5l8 14H4z"/><path d="M12 10.5v3.6"/><circle cx="12" cy="16.6" r=".9" fill="#fff" stroke="none"/>' },
};
let _phIconId = 0;
function icon(name, size = 32) {
  const ic = PH_ICONS[name] || PH_ICONS.files;
  const id = `phg${++_phIconId}`;
  return `<svg class="tile-ico" width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true">
    <defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${ic.g[0]}"/><stop offset="1" stop-color="${ic.g[1]}"/></linearGradient></defs>
    <rect x="0" y="0" width="24" height="24" rx="6.6" fill="url(#${id})"/>
    <rect x="0.5" y="0.5" width="23" height="11" rx="6" fill="#fff" opacity=".13"/>
    <g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" transform="translate(1.2 1.2) scale(.9)">${ic.d}</g></svg>`;
}
/* An iPhone illustration with PhoneHarbor's harbour waves on the screen. `dim` = not connected. */
function deviceArt(label = "", dim = false, width = 150, wall = null) {
  const id = `phd${++_phIconId}`;
  if (wall && !dim) return deviceArtWall(id, label, width, wall);
  const t = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  return `<svg class="device-art" width="${width}" viewBox="0 0 160 320" aria-hidden="true">
    <defs><linearGradient id="${id}s" x1="0" y1="0" x2="1" y2="1">${dim ? '<stop offset="0" stop-color="#cbd5e1"/><stop offset="1" stop-color="#94a3b8"/>' : '<stop offset="0" stop-color="#2dd4bf"/><stop offset=".55" stop-color="#0e7490"/><stop offset="1" stop-color="#1e3a8a"/>'}</linearGradient>
      <linearGradient id="${id}f" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#3b4654"/><stop offset=".5" stop-color="#1f2933"/><stop offset="1" stop-color="#3b4654"/></linearGradient></defs>
    <rect x="3" y="3" width="154" height="314" rx="32" fill="url(#${id}f)"/>
    <rect x="9" y="9" width="142" height="302" rx="26" fill="url(#${id}s)"/>
    <rect x="57" y="17" width="46" height="13" rx="6.5" fill="#0b0f14"/>
    ${dim ? "" : `<text x="80" y="92" text-anchor="middle" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="34" font-weight="600" fill="#fff" opacity=".95">${t}</text>
    <text x="80" y="114" text-anchor="middle" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="11" fill="#fff" opacity=".8">${String(label).replace(/[&<>"']/g, "")}</text>`}
    <path d="M9 230 q18 -12 36 0 t36 0 t36 0 t34 0 v55 a26 26 0 0 1 -26 26 h-90 a26 26 0 0 1 -26 -26z" fill="#fff" opacity=".18"/>
    <path d="M9 252 q18 -12 36 0 t36 0 t36 0 t34 0 v33 a26 26 0 0 1 -26 26 h-90 a26 26 0 0 1 -26 -26z" fill="#fff" opacity=".22"/>
    <rect x="56" y="298" width="48" height="4" rx="2" fill="#fff" opacity=".65"/></svg>`;
}
/* The same phone, showing the iPhone's own wallpaper (drawn over the default screen, so a missing picture falls back to it). */
function deviceArtWall(id, label, width, wall) {
  const t = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  const d = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
  const big = width >= 80;
  return `<svg class="device-art" width="${width}" viewBox="0 0 160 320" aria-hidden="true">
    <defs><linearGradient id="${id}f" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#3b4654"/><stop offset=".5" stop-color="#1f2933"/><stop offset="1" stop-color="#3b4654"/></linearGradient>
      <linearGradient id="${id}s" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2dd4bf"/><stop offset=".55" stop-color="#0e7490"/><stop offset="1" stop-color="#1e3a8a"/></linearGradient>
      <clipPath id="${id}c"><rect x="9" y="9" width="142" height="302" rx="26"/></clipPath>
      <filter id="${id}h"><feDropShadow dx="0" dy="1" stdDeviation="1.2" flood-opacity=".45"/></filter></defs>
    <rect x="3" y="3" width="154" height="314" rx="32" fill="url(#${id}f)"/>
    <rect x="9" y="9" width="142" height="302" rx="26" fill="url(#${id}s)"/>
    <image href="${wall}" x="9" y="9" width="142" height="302" preserveAspectRatio="xMidYMid slice" clip-path="url(#${id}c)"/>
    <rect x="57" y="17" width="46" height="13" rx="6.5" fill="#0b0f14"/>
    ${big ? `<g filter="url(#${id}h)"><text x="80" y="56" text-anchor="middle" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="9" fill="#fff" opacity=".9">${d}</text>
    <text x="80" y="92" text-anchor="middle" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="36" font-weight="600" fill="#fff">${t}</text></g>` : ""}
    <rect x="56" y="298" width="48" height="4" rx="2" fill="#fff" opacity=".75"/></svg>`;
}
/* A ring gauge: pct 0..100. */
function ring(pct, color, center, caption, size = 92) {
  const r = 38, c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, Number(pct) || 0));
  return `<div class="ring"><svg width="${size}" height="${size}" viewBox="0 0 92 92" aria-hidden="true">
    <circle cx="46" cy="46" r="${r}" fill="none" stroke="#e7ecf0" stroke-width="9"/>
    <circle cx="46" cy="46" r="${r}" fill="none" style="stroke:${color}" stroke-width="9" stroke-linecap="round"
      stroke-dasharray="${(c * v) / 100} ${c}" transform="rotate(-90 46 46)"/>
    <text x="46" y="51" text-anchor="middle" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="17" font-weight="700" fill="#15202b">${center}</text></svg>
    <div class="ring-cap">${caption}</div></div>`;
}
