/* Keyword Lab front end. Plain JS, no build step. */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = new Intl.NumberFormat("en-US");
const fmtC = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const PAGE = 100;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const EXAMPLES = ["corporate gifting", "standing desk", "diwali gifts for employees"];

// Keyword Lab's own competition scale (how strong the sites in Google's top 10 are). It runs well below
// Ahrefs / Keywords Everywhere KD for the same keyword, so the labels describe competition, not "easy".
const KD_LEVELS = [
  { name: "Low", c: "var(--kd-easy)", range: "0–29" },
  { name: "Medium", c: "var(--kd-med)", range: "30–49" },
  { name: "High", c: "var(--kd-hard)", range: "50–69" },
  { name: "Very high", c: "var(--kd-vhard)", range: "70–100" },
];
const KD_NOTE = "Keyword Lab's own scale: how strong the sites in Google's top 10 are. It runs about 25–40 points below Ahrefs or Keywords Everywhere KD for the same keyword, so compare keywords with each other here, not with those tools.";
const INTENTS = {
  informational: { label: "Informational", c: "var(--i-info)" },
  commercial: { label: "Commercial", c: "var(--i-comm)" },
  transactional: { label: "Transactional", c: "var(--i-trans)" },
  navigational: { label: "Navigational", c: "var(--i-nav)" },
};
const STEP_INFO = {
  autocomplete: ["Google Autocomplete", "Expanding seeds into real searches"],
  ideas: ["Keyword ideas", "Google Keyword Planner and other idea sources"],
  volume: ["Search volumes", "Monthly volume, CPC and trend from Google Ads"],
  enrich: ["Metrics", "Filling in the rest"],
  difficulty: ["Difficulty", "Scoring who ranks in the Google top 10"],
  cluster: ["Clustering", "Grouping keywords by topic"],
};

const state = {
  config: null, runs: [], runCache: new Map(), seeds: [], mode: "free",
  run: null, tab: "keywords", sort: { key: "volume", dir: "desc" },
  f: freshFilters(), shown: PAGE, selected: new Set(), visible: [],
  poll: null, jobSeeds: null, stepTimes: {}, drawerKw: null,
};
function freshFilters() { return { q: "", ex: "", vmin: "", vmax: "", kd: new Set(), intent: new Set(), cluster: null }; }

/* ================================================================ utils */
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (r.status === 401) { location.href = "/login"; throw new Error("Sign in required"); }
  if (!r.ok) {
    let m;
    try { m = (await r.json()).error; } catch {}
    throw new Error(m || `Request failed (${r.status})`);
  }
  return r.json();
}
let toastT;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toastT);
  toastT = setTimeout(() => t.classList.remove("show"), 1900);
}
async function copy(text, msg) {
  try { await navigator.clipboard.writeText(text); toast(msg || "Copied"); } catch { toast("Couldn't copy to clipboard"); }
}
const debounce = (fn, ms = 150) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const kdLabel = (kd) => kd == null ? "" : kd < 30 ? "Low" : kd < 50 ? "Medium" : kd < 70 ? "High" : "Very high";
const kdColor = (kd) => (KD_LEVELS.find((l) => l.name === kdLabel(kd)) || {}).c || "var(--text-3)";
const dayKey = (d) => d.toISOString().slice(0, 10);
const favicon = (d) => `https://www.google.com/s2/favicons?domain=${encodeURIComponent(d)}&sz=64`;
const googleUrl = (kw, m) => `https://www.google.com/search?q=${encodeURIComponent(kw)}&gl=${m.country}&hl=${m.lang}`;

function ago(iso) {
  const d = new Date(iso), s = (Date.now() - d) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

const icon = {
  copy: '<svg viewBox="0 0 20 20" width="14" height="14"><rect x="7" y="7" width="9" height="9" rx="2" stroke="currentColor" stroke-width="1.6" fill="none"/><path d="M13 7V5.5A1.5 1.5 0 0 0 11.5 4h-6A1.5 1.5 0 0 0 4 5.5v6A1.5 1.5 0 0 0 5.5 13H7" stroke="currentColor" stroke-width="1.6" fill="none"/></svg>',
  ext: '<svg viewBox="0 0 20 20" width="14" height="14"><path d="M11 4h5v5M16 4l-7 7M14 12v3a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h3" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  x: '<svg viewBox="0 0 20 20" width="12" height="12"><path d="M5 5l10 10M15 5L5 15" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  close: '<svg viewBox="0 0 20 20" width="16" height="16"><path d="M5 5l10 10M15 5L5 15" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  info: '<svg viewBox="0 0 20 20" width="17" height="17"><circle cx="10" cy="10" r="7.5" stroke="currentColor" stroke-width="1.6" fill="none"/><path d="M10 9v5M10 6.2v.1" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  warn: '<svg viewBox="0 0 20 20" width="17" height="17"><path d="M10 3l8 14H2L10 3z" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linejoin="round"/><path d="M10 8.5v3.5M10 14.6v.1" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  filter: '<svg viewBox="0 0 20 20" width="14" height="14"><path d="M3.5 5h13l-5 6v4.5l-3-1.5v-3z" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linejoin="round"/></svg>',
  plus: '<svg viewBox="0 0 20 20" width="14" height="14"><path d="M10 4.5v11M4.5 10h11" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  track: '<svg viewBox="0 0 20 20" width="14" height="14"><path d="M3.5 15.5h13M5.5 12.5l3-3.5 2.5 2 4-5" stroke="currentColor" stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
};

/* ================================================================ small visual atoms */
function ring(kd, { lg = false, est = false } = {}) {
  if (kd == null) return '<span class="muted">—</span>';
  const r = 12, c = 2 * Math.PI * r, w = lg ? 3.2 : 3;
  return `<span class="ring ${lg ? "lg" : ""} ${est ? "est" : ""}" title="KD ${kd} · ${kdLabel(kd)}${est ? " · estimated from the Google top 10" : ""}">
    <svg viewBox="0 0 30 30"><circle class="trk" cx="15" cy="15" r="${r}" stroke-width="${w}"/>
    <circle class="val" cx="15" cy="15" r="${r}" stroke-width="${w}" stroke="${kdColor(kd)}" stroke-dasharray="${(Math.max(kd, 2) / 100) * c} ${c}"/></svg><b>${kd}</b></span>`;
}

function spark(arr, w = 84, h = 26) {
  if (!arr || arr.length < 2 || !arr.some((v) => v)) return '<span class="muted">—</span>';
  const p = 3, max = Math.max(...arr), min = Math.min(...arr), rng = max - min || 1;
  const pts = arr.map((v, i) => [p + (i * (w - 2 * p)) / (arr.length - 1), h - p - ((v - min) / rng) * (h - 2 * p)]);
  const d = pts.map((q, i) => (i ? "L" : "M") + q[0].toFixed(1) + " " + q[1].toFixed(1)).join("");
  const last = pts.at(-1);
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true">
    <path class="a" d="${d}L${last[0].toFixed(1)} ${h}L${pts[0][0].toFixed(1)} ${h}Z"/><path class="l" d="${d}"/>
    <circle class="e" cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="2.2"/></svg>`;
}

/* ================================================================ tooltip */
const tipEl = $("#tip");
function showTip(html, x, y) {
  tipEl.innerHTML = html;
  tipEl.classList.add("show");
  const r = tipEl.getBoundingClientRect();
  let left = x + 14, top = y + 14;
  if (left + r.width > innerWidth - 8) left = x - r.width - 14;
  if (top + r.height > innerHeight - 8) top = y - r.height - 14;
  tipEl.style.left = `${Math.max(8, left)}px`;
  tipEl.style.top = `${Math.max(8, top)}px`;
}
const hideTip = () => tipEl.classList.remove("show");
const tipRows = (title, rows) => `<div class="tt">${esc(title)}</div>${rows.map(([k, v]) => `<div class="tr"><span>${k}</span><b>${v}</b></div>`).join("")}`;

/* ================================================================ chart helpers */
function niceStep(raw) {
  const p = Math.pow(10, Math.floor(Math.log10(raw || 1)));
  const n = raw / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}
function niceTicks(max, count = 4) {
  const step = niceStep(max / count);
  const top = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = 0; v <= top + step / 2; v += step) ticks.push(v);
  return ticks;
}
const axisFmt = (max) => (v) => (max >= 10000 ? fmtC.format(v) : fmt.format(v));

function monthLabels(meta) {
  let y, m;
  if (meta.trend_end) [y, m] = meta.trend_end.split("-").map(Number);
  else { const d = new Date(meta.created); d.setMonth(d.getMonth() - 1); y = d.getFullYear(); m = d.getMonth() + 1; }
  const out = [];
  for (let i = 11; i >= 0; i--) {
    const dt = new Date(y, m - 1 - i, 1);
    out.push({ short: MONTHS[dt.getMonth()], long: `${MONTHS[dt.getMonth()]} ${dt.getFullYear()}`, jan: dt.getMonth() === 0, year: dt.getFullYear() });
  }
  return out;
}

function seasonTotals(run) {
  const end = run.meta.trend_end;
  const tot = new Array(12).fill(0);
  let n = 0;
  for (const r of run.rows) {
    if (!r.trend || r.trend.length !== 12 || (end && r.trend_end && r.trend_end !== end)) continue;
    r.trend.forEach((v, i) => (tot[i] += v));
    n++;
  }
  return n ? { tot, n } : null;
}

/* Area chart: combined monthly demand. Single series -> no legend; title names it. */
function drawSeason(el, values, labels) {
  const W = Math.max(280, el.clientWidth), H = 200, m = { l: 44, r: 14, t: 22, b: 26 };
  const max = Math.max(...values, 1), ticks = niceTicks(max), yMax = ticks.at(-1), f = axisFmt(yMax);
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const x = (i) => m.l + (i * iw) / (values.length - 1);
  const y = (v) => m.t + (1 - v / yMax) * ih;
  const pts = values.map((v, i) => [x(i), y(v)]);
  const line = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join("");
  const peak = values.indexOf(Math.max(...values));
  const anchor = peak > values.length - 3 ? "end" : peak < 2 ? "start" : "middle";
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Combined search volume by month">
    <g class="grid">${ticks.slice(1).map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`).join("")}</g>
    <line class="base" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/>
    ${ticks.map((t) => `<text class="tick" x="${m.l - 8}" y="${y(t) + 4}" text-anchor="end">${f(t)}</text>`).join("")}
    ${labels.map((l, i) => {
      const dense = iw / (labels.length - 1) < 40, last = labels.length - 1;
      if (dense && (last - i) % 2 === 1) return ""; // narrow: latest month + every second month back
      return `<text class="tick" x="${x(i)}" y="${H - 6}" text-anchor="${i === 0 ? "start" : i === last ? "end" : "middle"}">${l.jan && !dense ? l.short + " ’" + String(l.year).slice(2) : l.short}</text>`;
    }).join("")}
    <path class="area" d="${line}L${x(values.length - 1)} ${y(0)}L${x(0)} ${y(0)}Z"/>
    <path class="line" d="${line}"/>
    <circle class="pt" cx="${pts[peak][0]}" cy="${pts[peak][1]}" r="4"/>
    <text class="lbl" x="${pts[peak][0]}" y="${pts[peak][1] - 10}" text-anchor="${anchor}">${labels[peak].short} · ${fmtC.format(values[peak])}</text>
    <line class="cross" id="sx" y1="${m.t}" y2="${y(0)}" visibility="hidden"/>
    <circle class="pt" id="sd" r="4" visibility="hidden"/>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}"/>
  </svg>`;
  const svg = el.querySelector("svg"), cross = el.querySelector("#sx"), dot = el.querySelector("#sd");
  const hit = el.querySelector(".hit");
  hit.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.max(0, Math.min(values.length - 1, Math.round(((px - m.l) / iw) * (values.length - 1))));
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(values[i])); dot.setAttribute("visibility", "visible");
    const avg = values.reduce((a, b) => a + b, 0) / values.length;
    showTip(tipRows(labels[i].long, [["Searches", fmt.format(values[i])], ["vs. 12-month avg", `${values[i] >= avg ? "+" : ""}${Math.round((values[i] / avg - 1) * 100)}%`]]), e.clientX, e.clientY);
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); hideTip(); });
}

/* Scatter: volume (log) vs difficulty. Single series; sweet-spot zone. */
function drawMap(el, pts) {
  const W = Math.max(260, el.clientWidth), H = 200, m = { l: 44, r: 14, t: 10, b: 30 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const vols = pts.map((p) => p.volume);
  let lo = Math.floor(Math.log10(Math.max(1, Math.min(...vols)))), hi = Math.ceil(Math.log10(Math.max(...vols)));
  if (hi <= lo) hi = lo + 1;
  const x = (kd) => m.l + (kd / 100) * iw;
  const y = (v) => m.t + (1 - (Math.log10(Math.max(v, 1)) - lo) / (hi - lo)) * ih;
  const med = [...vols].sort((a, b) => a - b)[Math.floor(vols.length / 2)];
  const decades = [];
  for (let d = lo; d <= hi; d++) decades.push(Math.pow(10, d));
  const zoneY = y(med);
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Search volume versus keyword difficulty">
    <rect class="zone" x="${x(0)}" y="${m.t}" width="${x(30) - x(0)}" height="${Math.max(0, zoneY - m.t)}" rx="6"/>
    ${x(30) - x(0) >= 92 ? `<text class="zone-l" x="${x(0) + 8}" y="${m.t + 15}">Sweet spot</text>` : `<text class="zone-l" x="${x(30) + 6}" y="${m.t + 12}">← Sweet spot</text>`}
    <g class="grid">${decades.slice(1).map((d) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(d)}" y2="${y(d)}"/>`).join("")}
      ${[25, 50, 75, 100].map((k) => `<line x1="${x(k)}" x2="${x(k)}" y1="${m.t}" y2="${m.t + ih}"/>`).join("")}</g>
    <line class="base" x1="${m.l}" x2="${W - m.r}" y1="${m.t + ih}" y2="${m.t + ih}"/>
    ${decades.map((d) => `<text class="tick" x="${m.l - 8}" y="${y(d) + 4}" text-anchor="end">${fmtC.format(d)}</text>`).join("")}
    ${[0, 25, 50, 75, 100].map((k) => `<text class="tick" x="${x(k)}" y="${H - 12}" text-anchor="${k === 0 ? "start" : k === 100 ? "end" : "middle"}">${k}</text>`).join("")}
    <text class="lbl2" x="${W - m.r}" y="${H - 0}" text-anchor="end">Difficulty →</text>
    ${pts.map((p, i) => `<circle class="dotm" data-i="${i}" cx="${x(p.kd).toFixed(1)}" cy="${y(p.volume).toFixed(1)}" r="4.5"/>`).join("")}
    <rect class="hit" x="${m.l - 6}" y="${m.t - 6}" width="${iw + 12}" height="${ih + 12}" style="cursor:default"/>
  </svg>`;
  const svg = el.querySelector("svg"), dots = $$(".dotm", el), hit = el.querySelector(".hit");
  let hot = -1;
  const nearest = (e) => {
    const r = svg.getBoundingClientRect(), sx = W / r.width;
    const px = (e.clientX - r.left) * sx, py = (e.clientY - r.top) * sx;
    let best = -1, bd = 24 * sx;
    pts.forEach((p, i) => { const d = Math.hypot(x(p.kd) - px, y(p.volume) - py); if (d < bd) { bd = d; best = i; } });
    return best;
  };
  hit.addEventListener("mousemove", (e) => {
    const i = nearest(e);
    if (hot >= 0) { dots[hot].classList.remove("hot"); dots[hot].setAttribute("r", "4.5"); }
    hot = i;
    hit.style.cursor = i >= 0 ? "pointer" : "default";
    if (i < 0) return hideTip();
    dots[i].classList.add("hot"); dots[i].setAttribute("r", "6");
    const p = pts[i];
    showTip(tipRows(p.keyword, [["Volume", fmt.format(p.volume)], ["Difficulty", `${p.kd} · ${kdLabel(p.kd)}`], ...(p.intent ? [["Intent", INTENTS[p.intent]?.label || p.intent]] : [])]), e.clientX, e.clientY);
  });
  hit.addEventListener("mouseleave", () => { if (hot >= 0) { dots[hot].classList.remove("hot"); dots[hot].setAttribute("r", "4.5"); } hot = -1; hideTip(); });
  hit.addEventListener("click", (e) => { const i = nearest(e); if (i >= 0) openDrawer(pts[i].keyword); });
}

/* Columns: one keyword's 12 months. */
function drawBars(el, values, labels) {
  const W = Math.max(260, el.clientWidth), H = 150, m = { l: 40, r: 6, t: 18, b: 22 };
  const max = Math.max(...values, 1), ticks = niceTicks(max, 3), yMax = ticks.at(-1), f = axisFmt(yMax);
  const iw = W - m.l - m.r, ih = H - m.t - m.b, band = iw / values.length, bw = Math.min(24, band - 6);
  const y = (v) => m.t + (1 - v / yMax) * ih;
  const peak = values.indexOf(Math.max(...values));
  const bar = (v, i) => {
    const x0 = m.l + i * band + (band - bw) / 2, top = y(v), base = y(0), h = Math.max(0, base - top), r = Math.min(4, h);
    if (h <= 0) return "";
    return `<path class="bar" data-i="${i}" d="M${x0} ${base}V${top + r}Q${x0} ${top} ${x0 + r} ${top}H${x0 + bw - r}Q${x0 + bw} ${top} ${x0 + bw} ${top + r}V${base}Z"/>`;
  };
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Monthly search volume">
    <g class="grid">${ticks.slice(1).map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`).join("")}</g>
    ${ticks.map((t) => `<text class="tick" x="${m.l - 7}" y="${y(t) + 4}" text-anchor="end">${f(t)}</text>`).join("")}
    ${values.map(bar).join("")}
    <line class="base" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/>
    ${labels.map((l, i) => (i % 2 === 0 || i === labels.length - 1) ? `<text class="tick" x="${m.l + i * band + band / 2}" y="${H - 5}" text-anchor="middle">${l.short}</text>` : "").join("")}
    <text class="lbl" x="${m.l + peak * band + band / 2}" y="${y(values[peak]) - 6}" text-anchor="${peak > 9 ? "end" : peak < 2 ? "start" : "middle"}">${fmtC.format(values[peak])}</text>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}"/>
  </svg>`;
  const svg = el.querySelector("svg"), hit = el.querySelector(".hit"), bars = $$(".bar", el);
  hit.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect();
    const i = Math.max(0, Math.min(values.length - 1, Math.floor((((e.clientX - r.left) / r.width) * W - m.l) / band)));
    bars.forEach((b) => b.classList.toggle("dim", +b.dataset.i !== i));
    showTip(tipRows(labels[i].long, [["Searches", fmt.format(values[i])]]), e.clientX, e.clientY);
  });
  hit.addEventListener("mouseleave", () => { bars.forEach((b) => b.classList.remove("dim")); hideTip(); });
}

/* ================================================================ theme, sidebar, keys */
function setTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("kl-theme", t); } catch {}
  if (state.run && !$("#view-run").hidden) renderCharts();
  if (rk.p && !$("#view-rank").hidden) drawRankCharts();
}
$("#themeBtn").addEventListener("click", () => {
  const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  setTheme(cur === "dark" ? "light" : "dark");
});
const sidebar = (open) => { $("#sidebar").classList.toggle("open", open); $("#scrim").classList.toggle("open", open); };
$("#menuBtn").addEventListener("click", () => sidebar(true));
$("#scrim").addEventListener("click", () => sidebar(false));

addEventListener("keydown", (e) => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName);
  if (e.key === "Escape") {
    if ($("#drawer").classList.contains("open")) return closeDrawer();
    if (typing) document.activeElement.blur();
  }
  if (e.key === "/" && !typing) {
    e.preventDefault();
    if (!$("#view-run").hidden) $("#fQ").focus();
    else if (!$("#view-rank").hidden && $("#rkQ")) $("#rkQ").focus();
    else { if (location.hash && location.hash !== "#/") location.hash = "#/"; setTimeout(() => $("#seedInput").focus(), 30); }
  }
});

/* ================================================================ routing */
function show(view) {
  for (const v of ["home", "job", "run", "rank"]) $("#view-" + v).hidden = v !== view;
  for (const a of $$(".side-nav a")) a.classList.toggle("on", (a.dataset.nav === "rank") === (view === "rank"));
  sidebar(false);
  closeDrawer();
  hideTip();
  $("#selbar").hidden = true;
}
function route() {
  clearInterval(state.poll);
  const [, kind, id, tab] = (location.hash.slice(1) || "/").split("/");
  if (kind === "run" && id) showRun(decodeURIComponent(id), tab);
  else if (kind === "job" && id) showJob(id);
  else if (kind === "rank") showRank(id);
  else showHome();
  renderHistory();
}

/* ================================================================ history + sources */
async function loadRuns() {
  try { state.runs = await api("/api/runs"); } catch { state.runs = []; }
  renderHistory();
  renderRecent();
}
const activeRunId = () => { const m = location.hash.match(/^#\/run\/([^/]+)/); return m ? decodeURIComponent(m[1]) : null; };

function renderHistory() {
  const el = $("#history");
  if (location.hash.startsWith("#/rank")) { // tracker mode: list projects
    const ps = rk.projects || [], act = (location.hash.match(/^#\/rank\/([^/]+)/) || [])[1];
    el.innerHTML = `<div class="h-group">Projects</div>` + (ps.length ? ps.map((p) => `
      <a class="h-item ${encodeURIComponent(p.id) === act ? "active" : ""}" href="#/rank/${encodeURIComponent(p.id)}">
        <div class="h-title">${esc(p.name)}</div>
        <div class="h-sub"><span class="cc">${esc(p.country)}</span><span>${esc(p.domain)}</span><span>· ${p.keywords} kw</span></div></a>`).join("")
      : '<div class="h-empty">No projects yet.</div>');
    return;
  }
  if (!state.runs.length) { el.innerHTML = '<div class="h-empty">Your searches will appear here.</div>'; return; }
  const today = dayKey(new Date()), yest = dayKey(new Date(Date.now() - 864e5)), act = activeRunId();
  const groups = {};
  for (const r of state.runs) {
    const k = dayKey(new Date(r.created));
    const g = k === today ? "Today" : k === yest ? "Yesterday" : "Earlier";
    (groups[g] ||= []).push(r);
  }
  el.innerHTML = ["Today", "Yesterday", "Earlier"].filter((g) => groups[g]).map((g) => `<div class="h-group">${g}</div>` +
    groups[g].map((r) => `<a class="h-item ${r.id === act ? "active" : ""}" href="#/run/${encodeURIComponent(r.id)}">
      <div class="h-title">${esc(r.seeds[0])}${r.seeds.length > 1 ? ` <span class="muted">+${r.seeds.length - 1}</span>` : ""}</div>
      <div class="h-sub"><span class="cc">${esc(r.country)}</span><span>${fmt.format(r.keywords)} keywords</span>${r.with_volume ? "" : "<span>· ideas only</span>"}</div>
    </a>`).join("")).join("");
}

function renderSources() {
  const { backend, sources } = state.config;
  const rows = [
    [sources.google_ads ? "on" : "off", "Google Ads", sources.google_ads ? "free" : "not set"],
    [sources.serp_kd ? "on" : "off", "Difficulty", sources.serp_kd ? "Serper" : "not set"],
  ];
  if (backend.kind === "apify-labs" || backend.kind === "apify") {
    const left = backend.credit?.left;
    rows.push([left == null ? "on" : left < 1 ? "warn" : "on", "Apify", left == null ? "on" : `$${left.toFixed(2)} left`]);
  } else if (backend.kind === "dataforseo") rows.push(["on", "DataForSEO", "direct"]);
  const sb = state.config.serper;
  if (sb && sb.balance != null) rows.splice(2, 0, [sb.balance < 300 ? "warn" : "on", "Serper", `${fmt.format(sb.balance)} searches left`]);
  $("#sources").innerHTML = `<h5>Data sources</h5>${rows.map(([s, n, v]) => `<div class="src"><span class="dot ${s}"></span><b>${n}</b><span>${v}</span></div>`).join("")}`;
  const parts = [sources.google_ads && "Google Ads volumes", "Autocomplete", sources.serp_kd && "SERP difficulty"].filter(Boolean);
  $("#heroPill").innerHTML = `<span class="dot on"></span>${parts.join(" · ")} · free`;
}

function renderRecent() {
  const el = $("#recent");
  const runs = state.runs.slice(0, 6);
  if (!runs.length) { el.innerHTML = ""; return; }
  el.innerHTML = `<div class="sec-head"><h3>Recent searches</h3><span>${state.runs.length} saved</span></div>
    <div class="recent-grid">${runs.map((r) => `
      <a class="card r-card" href="#/run/${encodeURIComponent(r.id)}">
        <div class="r-top"><span class="t">${esc(r.seeds.join(", "))}</span><span class="cc">${esc(r.country)}</span></div>
        <div class="r-spark">${r.season ? spark(r.season, 300, 36).replace('width="300" height="36"', 'preserveAspectRatio="none"') : '<span class="r-none">Ideas only · run again for volumes</span>'}</div>
        <div class="r-stats"><span><b>${fmt.format(r.keywords)}</b> keywords</span>${r.total_volume ? `<span><b>${fmtC.format(r.total_volume)}</b> volume</span>` : ""}<span>${ago(r.created)}</span></div>
      </a>`).join("")}</div>`;
}

/* ================================================================ home / form */
const seedInput = $("#seedInput");
function renderChips() {
  $("#chips").innerHTML = state.seeds.map((s, i) => `<span class="chip">${esc(s)}<button type="button" data-i="${i}" aria-label="Remove ${esc(s)}">${icon.x}</button></span>`).join("")
    + (state.seeds.length > 1 ? `<button type="button" class="chip-clear" data-clear title="Remove all seeds">Clear all</button>` : "");
  seedInput.placeholder = state.seeds.length ? "Add another seed…" : "Enter a seed keyword, e.g. corporate gifting";
  $("#examples").innerHTML = state.seeds.length > 1 ? "" : state.runs.length > 2
    ? `<span class="tip">Tip: several narrow seeds beat one broad word. Separate them with commas, e.g. <em>fractional cfo, fractional cmo, fractional coo</em></span>`
    : `<span>Try</span>${EXAMPLES.map((x) => `<button type="button" data-ex="${esc(x)}">${esc(x)}</button>`).join("")}`;
  updateCost();
}

/* Remember the last country, language and options between visits (per browser). */
const PREF_FIELDS = ["country", "lang", "minVol", "kdLimit", "useAc", "useDeep", "useSerp", "useCache", "strict", "exclude"];
function savePrefs() {
  const p = { mode: state.mode };
  for (const id of PREF_FIELDS) { const el = $("#" + id); if (el) p[id] = el.type === "checkbox" ? el.checked : el.value; }
  try { localStorage.setItem("kl-prefs", JSON.stringify(p)); } catch {}
}
function loadPrefs() {
  let p = {};
  try { p = JSON.parse(localStorage.getItem("kl-prefs") || "{}"); } catch {}
  for (const id of PREF_FIELDS) {
    const el = $("#" + id);
    if (!el || p[id] === undefined) continue;
    if (el.type === "checkbox") el.checked = !!p[id];
    else if (el.tagName !== "SELECT" || [...el.options].some((o) => o.value === p[id])) el.value = p[id];
  }
  return p;
}
for (const id of PREF_FIELDS) $("#" + id)?.addEventListener("change", savePrefs);
function addSeeds(text) {
  for (const p of text.split(/[\n,;]+/).map((s) => s.trim().toLowerCase()).filter(Boolean))
    if (!state.seeds.includes(p) && state.seeds.length < 20) state.seeds.push(p);
  renderChips();
}
seedInput.addEventListener("keydown", (e) => {
  const text = seedInput.value.trim();
  // Comma always makes a chip. Enter makes a chip once there's already one; with no chips it submits.
  if (text && (e.key === "," || (e.key === "Enter" && state.seeds.length))) {
    e.preventDefault(); addSeeds(text); seedInput.value = "";
  } else if (e.key === "Backspace" && !seedInput.value && state.seeds.length) { state.seeds.pop(); renderChips(); }
});
seedInput.addEventListener("paste", (e) => { const t = e.clipboardData.getData("text"); if (/[\n,;]/.test(t)) { e.preventDefault(); addSeeds(t); } });
seedInput.addEventListener("input", updateCost);
seedInput.addEventListener("focus", () => $("#seedBox").classList.add("focus"));
seedInput.addEventListener("blur", () => $("#seedBox").classList.remove("focus"));
$("#seedBox").addEventListener("click", (e) => {
  if (e.target.closest("#goBtn")) return;
  const b = e.target.closest("button[data-i]");
  if (b) { state.seeds.splice(+b.dataset.i, 1); renderChips(); }
  if (e.target.closest("[data-clear]")) { state.seeds = []; renderChips(); }
  seedInput.focus();
});
$("#examples").addEventListener("click", (e) => { const b = e.target.closest("[data-ex]"); if (b) { addSeeds(b.dataset.ex); seedInput.focus(); } });
$("#optBtn").addEventListener("click", () => {
  const o = $("#options"), open = o.hidden;
  o.hidden = !open; $("#optBtn").setAttribute("aria-expanded", open);
});

function setMode(m) {
  state.mode = m;
  for (const b of $("#mode").children) { b.classList.toggle("on", b.dataset.v === m); b.setAttribute("aria-checked", b.dataset.v === m); }
  for (const id of ["limit", "depth"]) $("#" + id).disabled = m !== "paid";
  updateCost();
  savePrefs();
}
$("#mode").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b && !b.disabled) setMode(b.dataset.v); });

function updateCost() {
  if (!state.config) return;
  const { backend, sources } = state.config;
  const kdN = sources.serp_kd && $("#useSerp").checked ? +$("#kdLimit").value || 0 : 0;
  const free = [sources.google_ads && "Google Ads volumes", kdN && `difficulty for the top ${kdN}`].filter(Boolean);
  let html;
  if (state.mode === "paid" && backend.notice) {
    html = `<span class="dot warn"></span><span><b>Trial limits.</b> ${esc(backend.notice)}</span>`;
  } else if (state.mode === "paid") {
    const seeds = Math.max(1, state.seeds.length + (seedInput.value.trim() ? 1 : 0));
    const est = seeds * (+$("#limit").value || 200) * (+$("#depth").value ? 2 : 1) * (backend.per_keyword_usd || 0.003);
    const left = backend.credit ? ` · $${backend.credit.left.toFixed(2)} credit left` : "";
    html = `<span class="dot on"></span><span>Adds DataForSEO ideas and KD via Apify · <b>up to ≈ $${est.toFixed(2)}</b>${left}</span>`;
  } else {
    html = `<span class="dot on"></span><span><b>$0</b> · Autocomplete${free.length ? " + " + free.join(" + ") : " ideas only"}</span>`;
  }
  $("#costHint").innerHTML = html;
}
for (const id of ["limit", "depth", "useSerp", "kdLimit"]) $("#" + id).addEventListener("input", updateCost);

function showHome(prefill) {
  show("home");
  if (prefill) {
    state.seeds = [...prefill.seeds]; // replaces the previous chips (use "Clear all" to start over)
    $("#country").value = prefill.country;
    $("#lang").value = prefill.lang;
    if (prefill.limit) $("#limit").value = prefill.limit;
    if (prefill.strict !== undefined) $("#strict").checked = !!prefill.strict;
    if (Array.isArray(prefill.exclude)) $("#exclude").value = prefill.exclude.join(", ");
    if (state.config.backend.paid) setMode(prefill.backend && prefill.backend !== "free" && prefill.paid ? "paid" : "free");
  }
  renderChips();
  setTimeout(() => seedInput.focus(), 40);
}

$("#form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (seedInput.value.trim()) { addSeeds(seedInput.value); seedInput.value = ""; }
  if (!state.seeds.length) { seedInput.focus(); toast("Type a seed keyword first"); return; }
  const btn = $("#goBtn");
  btn.disabled = true;
  try {
    const body = {
      seeds: state.seeds, country: $("#country").value || "in", lang: $("#lang").value || "en", free: state.mode !== "paid",
      limit: +$("#limit").value || 200, depth: +$("#depth").value, min_volume: +$("#minVol").value || 0,
      autocomplete: $("#useAc").checked, deep: $("#useDeep").checked, no_cache: !$("#useCache").checked,
      serp_kd: $("#useSerp").checked, kd_limit: +$("#kdLimit").value || 0,
      strict: $("#strict").checked, exclude: $("#exclude").value.split(/[,\n]+/).map((s) => s.trim().toLowerCase()).filter(Boolean),
    };
    savePrefs();
    const { job } = await api("/api/research", { method: "POST", body: JSON.stringify(body) });
    state.jobSeeds = [...state.seeds];
    location.hash = "#/job/" + job;
  } catch (err) { toast(err.message); } finally { btn.disabled = false; }
});

/* ================================================================ job progress */
/* The browser drives the pipeline: one POST per step, so each server request stays short
   (fits serverless time limits). Reloading the page resumes from the next step. */
async function showJob(id) {
  show("job");
  state.stepTimes = {};
  state.activeJob = id;
  $("#jobTitle").textContent = (state.jobSeeds || []).join(", ") || "Keyword research";
  $("#jobEyebrow").textContent = "Researching";
  $("#jobActions").innerHTML = "";
  $("#console").innerHTML = "";
  $("#steps").innerHTML = "";
  $(".job-err")?.remove();
  $(".job .progress").classList.add("indet");
  let job;
  try { job = await api("/api/jobs/" + id); } catch {
    $("#jobEyebrow").textContent = "Not found";
    $("#jobTitle").textContent = "This search is no longer available";
    $(".job .progress").classList.remove("indet");
    $("#jobActions").innerHTML = '<a class="btn" href="#/">Back to search</a>';
    return;
  }
  state.poll = setInterval(() => { if (job) $("#jobTime").textContent = `${Math.round(Date.now() / 1000 - job.started)}s`; }, 1000);
  const alive = () => state.activeJob === id && !$("#view-job").hidden;
  while (job.status === "running" && alive()) {
    renderJob({ ...job, step: job.steps[job.next] });
    try { job = await api(`/api/jobs/${id}/step`, { method: "POST" }); }
    catch (e) { job = { ...job, status: "error", error: e.message }; }
  }
  if (!alive()) return;
  clearInterval(state.poll);
  renderJob(job);
  if (job.status === "done") {
    const target = "#/run/" + encodeURIComponent(job.run_id);
    $("#jobActions").innerHTML = `<a class="btn btn-ink" href="${target}">Open results →</a>`;
    try { await loadRuns(); } catch {}
    location.replace(target);
    // Belt and braces: if the hash change didn't take us there, open the results directly.
    setTimeout(() => { if (!$("#view-job").hidden && state.activeJob === id) showRun(job.run_id); }, 1000);
  }
}

function renderJob(job) {
  $("#jobTitle").textContent = job.seeds.join(", ");
  const now = Date.now() / 1000;
  if (job.step && !state.stepTimes[job.step]) state.stepTimes[job.step] = now;
  const cur = job.steps.indexOf(job.step), done = job.status === "done";
  const nDone = done ? job.steps.length : Math.max(0, cur);
  const bar = $(".job .progress");
  bar.classList.toggle("indet", !done && cur < 0);
  $("#jobBar").style.width = `${((nDone + (done ? 0 : 0.5)) / job.steps.length) * 100}%`;
  $("#steps").innerHTML = job.steps.map((s, i) => {
    const isDone = done || i < cur, active = job.status === "running" && i === cur;
    const [t, d] = STEP_INFO[s] || [s, ""];
    const t0 = state.stepTimes[s], t1 = state.stepTimes[job.steps[i + 1]] || (done ? job.finished || now : null);
    const dur = isDone && t0 && t1 ? `${Math.max(0.1, t1 - t0).toFixed(1)}s` : "";
    return `<li class="step ${isDone ? "done" : active ? "active" : ""}"><span class="ic">${isDone ? "✓" : active ? "" : i + 1}</span>
      <div><div class="st">${t}</div><div class="sd">${d}</div></div><span class="dur">${dur}</span></li>`;
  }).join("");
  const c = $("#console"), atBottom = c.scrollHeight - c.scrollTop - c.clientHeight < 30;
  c.innerHTML = job.log.map((l) => `<div class="${/^\s*!|Error/.test(l.msg) ? "warn" : ""}"><span class="t">${l.t.toFixed(1).padStart(5)}s</span>${esc(l.msg)}</div>`).join("") || '<span class="muted">Starting…</span>';
  if (atBottom) c.scrollTop = c.scrollHeight;
  $("#jobTime").textContent = `${Math.round(now - job.started)}s`;
  if (job.status === "running") $("#jobEyebrow").textContent = `Researching · step ${Math.min(cur + 1, job.steps.length) || 1} of ${job.steps.length}`;
  if (done) { $("#jobEyebrow").textContent = "Done"; $("#jobBar").style.width = "100%"; }
  if (job.status === "error") {
    $("#jobEyebrow").textContent = "Something went wrong";
    bar.classList.remove("indet");
    if (!$(".job-err")) $(".job .progress").insertAdjacentHTML("afterend", `<div class="job-err">${esc(job.error)}</div>`);
    $("#jobActions").innerHTML = '<a class="btn" href="#/">Back to search</a>';
  }
}

/* ================================================================ run view */
async function showRun(id, tab) {
  show("run");
  let data = state.runCache.get(id);
  if (!data) {
    $("#body").innerHTML = '<div class="empty">Loading…</div>';
    try { data = await api("/api/runs/" + encodeURIComponent(id)); }
    catch { $("#body").innerHTML = '<div class="empty"><b>Search not found</b>It may have been deleted.</div>'; return; }
    for (const r of data.rows) r.difficulty = kdLabel(r.kd); // older searches stored the old label names
    state.runCache.set(id, data);
  }
  if (state.run !== data) {
    state.run = data;
    state.tab = "keywords";
    state.sort = hasMetrics() ? { key: "volume", dir: "desc" } : { key: "keyword", dir: "asc" };
    state.f = freshFilters();
    for (const i of ["fQ", "fEx", "fVmin", "fVmax"]) $("#" + i).value = "";
    state.selected.clear();
    state.shown = PAGE;
  }
  if (["keywords", "clusters", "questions"].includes(tab)) state.tab = tab;
  renderRun();
}
const hasMetrics = () => state.run.rows.some((r) => r.volume != null);

function renderRun() {
  const { meta } = state.run;
  const lang = (state.config.languages.find((l) => l.code === meta.lang) || {}).name || meta.lang;
  const date = new Date(meta.created).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const tags = [`<span class="tag"><span class="cc">${esc(meta.country)}</span>${esc(meta.country_name)}</span>`, `<span class="tag">${esc(lang)}</span>`];
  for (const s of (meta.backend_label || "").split(" + ")) if (s) tags.push(`<span class="tag src">${esc(s)}</span>`);
  if (meta.paid && meta.spent_usd > 0) tags.push(`<span class="tag">$${meta.spent_usd.toFixed(2)}</span>`);
  tags.push(`<span>${esc(date)}</span>`);
  $("#runMeta").innerHTML = tags.join("");
  $("#runTitle").textContent = meta.seeds[0];
  $("#runSeeds").innerHTML = meta.seeds.slice(1).map((s) => `<span>+ ${esc(s)}</span>`).join("");
  $("#xlsxBtn").href = `/api/runs/${encodeURIComponent(meta.id)}/xlsx`;

  const banners = [];
  if (!hasMetrics()) banners.push(`<div class="banner info">${icon.info}<div><b>Ideas only.</b> This search ran before volumes were connected. Click <b>Edit search</b> and run it again for volume, difficulty and trends.</div></div>`);
  for (const w of meta.warnings || []) banners.push(`<div class="banner warn">${icon.warn}<div>${esc(w)}</div></div>`);
  const cleaned = [meta.offtopic_removed && `left out <b>${fmt.format(meta.offtopic_removed)}</b> off-topic keywords${meta.strict ? " (no seed words, or an excluded word)" : ""}`,
                   meta.merged && `merged <b>${fmt.format(meta.merged)}</b> near-duplicates (same words, same volume)`].filter(Boolean);
  if (cleaned.length) banners.push(`<div class="banner note">${icon.filter}<div>Cleaned up: ${cleaned.join(" and ")}. Change this under <b>Edit search → Options</b>.</div></div>`);
  $("#banners").innerHTML = banners.join("");

  renderKpis();
  renderCharts();
  for (const el of $$(".metric")) el.hidden = !hasMetrics();
  renderFilterChips();
  renderBody();
}

function renderKpis() {
  const { meta, rows } = state.run, m = hasMetrics();
  const season = seasonTotals(state.run);
  const tiles = [];
  tiles.push(`<div class="card kpi"><div class="k">Keywords</div><div class="v">${fmt.format(meta.keywords)}</div>
    <div class="s">${m ? `<b>${fmt.format(meta.with_volume)}</b> with volume · ` : ""}<b>${fmt.format(meta.questions)}</b> questions</div></div>`);
  if (m) {
    let sub = "Combined across all keywords";
    if (season) {
      const labels = monthLabels(meta), t = season.tot, peak = t.indexOf(Math.max(...t)), avg = t.reduce((a, b) => a + b, 0) / 12;
      sub = `Peaks in <b>${labels[peak].short}</b> at ${(t[peak] / avg).toFixed(1)}× the monthly average`;
    }
    tiles.push(`<div class="card kpi"><div class="k">Monthly search volume</div><div class="v">${fmtC.format(meta.total_volume)}</div><div class="s">${sub}</div></div>`);
    const scored = rows.filter((r) => r.kd != null);
    const counts = KD_LEVELS.map((l) => scored.filter((r) => r.difficulty === l.name).length);
    const tot = counts.reduce((a, b) => a + b, 0);
    tiles.push(`<div class="card kpi"><div class="k">Average difficulty${tot ? `<span class="muted">· ${fmt.format(tot)} scored</span>` : ""}</div>
      <div class="v">${meta.avg_kd == null ? "—" : `${ring(meta.avg_kd, { lg: true })}<span>${kdLabel(meta.avg_kd)}</span>`}</div>
      ${tot ? `<div class="seg" role="img" aria-label="Difficulty distribution">${counts.map((c, i) => c ? `<i style="flex:${c};background:${KD_LEVELS[i].c}" title="${KD_LEVELS[i].name}: ${c}"></i>` : "").join("")}</div>
      <div class="seg-legend">${KD_LEVELS.map((l, i) => `<span style="--c:${l.c}">${l.name} <b>${counts[i]}</b></span>`).join("")}</div>` : ""}</div>`);
  } else {
    tiles.push(`<div class="card kpi"><div class="k">Monthly search volume</div><div class="v">—</div><div class="s">Not measured in this search</div></div>`);
    tiles.push(`<div class="card kpi"><div class="k">Average difficulty</div><div class="v">—</div><div class="s">Not measured in this search</div></div>`);
  }
  const groups = clusterGroups(rows);
  const big = groups[0];
  tiles.push(`<div class="card kpi"><div class="k">Topic clusters</div><div class="v">${fmt.format(meta.clusters)}</div>
    <div class="s">${big ? `Largest: <b>${esc(big.head)}</b>` : ""}</div></div>`);
  $("#kpis").innerHTML = tiles.join("");
}

function renderCharts() {
  if (!state.run) return;
  const { meta, rows } = state.run;
  const season = seasonTotals(state.run), sc = $("#seasonCard"), mc = $("#mapCard");
  if (!hasMetrics()) { sc.innerHTML = ""; mc.innerHTML = ""; return; }
  if (season) {
    const labels = monthLabels(meta), t = season.tot, avg = t.reduce((a, b) => a + b, 0) / 12;
    sc.innerHTML = `<div class="c-head"><div><h3>Search demand by month</h3><p>${fmt.format(season.n)} keywords combined · ${labels[0].long} – ${labels[11].long}</p></div>
      <div class="c-note">Monthly average<b>${fmtC.format(avg)}</b></div></div><div class="plot" id="seasonPlot"></div>`;
    drawSeason($("#seasonPlot"), t, labels);
  } else sc.innerHTML = `<div class="c-head"><div><h3>Search demand by month</h3><p>No monthly data in this search</p></div></div><div class="c-empty">Trend data comes from Google Ads.</div>`;
  const pts = rows.filter((r) => r.kd != null && r.volume > 0);
  if (pts.length >= 3) {
    const easy = pts.filter((p) => p.kd < 30).length;
    mc.innerHTML = `<div class="c-head"><div><h3>Opportunity map</h3><p>Volume vs. difficulty · ${fmt.format(pts.length)} scored keywords · click a dot</p></div>
      <div class="c-note">Low competition<b>${fmt.format(easy)}</b></div></div><div class="plot" id="mapPlot"></div>`;
    drawMap($("#mapPlot"), pts);
  } else mc.innerHTML = `<div class="c-head"><div><h3>Opportunity map</h3><p>Volume vs. difficulty</p></div></div><div class="c-empty">Difficulty wasn't scored in this search. Turn on in-house difficulty under Options.</div>`;
}
const chartsRO = new ResizeObserver(debounce(() => { if (!$("#view-run").hidden) renderCharts(); }, 120));
chartsRO.observe($("#charts"));
new ResizeObserver(debounce(() => { if (!$("#view-rank").hidden && rk.p) drawRankCharts(); }, 120)).observe($("#view-rank"));

/* ================================================================ filters */
function renderFilterChips() {
  const rows = state.run.rows;
  $("#fKd").innerHTML = hasMetrics() ? KD_LEVELS.map((l) =>
    `<button class="f-chip ${state.f.kd.has(l.name) ? "on" : ""}" data-kd="${l.name}" title="KD ${l.range}"><span class="sw" style="--c:${l.c}"></span>${l.name}</button>`).join("") : "";
  $("#fIntent").innerHTML = Object.entries(INTENTS).filter(([k]) => rows.some((r) => r.intent === k)).map(([k, v]) =>
    `<button class="f-chip ${state.f.intent.has(k) ? "on" : ""}" data-intent="${k}"><span class="sw" style="--c:${v.c}"></span>${v.label}</button>`).join("");
  $("#fCluster").innerHTML = state.f.cluster ? `<span class="cluster-pill">${icon.filter} ${esc(state.f.cluster)}<button data-clear-cluster aria-label="Clear cluster filter">${icon.x}</button></span>` : "";
  const f = state.f;
  $("#fReset").hidden = !(f.q || f.ex || f.vmin || f.vmax || f.kd.size || f.intent.size || f.cluster);
}
$("#filters").addEventListener("click", (e) => {
  const kd = e.target.closest("[data-kd]"), it = e.target.closest("[data-intent]");
  if (kd) toggleSet(state.f.kd, kd.dataset.kd);
  else if (it) toggleSet(state.f.intent, it.dataset.intent);
  else if (e.target.closest("[data-clear-cluster]")) state.f.cluster = null;
  else if (e.target.closest("#fReset")) { state.f = freshFilters(); for (const i of ["fQ", "fEx", "fVmin", "fVmax"]) $("#" + i).value = ""; }
  else return;
  state.shown = PAGE; renderFilterChips(); renderBody();
});
const toggleSet = (s, v) => (s.has(v) ? s.delete(v) : s.add(v));
const onFilterInput = debounce(() => {
  state.f.q = $("#fQ").value.trim().toLowerCase(); state.f.ex = $("#fEx").value.trim().toLowerCase();
  state.f.vmin = $("#fVmin").value; state.f.vmax = $("#fVmax").value;
  state.shown = PAGE; renderFilterChips(); renderBody();
});
for (const i of ["fQ", "fEx", "fVmin", "fVmax"]) $("#" + i).addEventListener("input", onFilterInput);

function filtered({ questionsOnly = false, ignoreCluster = false } = {}) {
  const f = state.f, inc = f.q.split(/\s+/).filter(Boolean), exc = f.ex.split(/[\s,]+/).filter(Boolean);
  return state.run.rows.filter((r) =>
    (!questionsOnly || r.question) && inc.every((w) => r.keyword.includes(w)) && !exc.some((w) => r.keyword.includes(w)) &&
    (f.vmin === "" || (r.volume != null && r.volume >= +f.vmin)) && (f.vmax === "" || (r.volume ?? 0) <= +f.vmax) &&
    (!f.kd.size || f.kd.has(r.difficulty)) && (!f.intent.size || f.intent.has(r.intent)) &&
    (ignoreCluster || !f.cluster || r.cluster === f.cluster));
}
function sorted(rows) {
  const { key, dir } = state.sort, m = dir === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = a[key], y = b[key];
    if (x == null && y == null) return a.keyword.localeCompare(b.keyword);
    if (x == null) return 1;
    if (y == null) return -1;
    if (typeof x === "string") return m * x.localeCompare(y) || a.keyword.localeCompare(b.keyword);
    return m * (x - y) || a.keyword.localeCompare(b.keyword);
  });
}
function clusterGroups(rows) {
  const g = new Map();
  for (const r of rows) { if (!g.has(r.cluster)) g.set(r.cluster, []); g.get(r.cluster).push(r); }
  return [...g.entries()].map(([head, members]) => {
    const kds = members.filter((m) => m.kd != null).map((m) => m.kd);
    return { head, members: members.sort((a, b) => (b.volume ?? -1) - (a.volume ?? -1)), volume: members.reduce((s, m) => s + (m.volume || 0), 0),
      kd: kds.length ? Math.round(kds.reduce((a, b) => a + b, 0) / kds.length) : null };
  }).sort((a, b) => b.volume - a.volume || b.members.length - a.members.length || a.head.localeCompare(b.head));
}

/* ================================================================ tabs + body */
function renderTabs() {
  const n = { keywords: filtered().length, clusters: clusterGroups(filtered({ ignoreCluster: true })).length, questions: filtered({ questionsOnly: true }).length };
  const labels = { keywords: "Keywords", clusters: "Clusters", questions: "Questions" };
  $("#tabs").innerHTML = Object.keys(labels).map((t) =>
    `<button class="tab ${state.tab === t ? "on" : ""}" data-tab="${t}" role="tab" aria-selected="${state.tab === t}">${labels[t]}<span class="n">${fmt.format(n[t])}</span></button>`).join("");
}
$("#tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-tab]");
  if (!b) return;
  state.tab = b.dataset.tab; state.shown = PAGE;
  history.replaceState(null, "", `#/run/${encodeURIComponent(state.run.meta.id)}/${state.tab}`);
  renderBody();
});
function renderBody() {
  renderTabs();
  if (state.tab === "clusters") renderClusters(); else renderTable(state.tab === "questions");
  renderSelection();
}

function columns() {
  const m = hasMetrics(), rows = state.run.rows;
  return [
    { key: "keyword", label: "Keyword", cls: "kw", sort: true },
    m && { key: "intent", label: "Intent", sort: true },
    m && { key: "volume", label: "Volume", cls: "r", sort: true, first: "desc" },
    m && { key: "kd", label: "Competition", sort: true, first: "asc", tip: KD_NOTE + " Click Score on a row, or tick rows and use Score in the bar below, to score more." },
    m && { key: "cpc", label: "CPC", cls: "r", sort: true, first: "desc" },
    m && { key: "opportunity", label: "Opp.", cls: "r", sort: true, first: "desc", tip: "Volume ÷ (KD + 10). Higher = more traffic per unit of difficulty." },
    m && rows.some((r) => r.trend?.length) && { key: "trend", label: "12-mo trend", cls: "c" },
    rows.some((r) => r.serp_top) && { key: "serp_top", label: "Ranking now" },
    { key: "cluster", label: "Cluster", sort: true },
    !m && { key: "source", label: "Source" },
  ].filter(Boolean);
}
function cell(c, r, maxVol) {
  const { meta } = state.run;
  switch (c.key) {
    case "keyword":
      return `<div class="kw-cell"><span class="kw-text">${esc(r.keyword)}</span>${r.question && state.tab !== "questions" ? '<span class="q-tag">Q</span>' : ""}${r.variants?.length ? `<span class="var-tag" title="Also searched as: ${esc(r.variants.join(", "))}">+${r.variants.length}</span>` : ""}
        <span class="kw-tools"><button class="mini" data-copy="${esc(r.keyword)}" title="Copy">${icon.copy}</button><a class="mini" href="${googleUrl(r.keyword, meta)}" target="_blank" rel="noopener" title="Open Google results">${icon.ext}</a></span></div>`;
    case "intent": return r.intent ? `<span class="intent" style="--c:${INTENTS[r.intent]?.c || "var(--text-3)"}">${INTENTS[r.intent]?.label || esc(r.intent)}</span>` : '<span class="muted">—</span>';
    case "volume": return r.volume == null ? '<span class="muted">—</span>' :
      `<span class="vol"><span class="num">${fmt.format(r.volume)}</span><span class="vb"><i style="width:${Math.max(3, Math.sqrt(r.volume / maxVol) * 100)}%"></i></span></span>`;
    case "kd": return r.kd == null
      ? (state.config.sources.serp_kd ? `<button class="score-btn" data-score="${esc(r.keyword)}" title="Score competition for this keyword (1 Serper search)">Score</button>` : '<span class="muted">—</span>')
      : `<span class="kd">${ring(r.kd, { est: r.kd_source === "serp" })}<small>${r.difficulty}</small></span>`;
    case "cpc": return r.cpc == null ? '<span class="muted">—</span>' : `<span class="num">$${r.cpc.toFixed(2)}</span>`;
    case "opportunity": return r.opportunity == null ? '<span class="muted">—</span>' : `<span class="num">${fmt.format(Math.round(r.opportunity))}</span>`;
    case "trend": return spark(r.trend);
    case "serp_top": return r.serp_top ? `<span class="favs" title="${esc(r.serp_top.join(", "))}">${r.serp_top.slice(0, 3).map((d) => `<img src="${favicon(d)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`).join("")}<span>${esc(r.serp_top[0])}</span></span>` : '<span class="muted">—</span>';
    case "cluster": return `<button class="cl-link" data-cluster="${esc(r.cluster)}" title="Show the “${esc(r.cluster)}” cluster">${esc(r.cluster)}</button>`;
    case "source": return `<span class="src-t">${esc(r.source)}</span>`;
  }
  return "";
}
function renderTable(questionsOnly) {
  const rows = sorted(filtered({ questionsOnly }));
  state.visible = rows;
  if (!rows.length) { $("#body").innerHTML = `<div class="empty"><b>No keywords match</b>Try loosening the filters.</div>`; return; }
  const cols = columns(), maxVol = Math.max(1, ...state.run.rows.map((r) => r.volume || 0));
  const page = rows.slice(0, state.shown), allSel = page.every((r) => state.selected.has(r.keyword));
  const head = `<tr><th class="cb"><input type="checkbox" id="selAll" ${allSel ? "checked" : ""} aria-label="Select all shown"></th>${cols.map((c) => {
    const on = state.sort.key === c.key;
    return `<th class="${c.cls || ""} ${c.sort ? "sortable" : ""} ${on ? "sorted" : ""}" ${c.sort ? `data-sort="${c.key}" data-first="${c.first || "asc"}"` : ""} ${c.tip ? `title="${esc(c.tip)}"` : ""}>${c.label}${c.sort ? `<span class="arr">${on && state.sort.dir === "asc" ? "↑" : "↓"}</span>` : ""}</th>`;
  }).join("")}</tr>`;
  const body = page.map((r) => `<tr data-kw="${esc(r.keyword)}" class="${state.selected.has(r.keyword) ? "sel" : ""} ${state.drawerKw === r.keyword ? "open" : ""}">
    <td class="cb"><input type="checkbox" data-sel="${esc(r.keyword)}" ${state.selected.has(r.keyword) ? "checked" : ""} aria-label="Select ${esc(r.keyword)}"></td>
    ${cols.map((c) => `<td class="${c.cls || ""}">${cell(c, r, maxVol)}</td>`).join("")}</tr>`).join("");
  const more = rows.length > state.shown ? `<div><button class="btn btn-sm" data-more>Show ${Math.min(PAGE, rows.length - state.shown)} more</button> <button class="link-btn" data-all>Show all</button></div>` : "<div></div>";
  $("#body").innerHTML = `<div class="table-wrap"><table><thead>${head}</thead><tbody>${body}</tbody></table></div>
    <div class="table-foot"><span>Showing <b>${fmt.format(page.length)}</b> of ${fmt.format(rows.length)}</span>${more}</div>`;
}
function renderClusters() {
  const rows = filtered({ ignoreCluster: true }), groups = clusterGroups(rows);
  state.visible = rows;
  if (!groups.length) { $("#body").innerHTML = `<div class="empty"><b>No clusters match</b>Try loosening the filters.</div>`; return; }
  const page = groups.slice(0, state.shown), m = hasMetrics();
  $("#body").innerHTML = `<div class="cl-grid">${page.map((g) => {
    const top = g.members.slice(0, 5), max = Math.max(1, ...top.map((x) => x.volume || 0));
    return `<div class="cl-card">
      <div class="cl-top"><div><h4>${esc(g.head)}</h4><div class="cl-stats"><span><b>${g.members.length}</b> keyword${g.members.length > 1 ? "s" : ""}</span>${m ? `<span><b>${fmtC.format(g.volume)}</b> / mo</span>` : ""}</div></div>${g.kd != null ? ring(g.kd) : ""}</div>
      <div class="cl-bars">${top.map((x) => `<div class="cl-row"><span title="${esc(x.keyword)}">${esc(x.keyword)}</span>${m ? `<span class="vb"><i style="width:${Math.max(3, ((x.volume || 0) / max) * 100)}%"></i></span><span class="n">${x.volume != null ? fmtC.format(x.volume) : "—"}</span>` : "<span></span><span></span>"}</div>`).join("")}</div>
      <button class="link-btn" data-cluster="${esc(g.head)}">${g.members.length > 5 ? `All ${g.members.length} keywords` : "Open in table"} →</button>
    </div>`;
  }).join("")}</div>
  <div class="table-foot"><span>Showing <b>${fmt.format(page.length)}</b> of ${fmt.format(groups.length)} clusters</span>${groups.length > state.shown ? `<div><button class="btn btn-sm" data-more>Show ${Math.min(PAGE, groups.length - state.shown)} more</button> <button class="link-btn" data-all>Show all</button></div>` : "<div></div>"}</div>`;
}

function filterCluster(name) {
  state.f.cluster = name; state.tab = "keywords"; state.shown = PAGE;
  history.replaceState(null, "", `#/run/${encodeURIComponent(state.run.meta.id)}/keywords`);
  renderFilterChips(); renderBody();
  $(".results").scrollIntoView({ behavior: "smooth", block: "start" });
}
$("#body").addEventListener("click", (e) => {
  const t = e.target;
  const th = t.closest("[data-sort]");
  if (th) {
    const k = th.dataset.sort;
    state.sort = state.sort.key === k ? { key: k, dir: state.sort.dir === "asc" ? "desc" : "asc" } : { key: k, dir: th.dataset.first };
    return renderBody();
  }
  const cp = t.closest("[data-copy]");
  if (cp) return copy(cp.dataset.copy, `Copied “${cp.dataset.copy}”`);
  const sc = t.closest("[data-score]");
  if (sc) return scoreKeywords([sc.dataset.score]);
  const cl = t.closest("[data-cluster]");
  if (cl) return filterCluster(cl.dataset.cluster);
  if (t.closest("[data-more]")) { state.shown += PAGE; return renderBody(); }
  if (t.closest("[data-all]")) { state.shown = Infinity; return renderBody(); }
  if (t.closest("a, input, button, .cb")) return;
  const tr = t.closest("tr[data-kw]");
  if (tr) openDrawer(tr.dataset.kw);
});
$("#body").addEventListener("change", (e) => {
  const t = e.target;
  if (t.id === "selAll") {
    for (const r of state.visible.slice(0, state.shown)) t.checked ? state.selected.add(r.keyword) : state.selected.delete(r.keyword);
    return renderBody();
  }
  if (t.dataset.sel != null) {
    t.checked ? state.selected.add(t.dataset.sel) : state.selected.delete(t.dataset.sel);
    t.closest("tr").classList.toggle("sel", t.checked);
    renderSelection();
  }
});

/* ================================================================ selection bar */
function renderSelection() {
  const n = state.selected.size, el = $("#selbar");
  el.hidden = !n || $("#view-run").hidden;
  const unscored = state.run.rows.filter((r) => state.selected.has(r.keyword) && r.kd == null).length;
  if (n) el.innerHTML = `<span class="n">${fmt.format(n)} selected</span>${unscored && state.config.sources.serp_kd ? `<button data-act="score">Score competition (${unscored})</button>` : ""}<button data-act="track">${icon.track} Track rankings</button><button data-act="copy">Copy</button><button data-act="csv">Export CSV</button><button data-act="clear">Clear</button>`;
}
$("#selbar").addEventListener("click", (e) => {
  const a = e.target.closest("[data-act]")?.dataset.act;
  if (!a || !state.run) return;
  const rows = state.run.rows.filter((r) => state.selected.has(r.keyword));
  if (a === "track") return trackFromResearch(rows.map((r) => r.keyword), state.run.meta);
  if (a === "score") return scoreKeywords(rows.filter((r) => r.kd == null).map((r) => r.keyword));
  if (a === "copy") copy(rows.map((r) => r.keyword).join("\n"), `Copied ${rows.length} keywords`);
  if (a === "csv") downloadCsv(rows, "selected");
  if (a === "clear") { state.selected.clear(); renderBody(); }
});

/* Competition (KD) on demand for chosen keywords: 1 Serper search each, shared cache, saved to the search. */
async function scoreKeywords(keywords) {
  if (!keywords.length) return;
  const run = state.run;
  toast(`Scoring ${keywords.length} keyword${keywords.length > 1 ? "s" : ""}…`);
  try {
    const r = await api(`/api/runs/${encodeURIComponent(run.meta.id)}/kd`, { method: "POST", body: JSON.stringify({ keywords }) });
    const byKw = new Map(r.rows.map((x) => [x.keyword, x]));
    run.rows = run.rows.map((x) => byKw.has(x.keyword) ? { ...x, ...byKw.get(x.keyword), difficulty: kdLabel(byKw.get(x.keyword).kd) } : x);
    Object.assign(run.meta, r.meta);
    const ok = r.rows.filter((x) => x.kd != null).length;
    toast(r.error && !ok ? r.error : `Scored ${ok} of ${keywords.length} · ${r.searches} new Serper search${r.searches === 1 ? "" : "es"}`);
    if (state.run === run) {
      renderKpis(); renderCharts(); renderBody();
      if (state.drawerKw && byKw.has(state.drawerKw)) openDrawer(state.drawerKw);
    }
    state.config.serper = (await api("/api/config")).serper; renderSources();
  } catch (e) { toast(e.message); }
}

/* ================================================================ drawer */
function openDrawer(kw) {
  const r = state.run.rows.find((x) => x.keyword === kw);
  if (!r) return;
  state.drawerKw = kw;
  const { meta } = state.run, labels = monthLabels(meta);
  const sib = state.run.rows.filter((x) => x.cluster === r.cluster && x.keyword !== kw).sort((a, b) => (b.volume ?? -1) - (a.volume ?? -1));
  const stat = (k, v) => `<div class="dr-stat"><div class="k">${k}</div><div class="v">${v}</div></div>`;
  const hasTrend = r.trend && r.trend.length === 12 && r.trend.some((v) => v);
  $("#drawer").innerHTML = `
    <div class="dr-head"><div><div class="eyebrow">${r.question ? "Question · " : ""}${esc(meta.country_name)}</div><h2>${esc(r.keyword)}</h2></div>
      <button class="icon-btn" data-close aria-label="Close">${icon.close}</button></div>
    <div class="dr-body">
      <div class="dr-stats">
        ${stat("Monthly volume", r.volume == null ? "—" : fmt.format(r.volume))}
        ${stat("Competition", r.kd == null
          ? (state.config.sources.serp_kd ? `<button class="btn btn-sm" data-dscore="${esc(r.keyword)}">Score it · 1 search</button>` : "—")
          : `${ring(r.kd, { est: r.kd_source === "serp" })} ${r.difficulty}`)}
        ${stat("Cost per click", r.cpc == null ? "—" : `$${r.cpc.toFixed(2)}`)}
        ${stat("Intent", r.intent ? `<span class="intent" style="--c:${INTENTS[r.intent]?.c};font-size:15px">${INTENTS[r.intent]?.label || esc(r.intent)}</span>` : "—")}
        ${stat("Ad competition", r.competition ? esc(String(r.competition).toLowerCase()).replace(/^./, (c) => c.toUpperCase()) : "—")}
        ${stat("Opportunity", r.opportunity == null ? "—" : fmt.format(Math.round(r.opportunity)))}
      </div>
      ${r.kd != null ? `<div class="rk-var">${icon.info}<span>${esc(KD_NOTE)}</span></div>` : ""}
      ${r.variants?.length ? `<div class="rk-var">${icon.filter}<span>Also searched as: <b>${r.variants.map(esc).join(", ")}</b> (same volume, merged into this row)</span></div>` : ""}
      ${hasTrend ? `<section class="dr-sec"><h4>Search volume by month <span>${labels[0].short} ’${String(labels[0].year).slice(2)} – ${labels[11].short} ’${String(labels[11].year).slice(2)}</span></h4><div class="plot" id="drPlot"></div></section>` : ""}
      ${r.serp_top ? `<section class="dr-sec"><h4>Ranking in Google now <span>top sites</span></h4><ul class="serp-list">${r.serp_top.map((d, i) => `<li><span class="pos">${i + 1}</span><img src="${favicon(d)}" alt="" onerror="this.style.visibility='hidden'"><span class="d">${esc(d)}</span><a class="mini" href="https://${esc(d)}" target="_blank" rel="noopener" title="Open site">${icon.ext}</a></li>`).join("")}</ul></section>` : ""}
      <section class="dr-sec"><h4>Cluster: ${esc(r.cluster)} <span>${sib.length + 1} keywords</span></h4>
        ${sib.length ? `<div class="sib">${sib.slice(0, 14).map((x) => `<button data-open="${esc(x.keyword)}">${esc(x.keyword)}${x.volume ? `<em>${fmtC.format(x.volume)}</em>` : ""}</button>`).join("")}</div>` : '<span class="muted">No other keywords in this cluster.</span>'}
      </section>
      <div class="dr-actions">
        <button class="btn" data-copy="${esc(r.keyword)}">${icon.copy} Copy</button>
        <a class="btn" href="${googleUrl(r.keyword, meta)}" target="_blank" rel="noopener">${icon.ext} Google results</a>
        <button class="btn" data-fcluster="${esc(r.cluster)}">${icon.filter} Filter to cluster</button>
      </div>
    </div>`;
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
  $("#drawerScrim").classList.add("open");
  $$("#body tr.open").forEach((t) => t.classList.remove("open"));
  $(`#body tr[data-kw="${CSS.escape(kw)}"]`)?.classList.add("open");
  if (hasTrend) requestAnimationFrame(() => drawBars($("#drPlot"), r.trend, labels));
}
function closeDrawer() {
  state.drawerKw = null;
  $("#drawer").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  $("#drawerScrim").classList.remove("open");
  $$("#body tr.open").forEach((t) => t.classList.remove("open"));
  hideTip();
}
$("#drawerScrim").addEventListener("click", closeDrawer);
$("#drawer").addEventListener("click", (e) => {
  if (e.target.closest("[data-close]")) return closeDrawer();
  const ds = e.target.closest("[data-dscore]");
  if (ds) { ds.disabled = true; ds.textContent = "Scoring…"; return scoreKeywords([ds.dataset.dscore]); }
  const o = e.target.closest("[data-open]");
  if (o) return openDrawer(o.dataset.open);
  const c = e.target.closest("[data-copy]");
  if (c) return copy(c.dataset.copy, `Copied “${c.dataset.copy}”`);
  const f = e.target.closest("[data-fcluster]");
  if (f) { closeDrawer(); filterCluster(f.dataset.fcluster); }
});

/* ================================================================ run actions */
function downloadCsv(rows, suffix) {
  const cols = ["keyword", "volume", "kd", "difficulty", "cpc", "competition", "intent", "opportunity", "cluster", "trend", "serp_top", "source"];
  const q = (v) => { const s = Array.isArray(v) ? v.join(" ") : v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => q(r[c])).join(","))].join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" }));
  a.download = `${state.run.meta.id}${suffix ? "_" + suffix : ""}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
$("#csvBtn").addEventListener("click", () => {
  const rows = state.tab === "clusters" ? state.visible : sorted(state.visible.length ? state.visible : state.run.rows);
  downloadCsv(rows, state.tab === "keywords" ? "" : state.tab);
  toast(`Exported ${fmt.format(rows.length)} rows`);
});
$("#editBtn").addEventListener("click", () => { const m = state.run.meta; location.hash = "#/"; setTimeout(() => showHome(m), 0); });
$("#delBtn").addEventListener("click", async () => {
  const m = state.run.meta;
  if (!confirm(`Delete the search for “${m.seeds.join(", ")}”? Its Excel file is deleted too.`)) return;
  await api("/api/runs/" + encodeURIComponent(m.id), { method: "DELETE" });
  state.runCache.delete(m.id);
  await loadRuns();
  location.hash = "#/";
  toast("Search deleted");
});

/* ================================================================ rank tracker */
const RK_BUCKETS = [ // same groups as Ahrefs; ordinal blue ramp (validated), "not ranking" neutral
  { key: "top3", label: "#1–3", c: "var(--rk-1)" },
  { key: "top10", label: "#4–10", c: "var(--rk-2)" },
  { key: "top20", label: "#11–20", c: "var(--rk-3)" },
  { key: "top100", label: "#21+", c: "var(--rk-4)" },
  { key: "none", label: "Not ranking", c: "var(--rk-none)" },
];
const rk = { projects: null, p: null, sort: { key: "position", dir: "asc" }, f: { q: "", bucket: null, move: null }, shown: PAGE, sel: new Set(), checking: false };
const weekLabel = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const bucketOf = (p) => p == null ? "none" : p <= 3 ? "top3" : p <= 10 ? "top10" : p <= 20 ? "top20" : "top100";
// A keyword that was never checked (or whose check failed) is NOT "not ranking": keep them apart everywhere.
const kwBucket = (k) => !k.checked_on ? "unchecked" : bucketOf(k.position);
const creditsPerKw = (depth) => 3 + Math.max(0, depth / 10 - 1); // page 1 sampled 3x, deeper pages once
const pathOf = (u) => { try { const x = new URL(u); return (x.pathname + x.search) || "/"; } catch { return u || ""; } };

function moveOf(k) {
  if (!k.has_prev) return null;
  if (k.prev == null && k.position == null) return null;
  if (k.prev == null) return { kind: "new" };
  if (k.position == null) return { kind: "lost" };
  const d = k.prev - k.position;
  return d === 0 ? null : { kind: d > 0 ? "up" : "down", d: Math.abs(d) };
}
function deltaChip(m) {
  if (!m) return '<span class="dl flat">–</span>';
  if (m.kind === "new") return '<span class="dl up">New</span>';
  if (m.kind === "lost") return '<span class="dl down">Lost</span>';
  return `<span class="dl ${m.kind}">${m.kind === "up" ? "▲" : "▼"} ${m.d}</span>`;
}
function kpiDelta(cur, prev, { lowerBetter = false, suffix = "", digits = 0 } = {}) {
  if (cur == null || prev == null) return "";
  const d = cur - prev;
  if (Math.abs(d) < 0.05) return '<span class="dl flat">no change</span>';
  const good = lowerBetter ? d < 0 : d > 0; // arrow shows better/worse (like Ahrefs), not the raw sign
  return `<span class="dl ${good ? "up" : "down"}" title="${d > 0 ? "+" : "−"}${Math.abs(d).toFixed(digits)} vs previous week">${good ? "▲" : "▼"} ${Math.abs(d).toFixed(digits)}${suffix}</span>`;
}

async function loadProjects() {
  try { rk.projects = await api("/api/rank/projects"); } catch (e) { rk.projects = []; rk.error = e.message; }
  return rk.projects;
}

async function showRank(id) {
  show("rank");
  const root = $("#rankRoot");
  if (state.config.storage !== "postgres") {
    root.innerHTML = `<div class="card rk-empty"><h2>Rank tracker needs the database</h2><p>Set <code>DATABASE_URL</code> to a Postgres (Neon) database, then run <code>python migrate.py</code>.</p></div>`;
    return;
  }
  if (id === "new") {
    if (!rk.projects) loadProjects().then(renderHistory);
    return rankNewForm(state.rankPrefill || {});
  }
  if (id) return rankProject(decodeURIComponent(id));
  root.innerHTML = '<div class="empty">Loading…</div>';
  await loadProjects();
  renderHistory();
  rankHome();
}

function rankHome() {
  const root = $("#rankRoot"), ps = rk.projects || [];
  const head = `<header class="run-head"><div class="run-title"><div class="crumbs"><span class="tag">Weekly Google positions</span></div><h1>Rank tracker</h1></div>
    <div class="run-actions"><a class="btn btn-ink" href="#/rank/new">${icon.plus} New project</a></div></header>`;
  if (!ps.length) {
    root.innerHTML = head + `<div class="card rk-empty">
      <div class="rk-empty-ic"><svg viewBox="0 0 20 20" width="22" height="22"><path d="M3.5 15.5h13M5.5 12.5l3-3.5 2.5 2 4-5" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
      <h2>Track where you rank on Google</h2>
      <p>Add your domain and the keywords you care about. Positions are checked every week, with your competitors alongside, so you can see what moved and why.</p>
      <a class="btn btn-ink" href="#/rank/new">${icon.plus} Create your first project</a></div>`;
    return;
  }
  root.innerHTML = head + `<div class="rk-grid">${ps.map((p) => {
    const s = p.summary, pv = p.previous;
    const vis = (p.timeline || []).map((t) => t.visibility);
    return `<a class="card rk-card" href="#/rank/${encodeURIComponent(p.id)}">
      <div class="rk-card-top"><img src="${favicon(p.domain)}" alt="" onerror="this.style.visibility='hidden'"><div><div class="t">${esc(p.name)}</div><div class="d">${esc(p.domain)}</div></div><span class="cc">${esc(p.country)}</span></div>
      <div class="rk-card-stats">
        <div><span>Visibility</span><b>${s ? s.visibility + "%" : "—"}</b>${s && pv ? kpiDelta(s.visibility, pv.visibility, { suffix: "", digits: 1 }) : ""}</div>
        <div><span>Avg. position</span><b>${s && s.avg != null ? s.avg : "—"}</b>${s && pv ? kpiDelta(s.avg, pv.avg, { lowerBetter: true, digits: 1 }) : ""}</div>
        <div><span>Top 10</span><b>${s ? s.top10 : "—"}</b>${s && pv ? kpiDelta(s.top10, pv.top10) : ""}</div>
      </div>
      <div class="r-spark">${vis.length > 1 ? spark(vis, 300, 36).replace('width="300" height="36"', 'preserveAspectRatio="none"') : ""}</div>
      <div class="r-stats"><span><b>${fmt.format(p.keywords)}</b> keywords${p.unchecked ? ` · ${p.unchecked} not checked` : ""}</span>${p.site?.length ? `<span>DR <b>${p.site.at(-1).dr ?? "—"}</b></span>` : ""}<span>${p.last_checked ? "checked " + ago(p.last_checked) : "not checked yet"}</span></div>
    </a>`;
  }).join("")}</div>`;
}

/* ---------------------------------------------------------------- new project */
function rankNewForm(pre) {
  state.rankPrefill = null;
  const kws = (pre.keywords || []).join("\n");
  $("#rankRoot").innerHTML = `
    <header class="run-head"><div class="run-title"><div class="crumbs"><a class="tag" href="#/rank">← Rank tracker</a></div><h1>New project</h1></div></header>
    <form class="card rk-form" id="rkForm" autocomplete="off">
      <div class="rk-form-grid">
        <label class="field"><span>Your domain</span><input class="input" name="domain" placeholder="example.com" required value="${esc(pre.domain || "")}"></label>
        <label class="field"><span>Project name <em>optional</em></span><input class="input" name="name" placeholder="e.g. Main site, India" value="${esc(pre.name || "")}"></label>
        <label class="field"><span>Country</span><span class="select"><select name="country">${state.config.countries.map((c) => `<option value="${c.code}" ${c.code === (pre.country || "in") ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></span></label>
        <label class="field"><span>Language</span><span class="select"><select name="lang">${state.config.languages.map((l) => `<option value="${l.code}" ${l.code === (pre.lang || "en") ? "selected" : ""}>${esc(l.name)}</option>`).join("")}</select></span></label>
        <label class="field"><span>City <em>optional</em></span><input class="input" name="location" placeholder="e.g. Mumbai, Maharashtra, India"></label>
        <div class="field"><span>Track positions</span><div class="segmented" id="rkDepth">${[10, 20, 30, 50, 100].map((d) => `<button type="button" data-v="${d}" class="${d === 30 ? "on" : ""}">Top ${d}</button>`).join("")}</div></div>
        <div class="field"><span>Device</span><div class="segmented" id="rkDevice"><button type="button" data-v="desktop" class="on">Desktop</button><button type="button" data-v="mobile">Mobile</button></div></div>
        <label class="field span2"><span>Competitors <em>optional, up to 5, comma-separated</em></span><input class="input" name="competitors" placeholder="competitor-one.com, competitor-two.in"></label>
        <label class="field span2"><span>Keywords <em>one per line</em> <b id="rkKwCount"></b></span><textarea class="input" name="keywords" rows="9" placeholder="corporate gifting&#10;diwali gifts for employees&#10;…">${esc(kws)}</textarea></label>
      </div>
      <div class="form-foot"><div class="cost" id="rkCost"></div><button class="btn btn-ink btn-lg" type="submit" id="rkCreate">Create & run first check</button></div>
    </form>`;
  const form = $("#rkForm");
  let depth = 30, device = "desktop";
  const upd = () => {
    const n = form.keywords.value.split("\n").map((s) => s.trim()).filter(Boolean).length;
    $("#rkKwCount").textContent = n ? `· ${n}` : "";
    const min = n * 3, max = n * creditsPerKw(depth);
    const bal = state.config.serper?.balance;
    $("#rkCost").innerHTML = !n
      ? `<span class="dot"></span><span>Add keywords to see how many Serper searches each weekly check uses</span>`
      : `<span class="dot ${bal != null && bal < max ? "warn" : "on"}"></span><span>Each weekly check uses <b>${fmt.format(min)}–${fmt.format(max)}</b> Serper searches: 3 per keyword ranking on page 1, up to ${creditsPerKw(depth)} for one not in the top ${depth}.
         ${depth >= 50 ? " Top 30 is usually enough and much cheaper." : ""}${bal != null ? ` · <b>${fmt.format(bal)}</b> left` : ""}</span>`;
  };
  const seg = (id, set) => $("#" + id).addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    set(b.dataset.v);
    for (const x of $("#" + id).children) x.classList.toggle("on", x === b);
    upd();
  });
  seg("rkDepth", (v) => (depth = +v));
  seg("rkDevice", (v) => (device = v));
  form.addEventListener("input", upd);
  upd();
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#rkCreate"); btn.disabled = true; btn.textContent = "Creating…";
    try {
      const r = await api("/api/rank/projects", { method: "POST", body: JSON.stringify({
        name: form.name.value, domain: form.domain.value, country: form.country.value, lang: form.lang.value,
        location: form.location.value, depth, device, competitors: form.competitors.value.split(/[,\s]+/).filter(Boolean),
        keywords: form.keywords.value.split("\n"),
      }) });
      rk.projects = null;
      location.hash = "#/rank/" + encodeURIComponent(r.id);
      api(`/api/rank/projects/${encodeURIComponent(r.id)}/site`, { method: "POST" }).catch(() => {}); // DR, referring domains
      setTimeout(() => runCheck(r.id), 400);
    } catch (err) { toast(err.message); btn.disabled = false; btn.textContent = "Create & run first check"; }
  });
}

/* ---------------------------------------------------------------- project dashboard */
async function rankProject(pid, keepState) {
  const root = $("#rankRoot");
  if (!rk.p || rk.p.id !== pid) root.innerHTML = '<div class="empty">Loading…</div>';
  let p;
  try { p = await api("/api/rank/projects/" + encodeURIComponent(pid)); }
  catch { root.innerHTML = '<div class="empty"><b>Project not found</b>It may have been deleted.</div>'; return; }
  if (!keepState || !rk.p || rk.p.id !== pid) { rk.f = { q: "", bucket: null, move: null }; rk.sel.clear(); rk.shown = PAGE; rk.sort = { key: "position", dir: "asc" }; }
  rk.p = p;
  if (!rk.projects) loadProjects().then(renderHistory); else renderHistory();
  renderProject();
}

function rkErrorBanner(err) {
  if (!err) return "";
  if (/credit/i.test(err)) return `<div class="banner warn">${icon.warn}<div><b>Serper credits ran out</b>, so some keywords weren't checked. Top up at <a href="https://serper.dev" target="_blank" rel="noopener"><b>serper.dev</b></a>, then click <b>Check now</b>; it picks up only the unchecked keywords.</div></div>`;
  if (/429|rate/i.test(err)) return `<div class="banner warn">${icon.warn}<div><b>Google search provider was busy</b> during the last check, so some keywords weren't checked. Click <b>Check now</b> to finish them; checks are now paced to avoid this.</div></div>`;
  return `<div class="banner warn">${icon.warn}<div><b>Last check had errors.</b> ${esc(err)}</div></div>`;
}

function renderProject() {
  const p = rk.p, tl = p.timeline || [], s = tl.at(-1), pv = tl.at(-2);
  const country = (state.config.countries.find((c) => c.code === p.country) || {}).name || p.country;
  const moves = p.keywords.map(moveOf).filter(Boolean);
  const up = moves.filter((m) => m.kind === "up" || m.kind === "new").length, down = moves.filter((m) => m.kind === "down" || m.kind === "lost").length;
  const site = p.site || [], sNow = site.at(-1), sPrev = site.length > 1 ? site.at(-2) : null;
  const unchecked = p.keywords.filter((k) => !k.checked_on).length;
  const uncheckedCost = unchecked * 3 + "–" + unchecked * creditsPerKw(p.depth);
  const bal = state.config.serper?.balance;
  const bucketRows = RK_BUCKETS.slice(0, 4).map((b) => {
    const n = s ? s.dist[b.key] || 0 : 0, d = s && pv ? n - (pv.dist[b.key] || 0) : 0;
    return `<div class="bk-row"><span class="bk" style="--c:${b.c}">${b.label}</span><b>${s ? n : "—"}</b>${d ? `<span class="dl ${d > 0 ? "up" : "down"}">${d > 0 ? "+" : "−"}${Math.abs(d)}</span>` : "<span></span>"}</div>`;
  }).join("");
  $("#rankRoot").innerHTML = `
    <header class="run-head">
      <div class="run-title">
        <div class="crumbs"><a class="tag" href="#/rank">← Rank tracker</a><span class="tag"><span class="cc">${esc(p.country)}</span>${esc(p.location || country)}</span>
          <span class="tag">Top ${p.depth} · ${p.device === "mobile" ? "mobile" : "desktop"} · weekly</span>
          <span>${p.last_checked ? "Last checked " + ago(p.last_checked) : "Not checked yet"}${p.last_credits ? ` · used ${fmt.format(p.last_credits)} searches` : ""}</span></div>
        <h1 class="rk-title"><img src="${favicon(p.domain)}" alt="" onerror="this.style.visibility='hidden'">${esc(p.domain)}</h1>
        ${p.name && p.name !== p.domain ? `<div class="seed-list"><span>${esc(p.name)}</span></div>` : ""}
      </div>
      <div class="run-actions">
        <button class="btn" id="rkAdd">${icon.plus} Add keywords</button>
        <button class="btn" id="rkSet" title="Depth, device, competitors">Settings</button>
        <button class="btn btn-ink" id="rkCheck" ${rk.checking ? "disabled" : ""}>${rk.checking ? "Checking…" : "Check now"}</button>
        <button class="icon-btn bordered danger" id="rkDel" title="Delete project" aria-label="Delete project"><svg viewBox="0 0 20 20" width="15" height="15"><path d="M4 6h12M8 6V4.5h4V6m-6 0l.8 9.5h6.4L14 6" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
      </div>
    </header>
    ${unchecked ? `<div class="banner ${bal != null && bal < unchecked * 3 ? "warn" : "info"}">${icon.info}<div><b>${unchecked} of ${p.keywords.length} keywords haven't been checked yet</b> and are not counted below. Checking them uses about ${uncheckedCost} Serper searches${bal != null ? ` (${fmt.format(bal)} left)` : ""}.</div><button class="btn btn-sm" data-rk-checkall>Check them now</button></div>` : ""}
    ${rkErrorBanner(unchecked ? p.last_error : null)}
    <div class="kpis rk-kpis">
      <div class="card kpi"><div class="k">Domain Rating <span class="kpi-src" title="Ahrefs DR, refreshed weekly">Ahrefs</span></div>
        <div class="v">${sNow?.dr ?? "—"}${sNow && sPrev && sNow.dr != null && sPrev.dr != null ? kpiDelta(sNow.dr, sPrev.dr) : ""}</div>
        <div class="s">${sNow ? `Updated ${weekLabel(sNow.d)} · ` : ""}<button class="link-btn inline" data-rk-site>${sNow ? "Refresh" : "Fetch from Ahrefs"}</button></div></div>
      <div class="card kpi"><div class="k">Referring domains <span class="kpi-src">Ahrefs</span></div>
        <div class="v">${sNow?.ref_domains != null ? fmt.format(sNow.ref_domains) : "—"}${sNow && sPrev && sNow.ref_domains != null && sPrev.ref_domains != null ? kpiDelta(sNow.ref_domains, sPrev.ref_domains) : ""}</div>
        <div class="s">${sNow?.backlinks != null ? `<b>${fmt.format(sNow.backlinks)}</b> backlinks` : "Sites linking to you"}</div></div>
      <div class="card kpi"><div class="k">Visibility</div><div class="v">${s ? s.visibility + "%" : "—"}${s && pv ? kpiDelta(s.visibility, pv.visibility, { digits: 1, suffix: " pts" }) : ""}</div>
        <div class="s">${s ? `Est. <b>${fmtC.format(s.traffic)}</b> visits/mo from tracked keywords · avg position <b>${s.avg ?? "—"}</b>` : "Share of the clicks these keywords could send you"}</div></div>
      <div class="card kpi"><div class="k">Tracked keywords</div>
        <div class="v">${p.keywords.length}<span class="rk-moves">${pv ? `<span class="dl up">▲${up}</span><span class="dl down">▼${down}</span>` : ""}</span></div>
        <div class="bk-rows">${bucketRows}${unchecked ? `<div class="bk-row"><span class="bk muted">Not checked</span><b>${unchecked}</b><span></span></div>` : ""}</div></div>
    </div>
    <div class="charts">
      <section class="card chart-card"><div class="c-head"><div><h3>Visibility over time</h3><p>Weekly · share of possible clicks</p></div><div class="c-note">This week<b>${s ? s.visibility + "%" : "—"}</b></div></div><div class="plot" id="rkVis"></div></section>
      <section class="card chart-card"><div class="c-head"><div><h3>Positions</h3><p>Keywords by ranking group each week</p></div></div>
        <div class="legend">${RK_BUCKETS.map((b) => `<span style="--c:${b.c}">${b.label}</span>`).join("")}</div><div class="plot" id="rkDist"></div></section>
    </div>
    ${p.sov && p.sov.length > 1 ? `<section class="card rk-sov"><div class="c-head"><div><h3>You vs. competitors</h3><p>Latest check, same keywords</p></div></div>
      <div class="sov-rows">${(() => { const mx = Math.max(1, ...p.sov.map((x) => x.visibility)); return p.sov.sort((a, b) => b.visibility - a.visibility).map((x) => `
        <div class="sov-row ${x.you ? "you" : ""}"><span class="sd"><img src="${favicon(x.domain)}" alt="" onerror="this.style.visibility='hidden'">${esc(x.domain)}${x.you ? '<em>You</em>' : ""}</span>
          <span class="sb"><i style="width:${Math.max(2, (x.visibility / mx) * 100)}%"></i></span><span class="sv">${x.visibility}%</span>
          <span class="sm">avg <b>${x.avg ?? "—"}</b></span><span class="sm">top 10 <b>${x.top10}</b></span></div>`).join(""); })()}</div></section>` : ""}
    <section class="card results" id="rkResults">
      <div class="results-head"><div class="tabs"><span class="tab on">Keywords <span class="n">${p.keywords.length}</span></span></div>
        <div class="search-sm"><svg viewBox="0 0 20 20" width="15" height="15"><circle cx="9" cy="9" r="5.5" stroke="currentColor" stroke-width="1.7" fill="none"/><path d="M13.3 13.3L16.5 16.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg><input id="rkQ" placeholder="Filter keywords" value="${esc(rk.f.q)}"></div></div>
      <div class="toolbar" id="rkFilters"></div>
      <div id="rkBody"></div>
    </section>`;
  $("#rkCheck").onclick = () => runCheck(p.id);
  $("#rkAdd").onclick = () => addKeywordsModal(p);
  $("#rkSet").onclick = () => settingsModal(p);
  $("[data-rk-checkall]")?.addEventListener("click", () => runCheck(p.id));
  $("[data-rk-site]")?.addEventListener("click", async (e) => {
    e.target.disabled = true; e.target.textContent = "Fetching…";
    try { await api(`/api/rank/projects/${encodeURIComponent(p.id)}/site`, { method: "POST" }); toast("Authority data updated"); }
    catch (err) { toast(err.message); }
    rankProject(p.id, true);
  });
  $("#rkDel").onclick = async () => {
    if (!confirm(`Delete the project for ${p.domain}? Its keywords and position history are deleted too.`)) return;
    await api("/api/rank/projects/" + encodeURIComponent(p.id), { method: "DELETE" });
    rk.projects = null; rk.p = null; location.hash = "#/rank"; toast("Project deleted");
  };
  $("#rkQ").addEventListener("input", debounce(() => { rk.f.q = $("#rkQ").value.trim().toLowerCase(); rk.shown = PAGE; renderRkTable(); }));
  drawRankCharts();
  renderRkFilters();
  renderRkTable();
}

function drawRankCharts() {
  const p = rk.p; if (!p) return;
  const tl = p.timeline || [], vis = $("#rkVis"), dist = $("#rkDist");
  if (!vis) return;
  if (!tl.length) { vis.innerHTML = dist.innerHTML = '<div class="c-empty">Appears after the first check.</div>'; return; }
  drawWeekly(vis, tl.map((t) => t.visibility), tl.map((t) => weekLabel(t.week)), (v) => `${v}%`, "Visibility");
  drawStacked(dist, tl);
}

/* Line over weeks (single series). One point -> a dot with its label. */
function drawWeekly(el, values, labels, f, name) {
  const W = Math.max(260, el.clientWidth), H = 190, m = { l: 40, r: 16, t: 22, b: 24 };
  const max = Math.max(...values, 1), ticks = niceTicks(max, 4), yMax = ticks.at(-1);
  const iw = W - m.l - m.r, ih = H - m.t - m.b, n = values.length;
  const x = (i) => n === 1 ? m.l + iw / 2 : m.l + (i * iw) / (n - 1);
  const y = (v) => m.t + (1 - v / yMax) * ih;
  const pts = values.map((v, i) => [x(i), y(v)]);
  const line = pts.map((q, i) => (i ? "L" : "M") + q[0].toFixed(1) + " " + q[1].toFixed(1)).join("");
  const step = Math.ceil(n / Math.max(2, Math.floor(iw / 60)));
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${name} by week">
    <g class="grid">${ticks.slice(1).map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`).join("")}</g>
    <line class="base" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/>
    ${ticks.map((t) => `<text class="tick" x="${m.l - 8}" y="${y(t) + 4}" text-anchor="end">${f(t)}</text>`).join("")}
    ${labels.map((l, i) => (i % step === 0 || i === n - 1) ? `<text class="tick" x="${x(i)}" y="${H - 5}" text-anchor="${n === 1 ? "middle" : i === 0 ? "start" : i === n - 1 ? "end" : "middle"}">${l}</text>` : "").join("")}
    ${n > 1 ? `<path class="area" d="${line}L${x(n - 1)} ${y(0)}L${x(0)} ${y(0)}Z"/><path class="line" d="${line}"/>` : ""}
    <circle class="pt" cx="${pts[n - 1][0]}" cy="${pts[n - 1][1]}" r="4"/>
    <text class="lbl" x="${pts[n - 1][0]}" y="${pts[n - 1][1] - 10}" text-anchor="${n === 1 ? "middle" : "end"}">${f(values[n - 1])}</text>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}"/></svg>`;
  const svg = el.querySelector("svg"), hit = el.querySelector(".hit");
  hit.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect(), px = ((e.clientX - r.left) / r.width) * W;
    const i = n === 1 ? 0 : Math.max(0, Math.min(n - 1, Math.round(((px - m.l) / iw) * (n - 1))));
    showTip(tipRows(`Week of ${labels[i]}`, [[name, f(values[i])]]), e.clientX, e.clientY);
  });
  hit.addEventListener("mouseleave", hideTip);
}

/* Stacked columns: keywords per ranking group per week (ordinal ramp + legend). */
function drawStacked(el, tl) {
  const W = Math.max(260, el.clientWidth), H = 170, m = { l: 34, r: 8, t: 8, b: 24 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b, n = tl.length;
  const total = Math.max(...tl.map((t) => t.total), 1), ticks = niceTicks(total, 3), yMax = ticks.at(-1);
  const band = iw / Math.max(n, 6), bw = Math.min(24, band - 8);
  const y = (v) => m.t + (1 - v / yMax) * ih;
  const step = Math.ceil(n / Math.max(2, Math.floor(iw / 56)));
  let cols = "";
  tl.forEach((t, i) => {
    const x0 = m.l + i * band + (band - bw) / 2;
    let acc = 0;
    const segs = RK_BUCKETS.map((b) => ({ b, v: t.dist[b.key] || 0 })).filter((s) => s.v > 0);
    segs.forEach((s, j) => {
      const top = y(acc + s.v), bot = y(acc), h = Math.max(0, bot - top - (j < segs.length - 1 ? 2 : 0));
      const yTop = bot - h - (j < segs.length - 1 ? 0 : 0);
      const r = j === segs.length - 1 ? Math.min(4, h) : 0;
      cols += r
        ? `<path d="M${x0} ${bot}V${bot - h + r}Q${x0} ${bot - h} ${x0 + r} ${bot - h}H${x0 + bw - r}Q${x0 + bw} ${bot - h} ${x0 + bw} ${bot - h + r}V${bot}Z" fill="${s.b.c}"/>`
        : `<rect x="${x0}" y="${bot - h}" width="${bw}" height="${h}" fill="${s.b.c}"/>`;
      acc += s.v;
    });
    if (i % step === 0 || i === n - 1) cols += `<text class="tick" x="${x0 + bw / 2}" y="${H - 5}" text-anchor="middle">${weekLabel(t.week)}</text>`;
  });
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Keywords by ranking group per week">
    <g class="grid">${ticks.slice(1).map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`).join("")}</g>
    ${ticks.map((t) => `<text class="tick" x="${m.l - 7}" y="${y(t) + 4}" text-anchor="end">${t}</text>`).join("")}
    ${cols}<line class="base" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}"/></svg>`;
  const svg = el.querySelector("svg"), hit = el.querySelector(".hit");
  hit.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect(), px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.floor((px - m.l) / band);
    if (i < 0 || i >= n) return hideTip();
    const t = tl[i];
    showTip(tipRows(`Week of ${weekLabel(t.week)}`, RK_BUCKETS.map((b) => [b.label, t.dist[b.key] || 0])), e.clientX, e.clientY);
  });
  hit.addEventListener("mouseleave", hideTip);
}

function renderRkFilters() {
  const ks = rk.p.keywords, counts = {};
  for (const k of ks) { const b = kwBucket(k); counts[b] = (counts[b] || 0) + 1; }
  const chip = (attr, v, label, on, c) => `<button class="f-chip ${on ? "on" : ""}" ${attr}="${v}">${c ? `<span class="sw" style="--c:${c}"></span>` : ""}${label}</button>`;
  $("#rkFilters").innerHTML = `<div class="chip-group">${RK_BUCKETS.map((b) => chip("data-bk", b.key, `${b.label} <span class="muted">${counts[b.key] || 0}</span>`, rk.f.bucket === b.key, b.c)).join("")}
    ${counts.unchecked ? chip("data-bk", "unchecked", `Not checked <span class="muted">${counts.unchecked}</span>`, rk.f.bucket === "unchecked") : ""}</div>
    <span class="tb-sep"></span><div class="chip-group">${chip("data-mv", "up", "▲ Improved", rk.f.move === "up")}${chip("data-mv", "down", "▼ Declined", rk.f.move === "down")}</div>
    ${rk.f.bucket || rk.f.move || rk.f.q ? '<button class="link-btn" data-reset>Reset</button>' : ""}`;
}

function rkFiltered() {
  const f = rk.f;
  return rk.p.keywords.filter((k) => {
    if (f.q && !k.keyword.includes(f.q)) return false;
    if (f.bucket && kwBucket(k) !== f.bucket) return false;
    if (f.move) { const m = moveOf(k); if (!m) return false; if (f.move === "up" && !["up", "new"].includes(m.kind)) return false; if (f.move === "down" && !["down", "lost"].includes(m.kind)) return false; }
    return true;
  });
}
function rkSorted(rows) {
  const { key, dir } = rk.sort, mul = dir === "asc" ? 1 : -1;
  const val = (k) => key === "change" ? (() => { const m = moveOf(k); return !m ? 0 : m.kind === "up" ? m.d : m.kind === "down" ? -m.d : m.kind === "new" ? 100 : -100; })() : k[key];
  return [...rows].sort((a, b) => {
    const x = val(a), y = val(b);
    if (x == null && y == null) return a.keyword.localeCompare(b.keyword);
    if (x == null) return 1;
    if (y == null) return -1;
    return (typeof x === "string" ? mul * x.localeCompare(y) : mul * (x - y)) || a.keyword.localeCompare(b.keyword);
  });
}

function posSpark(hist, depth, w = 84, h = 26) {
  const pts = hist.map((x, i) => [i, x.p]).filter((q) => q[1] != null);
  if (hist.length < 2 || pts.length < 1) return '<span class="muted">—</span>';
  const p = 3, n = hist.length, lo = 1, hi = Math.max(10, ...pts.map((q) => q[1]));
  const X = (i) => p + (i * (w - 2 * p)) / (n - 1), Y = (v) => p + ((v - lo) / (hi - lo || 1)) * (h - 2 * p);
  const d = pts.map((q, i) => (i ? "L" : "M") + X(q[0]).toFixed(1) + " " + Y(q[1]).toFixed(1)).join("");
  const last = pts.at(-1);
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><path class="l" d="${d}"/><circle class="e" cx="${X(last[0]).toFixed(1)}" cy="${Y(last[1]).toFixed(1)}" r="2.2"/></svg>`;
}

function renderRkTable() {
  const p = rk.p, rows = rkSorted(rkFiltered());
  rk.visible = rows;
  renderRkSelection();
  if (!p.keywords.length) { $("#rkBody").innerHTML = '<div class="empty"><b>No keywords yet</b>Click <b>Add keywords</b> to start tracking.</div>'; return; }
  if (!rows.length) { $("#rkBody").innerHTML = '<div class="empty"><b>No keywords match</b>Try another filter.</div>'; return; }
  const comps = p.competitors || [];
  const cols = [
    { key: "keyword", label: "Keyword", cls: "kw", first: "asc" },
    { key: "position", label: "Position", cls: "r", first: "asc" },
    { key: "change", label: "Change", cls: "c", first: "desc" },
    { key: "best", label: "Best", cls: "r", first: "asc" },
    { key: "volume", label: "Volume", cls: "r", first: "desc" },
    { key: "history", label: "History", cls: "c", nosort: true, tip: "Position over the last checks (higher line = better)" },
    ...comps.map((d) => ({ key: "comp:" + d, label: d.length > 16 ? d.slice(0, 15) + "…" : d, cls: "r", nosort: true, tip: d })),
    { key: "url", label: "Ranking page", nosort: true },
  ];
  const page = rows.slice(0, rk.shown), allSel = page.every((k) => rk.sel.has(k.id));
  $("#rkBody").innerHTML = `<div class="table-wrap"><table><thead><tr><th class="cb"><input type="checkbox" id="rkAll" ${allSel ? "checked" : ""} aria-label="Select all"></th>${cols.map((c) => {
    const on = rk.sort.key === c.key;
    return `<th class="${c.cls || ""} ${c.nosort ? "" : "sortable"} ${on ? "sorted" : ""}" ${c.nosort ? "" : `data-rsort="${c.key}" data-first="${c.first}"`} ${c.tip ? `title="${esc(c.tip)}"` : ""}>${esc(c.label)}${c.nosort ? "" : `<span class="arr">${on && rk.sort.dir === "asc" ? "↑" : "↓"}</span>`}</th>`;
  }).join("")}</tr></thead><tbody>${page.map((k) => `
    <tr data-rk="${k.id}" class="${rk.sel.has(k.id) ? "sel" : ""}">
      <td class="cb"><input type="checkbox" data-rsel="${k.id}" ${rk.sel.has(k.id) ? "checked" : ""} aria-label="Select ${esc(k.keyword)}"></td>
      <td class="kw"><span class="kw-text">${esc(k.keyword)}</span></td>
      <td class="r">${k.checked_on ? `<span class="pos ${bucketOf(k.position)}" ${k.position == null ? `title="Not in the top ${p.depth}"` : ""}>${k.position ?? `>${p.depth}`}</span>` : '<span class="unchecked" title="Not checked yet, or the last check failed. Check now retries it.">Not checked</span>'}</td>
      <td class="c">${deltaChip(moveOf(k))}</td>
      <td class="r num">${k.best ?? "—"}</td>
      <td class="r num">${k.volume != null ? fmt.format(k.volume) : "—"}</td>
      <td class="c">${posSpark(k.history, p.depth)}</td>
      ${comps.map((d) => { const v = (k.comp || {})[d]; return `<td class="r num ${v != null && k.position != null && v < k.position ? "ahead" : ""}">${v ?? (k.checked_on ? "—" : "")}</td>`; }).join("")}
      <td class="rk-url">${k.url ? `<a href="${esc(k.url)}" target="_blank" rel="noopener" title="${esc(k.url)}">${esc(pathOf(k.url))}</a>` : '<span class="muted">—</span>'}</td>
    </tr>`).join("")}</tbody></table></div>
    <div class="table-foot"><span>Showing <b>${fmt.format(page.length)}</b> of ${fmt.format(rows.length)}${comps.length ? ' · <span class="ahead-key">bold</span> = competitor ahead of you' : ""}</span>${rows.length > rk.shown ? `<div><button class="btn btn-sm" data-rmore>Show more</button></div>` : "<div></div>"}</div>`;
}

function renderRkSelection() {
  const el = $("#selbar"), n = rk.sel.size;
  el.hidden = !n || $("#view-rank").hidden;
  if (n) el.innerHTML = `<span class="n">${fmt.format(n)} selected</span><button data-rk-act="copy">Copy</button><button data-rk-act="remove">Stop tracking</button><button data-rk-act="clear">Clear</button>`;
}

$("#rankRoot").addEventListener("click", (e) => {
  const t = e.target;
  if (!rk.p || !$("#rkBody")) return;
  const bk = t.closest("[data-bk]"), mv = t.closest("[data-mv]");
  if (bk) { rk.f.bucket = rk.f.bucket === bk.dataset.bk ? null : bk.dataset.bk; rk.shown = PAGE; renderRkFilters(); return renderRkTable(); }
  if (mv) { rk.f.move = rk.f.move === mv.dataset.mv ? null : mv.dataset.mv; rk.shown = PAGE; renderRkFilters(); return renderRkTable(); }
  if (t.closest("[data-reset]")) { rk.f = { q: "", bucket: null, move: null }; $("#rkQ").value = ""; renderRkFilters(); return renderRkTable(); }
  const th = t.closest("[data-rsort]");
  if (th) { const k = th.dataset.rsort; rk.sort = rk.sort.key === k ? { key: k, dir: rk.sort.dir === "asc" ? "desc" : "asc" } : { key: k, dir: th.dataset.first }; return renderRkTable(); }
  if (t.closest("[data-rmore]")) { rk.shown += PAGE; return renderRkTable(); }
  if (t.closest("a, input, button, .cb")) return;
  const tr = t.closest("tr[data-rk]");
  if (tr) openRankDrawer(+tr.dataset.rk);
});
$("#rankRoot").addEventListener("change", (e) => {
  const t = e.target;
  if (t.id === "rkAll") { for (const k of rk.visible.slice(0, rk.shown)) t.checked ? rk.sel.add(k.id) : rk.sel.delete(k.id); return renderRkTable(); }
  if (t.dataset.rsel) { t.checked ? rk.sel.add(+t.dataset.rsel) : rk.sel.delete(+t.dataset.rsel); t.closest("tr").classList.toggle("sel", t.checked); renderRkSelection(); }
});

/* Check every keyword not yet checked today. Each server call works for up to ~3 minutes; failed keywords
   stay due, so the loop keeps going while calls make progress, and stops with a clear reason otherwise. */
async function runCheck(pid) {
  if (rk.checking) return;
  rk.checking = true;
  if (rk.p && rk.p.id === pid) { const b = $("#rkCheck"); if (b) { b.disabled = true; b.textContent = "Checking…"; } }
  toast("Checking positions on Google…");
  let total = 0, credits = 0, last = null;
  try {
    for (let i = 0; i < 30; i++) {
      last = await api(`/api/rank/projects/${encodeURIComponent(pid)}/check`, { method: "POST" });
      total += last.checked; credits += last.credits;
      if (last.fatal || !last.remaining || !last.checked) break;
      toast(`Checked ${total} keywords · ${last.remaining} to go…`);
    }
    if (last?.fatal) toast(last.fatal);
    else if (!total && !last?.remaining) toast("All keywords are already checked today");
    else if (last?.remaining) toast(`Checked ${total} keywords · ${last.remaining} still unchecked: ${last.error || "click Check now again"}`);
    else toast(`Checked ${total} keywords · ${fmt.format(credits)} Serper searches`);
  } catch (e) { toast(e.message); }
  rk.checking = false;
  rk.projects = null;
  try { state.config.serper = (await api("/api/config")).serper; renderSources(); } catch {}
  if (activeRoute() === `rank/${pid}`) rankProject(pid, true);
}

function settingsModal(p) {
  openModal(`<h3>Project settings</h3><p class="m-sub">${esc(p.domain)} · changes apply from the next check.</p>
    <div class="m-fields">
      <label class="field"><span>Track positions</span><span class="select"><select id="msDepth">${[10, 20, 30, 50, 100].map((d) => `<option value="${d}" ${d === p.depth ? "selected" : ""}>Top ${d} · up to ${creditsPerKw(d)} searches/keyword</option>`).join("")}</select></span></label>
      <label class="field"><span>Device</span><span class="select"><select id="msDevice"><option value="desktop">Desktop</option><option value="mobile" ${p.device === "mobile" ? "selected" : ""}>Mobile</option></select></span></label>
      <label class="field"><span>Competitors <em>up to 5, comma-separated</em></span><input class="input" id="msComp" value="${esc((p.competitors || []).join(", "))}"></label>
    </div>
    <div class="m-foot"><button class="btn" data-mclose>Cancel</button><button class="btn btn-ink" id="msSave">Save</button></div>`);
  $("#msSave").onclick = async () => {
    await api(`/api/rank/projects/${encodeURIComponent(p.id)}`, { method: "PATCH", body: JSON.stringify({
      depth: +$("#msDepth").value, device: $("#msDevice").value, competitors: $("#msComp").value.split(/[,\s]+/).filter(Boolean) }) });
    closeModal(); toast("Settings saved"); rankProject(p.id, true);
  };
}
const activeRoute = () => decodeURIComponent(location.hash.replace(/^#\//, ""));

function openRankDrawer(kid) {
  const p = rk.p, k = p.keywords.find((x) => x.id === kid);
  if (!k) return;
  const stat = (a, b) => `<div class="dr-stat"><div class="k">${a}</div><div class="v">${b}</div></div>`;
  const comps = new Set(p.competitors || []);
  $("#drawer").innerHTML = `
    <div class="dr-head"><div><div class="eyebrow">${esc(p.domain)} · ${k.checked_on ? "checked " + weekLabel(k.checked_on) : "not checked yet"}</div><h2>${esc(k.keyword)}</h2></div>
      <button class="icon-btn" data-close aria-label="Close">${icon.close}</button></div>
    <div class="dr-body">
      <div class="dr-stats">
        ${stat("Position", k.checked_on ? `<span class="pos ${bucketOf(k.position)}">${k.position ?? ">" + p.depth}</span> ${deltaChip(moveOf(k))}` : '<span class="unchecked">Not checked yet</span>')}
        ${stat("Best position", k.best ?? "—")}
        ${stat("Monthly volume", k.volume != null ? fmt.format(k.volume) : "—")}
        ${stat("Est. visits / mo", k.volume != null && k.position ? fmt.format(Math.round(k.volume * ({ 1: .317, 2: .247, 3: .187, 4: .136, 5: .095, 6: .062, 7: .042, 8: .031, 9: .03, 10: .025 }[k.position] || (k.position <= 20 ? .01 : .005)))) : "—")}
      </div>
      ${k.variants && k.variants.length > 1 ? `<div class="rk-var">${icon.info}<span>Google showed <b>${k.variants.map((v) => v ?? "not on page 1").join(" · ")}</b> across ${k.variants.length} checks of page 1 (it rotates result versions). We use the middle value.</span></div>` : ""}
      ${k.history.length > 1 ? `<section class="dr-sec"><h4>Position history <span>${k.history.length} checks</span></h4><div class="plot" id="rkDrPlot"></div></section>` : ""}
      ${k.url ? `<section class="dr-sec"><h4>Your ranking page</h4><a class="rk-page" href="${esc(k.url)}" target="_blank" rel="noopener">${esc(k.url)} ${icon.ext}</a></section>` : ""}
      ${k.serp && k.serp.length ? `<section class="dr-sec"><h4>Google top 10 <span>at last check</span></h4><ul class="serp-list">${k.serp.map((s) => `
        <li class="${s.domain === p.domain ? "me" : comps.has(s.domain) ? "rival" : ""}"><span class="pos">${s.pos}</span><img src="${favicon(s.domain)}" alt="" onerror="this.style.visibility='hidden'">
          <span class="d" title="${esc(s.title || "")}">${esc(s.domain)}</span>${s.domain === p.domain ? '<span class="tag">You</span>' : comps.has(s.domain) ? '<span class="tag">Competitor</span>' : ""}
          <a class="mini" href="${esc(s.url)}" target="_blank" rel="noopener" title="Open">${icon.ext}</a></li>`).join("")}</ul></section>` : ""}
      <div class="dr-actions">
        <a class="btn" href="https://www.google.com/search?q=${encodeURIComponent(k.keyword)}&gl=${p.country}&hl=${p.lang}" target="_blank" rel="noopener">${icon.ext} Google results</a>
        <button class="btn" data-rk-remove="${k.id}">Stop tracking</button>
      </div>
    </div>`;
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
  $("#drawerScrim").classList.add("open");
  if (k.history.length > 1) requestAnimationFrame(() => drawPosHistory($("#rkDrPlot"), k.history, p.depth));
}

/* Position over time: y inverted (1 at the top). Weeks not ranking sit on the "not ranking" floor. */
function drawPosHistory(el, hist, depth) {
  const W = Math.max(260, el.clientWidth), H = 160, m = { l: 34, r: 12, t: 14, b: 22 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b, n = hist.length;
  const worst = Math.max(10, ...hist.map((x) => x.p ?? 0)), floor = Math.min(depth + 1, Math.ceil(worst / 10) * 10 + 1);
  const ticks = [1, ...niceTicks(floor - 1, 3).slice(1).filter((t) => t < floor)];
  const x = (i) => m.l + (n === 1 ? iw / 2 : (i * iw) / (n - 1));
  const y = (v) => m.t + ((Math.min(v ?? floor, floor) - 1) / (floor - 1)) * ih;
  const d = hist.map((h, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(h.p).toFixed(1)).join("");
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Position history">
    <g class="grid">${ticks.map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`).join("")}</g>
    <line class="base" x1="${m.l}" x2="${W - m.r}" y1="${y(floor)}" y2="${y(floor)}"/>
    ${ticks.map((t) => `<text class="tick" x="${m.l - 7}" y="${y(t) + 4}" text-anchor="end">${t}</text>`).join("")}
    <text class="tick" x="${m.l - 7}" y="${y(floor) + 4}" text-anchor="end">—</text>
    <path class="line" d="${d}"/>
    ${hist.map((h, i) => `<circle class="pt" cx="${x(i)}" cy="${y(h.p)}" r="3.5"/>`).join("")}
    ${hist.map((h, i) => (i % Math.ceil(n / 5) === 0 || i === n - 1) ? `<text class="tick" x="${x(i)}" y="${H - 4}" text-anchor="${i === 0 ? "start" : i === n - 1 ? "end" : "middle"}">${weekLabel(h.d)}</text>` : "").join("")}
    <rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}"/></svg>`;
  const svg = el.querySelector("svg"), hit = el.querySelector(".hit");
  hit.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect(), px = ((e.clientX - r.left) / r.width) * W;
    const i = n === 1 ? 0 : Math.max(0, Math.min(n - 1, Math.round(((px - m.l) / iw) * (n - 1))));
    showTip(tipRows(weekLabel(hist[i].d), [["Position", hist[i].p ?? `not in top ${depth}`]]), e.clientX, e.clientY);
  });
  hit.addEventListener("mouseleave", hideTip);
}

$("#drawer").addEventListener("click", async (e) => {
  const rm = e.target.closest("[data-rk-remove]");
  if (!rm || !rk.p) return;
  await api(`/api/rank/projects/${encodeURIComponent(rk.p.id)}/keywords/delete`, { method: "POST", body: JSON.stringify({ ids: [+rm.dataset.rkRemove] }) });
  closeDrawer(); toast("Stopped tracking"); rankProject(rk.p.id, true);
});
$("#selbar").addEventListener("click", async (e) => {
  const a = e.target.closest("[data-rk-act]")?.dataset.rkAct;
  if (!a || !rk.p) return;
  const ks = rk.p.keywords.filter((k) => rk.sel.has(k.id));
  if (a === "copy") copy(ks.map((k) => k.keyword).join("\n"), `Copied ${ks.length} keywords`);
  if (a === "clear") { rk.sel.clear(); renderRkTable(); }
  if (a === "remove") {
    if (!confirm(`Stop tracking ${ks.length} keywords? Their position history is deleted.`)) return;
    await api(`/api/rank/projects/${encodeURIComponent(rk.p.id)}/keywords/delete`, { method: "POST", body: JSON.stringify({ ids: ks.map((k) => k.id) }) });
    rk.sel.clear(); toast(`Stopped tracking ${ks.length} keywords`); rankProject(rk.p.id, true);
  }
});

/* ---------------------------------------------------------------- modals: add keywords / track from research */
function openModal(html) { $("#modal").innerHTML = html; $("#modalScrim").hidden = false; setTimeout(() => $("#modal").querySelector("textarea, input, button")?.focus(), 30); }
function closeModal() { $("#modalScrim").hidden = true; $("#modal").innerHTML = ""; }
$("#modalScrim").addEventListener("click", (e) => { if (e.target.id === "modalScrim" || e.target.closest("[data-mclose]")) closeModal(); });
addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#modalScrim").hidden) closeModal(); });

function addKeywordsModal(p, prefill = []) {
  openModal(`<h3>Add keywords to ${esc(p.domain)}</h3><p class="m-sub">One per line. Keywords already tracked are skipped.</p>
    <textarea class="input" id="mKw" rows="10" placeholder="keyword one&#10;keyword two">${esc(prefill.join("\n"))}</textarea>
    <div class="m-foot"><button class="btn" data-mclose>Cancel</button><button class="btn btn-ink" id="mGo">Add & check</button></div>`);
  $("#mGo").onclick = async () => {
    const keywords = $("#mKw").value.split("\n");
    $("#mGo").disabled = true;
    try {
      const r = await api(`/api/rank/projects/${encodeURIComponent(p.id)}/keywords`, { method: "POST", body: JSON.stringify({ keywords }) });
      closeModal(); toast(`Added ${r.added} keywords${r.skipped ? ` · ${r.skipped} already tracked` : ""}`);
      if (r.added) runCheck(p.id); else rankProject(p.id, true);
    } catch (e) { toast(e.message); $("#mGo").disabled = false; }
  };
}

async function trackFromResearch(keywords, meta) {
  if (state.config.storage !== "postgres") return toast("Rank tracking needs the database");
  const ps = rk.projects || await loadProjects();
  openModal(`<h3>Track ${keywords.length} keyword${keywords.length > 1 ? "s" : ""}</h3><p class="m-sub">Add them to a project, or start a new one.</p>
    <div class="m-list">${ps.map((p) => `<button class="m-item" data-pid="${esc(p.id)}"><img src="${favicon(p.domain)}" alt="" onerror="this.style.visibility='hidden'"><span><b>${esc(p.name)}</b><em>${esc(p.domain)} · ${p.keywords} keywords</em></span></button>`).join("")}
      <button class="m-item new" data-pid="">${icon.plus}<span><b>New project</b><em>Set your domain and competitors</em></span></button></div>
    <div class="m-foot"><button class="btn" data-mclose>Cancel</button></div>`);
  $("#modal").onclick = async (e) => {
    const it = e.target.closest("[data-pid]");
    if (!it) return;
    if (!it.dataset.pid) {
      closeModal();
      state.rankPrefill = { keywords, country: meta.country, lang: meta.lang };
      location.hash = "#/rank/new";
      return;
    }
    const r = await api(`/api/rank/projects/${encodeURIComponent(it.dataset.pid)}/keywords`, { method: "POST", body: JSON.stringify({ keywords }) });
    closeModal();
    toast(`Added ${r.added} keywords${r.skipped ? ` · ${r.skipped} already tracked` : ""}`);
    location.hash = "#/rank/" + encodeURIComponent(it.dataset.pid);
    if (r.added) setTimeout(() => runCheck(it.dataset.pid), 600);
  };
}

/* ================================================================ boot */
(async function init() {
  try { state.config = await api("/api/config"); } catch {
    document.body.innerHTML = '<div class="empty"><b>Can’t reach the Keyword Lab server.</b>Start it with <code>python app.py</code>.</div>';
    return;
  }
  const { backend, countries, languages, sources } = state.config;
  $("#country").innerHTML = countries.map((c) => `<option value="${c.code}" ${c.code === "in" ? "selected" : ""}>${esc(c.name)}</option>`).join("");
  $("#lang").innerHTML = languages.map((l) => `<option value="${l.code}">${esc(l.name)}</option>`).join("");
  for (const el of $$(".serp-opt")) el.hidden = !sources.serp_kd;
  const paidBtn = $('#mode [data-v="paid"]');
  if (!backend.paid) { paidBtn.disabled = true; paidBtn.title = backend.error || "Add Apify or DataForSEO keys to .env"; }
  else paidBtn.textContent = backend.kind === "dataforseo" ? "+ DataForSEO" : "+ Apify ideas";
  renderSources();
  $("#exclude").value = (state.config.noise_words || []).join(", "); // default; a saved list overrides it
  const prefs = loadPrefs(); // last country, language and options (before setMode, which saves)
  setMode(prefs.mode === "paid" && backend.paid ? "paid" : "free");
  $("#goBtn").disabled = false;
  $(".ver").innerHTML = state.config.auth
    ? `<a href="/logout" class="signout">Sign out</a>`
    : `Local · ${state.config.storage === "postgres" ? "shared history" : "local history"}`;
  await loadRuns();
  addEventListener("hashchange", route);
  route();
})();
