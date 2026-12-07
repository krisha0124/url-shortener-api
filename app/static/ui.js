// Shared UI helpers and small dependency-free SVG charts.
// Chart rules: bars <= 24px thick with a 4px rounded data end and a square base,
// hairline grid, one baseline, selective value labels, hover/focus tooltip per mark,
// labels inserted with textContent (API data is untrusted).

const SVG_NS = "http://www.w3.org/2000/svg";

// ---------------------------------------------------------------- DOM helpers
export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function s(tag, attrs = {}, parent) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) node.setAttribute(k, v);
  if (parent) parent.appendChild(node);
  return node;
}

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// ---------------------------------------------------------------- formatting
// Fixed locale so abbreviations (K, M) and currency read the same for every visitor.
const LOCALE = "en-US";
export const fmt = {
  int: (v) => Number(v).toLocaleString(LOCALE, { maximumFractionDigits: 0 }),
  num: (v, d = 2) => Number(v).toLocaleString(LOCALE, { minimumFractionDigits: d, maximumFractionDigits: d }),
  pct: (v, d = 1) => `${(Number(v) * 100).toFixed(d)}%`,
  money: (v) => Number(v).toLocaleString(LOCALE, { style: "currency", currency: "USD", maximumFractionDigits: 2 }),
  compact: (v) => Number(v).toLocaleString(LOCALE, { notation: "compact", maximumFractionDigits: 1 }),
  date: (iso) => (iso ? new Date(iso).toLocaleString(LOCALE, { dateStyle: "medium", timeStyle: "short" }) : "—"),
  ago(iso) {
    if (!iso) return "—";
    const sec = (Date.now() - new Date(iso).getTime()) / 1000;
    if (sec < 60) return "just now";
    if (sec < 3600) return `${Math.floor(sec / 60)} min ago`;
    if (sec < 86400) return `${Math.floor(sec / 3600)} h ago`;
    return `${Math.floor(sec / 86400)} d ago`;
  },
};

// ---------------------------------------------------------------- toast, theme
export function toast(message, ms = 2200) {
  const node = h("div", { class: "toast", role: "status", text: message });
  document.body.append(node);
  setTimeout(() => node.remove(), ms);
}

export function initThemeToggle(button) {
  const root = document.documentElement;
  const saved = localStorage.getItem("theme");
  if (saved) root.dataset.theme = saved;
  const current = () => root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const paint = () => {
    button.textContent = current() === "dark" ? "☀" : "☾";
    button.setAttribute("aria-label", current() === "dark" ? "Switch to light theme" : "Switch to dark theme");
  };
  button.addEventListener("click", () => {
    root.dataset.theme = current() === "dark" ? "light" : "dark";
    localStorage.setItem("theme", root.dataset.theme);
    paint();
    window.dispatchEvent(new Event("themechange"));
  });
  paint();
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied to clipboard");
  } catch {
    toast("Copy failed — select and copy manually");
  }
}

// ---------------------------------------------------------------- API
export class ApiError extends Error {
  constructor(status, detail, headers) {
    super(typeof detail === "string" ? detail : JSON.stringify(detail));
    this.status = status;
    this.detail = detail;
    this.headers = headers;
  }
}

export async function api(path, { method = "GET", body, headers = {} } = {}) {
  const res = await fetch(path, {
    method,
    headers: { ...(body ? { "content-type": "application/json" } : {}), ...headers },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    let detail = data?.detail ?? data ?? res.statusText;
    if (Array.isArray(detail)) detail = detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    throw new ApiError(res.status, detail, res.headers);
  }
  return { data, headers: res.headers };
}

// ---------------------------------------------------------------- tooltip
let tipNode;
function tooltip() {
  if (!tipNode) {
    tipNode = h("div", { class: "tooltip", role: "tooltip", hidden: true });
    document.body.append(tipNode);
  }
  return tipNode;
}
function showTip(evt, { value, label, color, extra }) {
  const tip = tooltip();
  tip.replaceChildren(
    h("div", { class: "tt-value", text: value }),
    h("div", { class: "tt-label" }, color ? h("i", { class: "tt-key", style: { background: color } }) : null, label),
    ...(extra ? [].concat(extra).map((e) => h("div", { class: "tt-extra", text: e })) : []),
  );
  tip.hidden = false;
  let x, y;
  if (evt.clientX != null && evt.type !== "focus") { x = evt.clientX; y = evt.clientY; }
  else { const r = evt.target.getBoundingClientRect(); x = r.left + r.width / 2; y = r.top; }
  const w = tip.offsetWidth, ht = tip.offsetHeight;
  tip.style.left = `${Math.min(window.innerWidth - w - 8, Math.max(8, x + 14))}px`;
  tip.style.top = `${Math.max(8, y - ht - 12)}px`;
}
function hideTip() { if (tipNode) tipNode.hidden = true; }

function bindHover(group, hit, info) {
  const on = (e) => { group.classList.add("hover"); showTip(e, info); };
  const off = () => { group.classList.remove("hover"); hideTip(); };
  hit.addEventListener("pointermove", on);
  hit.addEventListener("pointerleave", off);
  hit.addEventListener("focus", on);
  hit.addEventListener("blur", off);
}

// ---------------------------------------------------------------- scales
export function niceTicks(min, max, count = 4) {
  if (min === max) { max = min + 1; }
  const span = max - min;
  const step0 = span / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const err = step0 / mag;
  const step = (err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1) * mag;
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Number(v.toFixed(10)) || 0); // no -0
  return ticks;
}

function cssVar(name, el = document.documentElement) {
  return getComputedStyle(el).getPropertyValue(name).trim();
}

// Path for a horizontal bar from x0 (baseline, square) to x1 (rounded end).
function hBarPath(x0, x1, y, t, r = 4) {
  const w = Math.abs(x1 - x0);
  if (w < 0.5) return "";
  r = Math.min(r, w, t / 2);
  if (x1 >= x0) {
    return `M${x0},${y}H${x1 - r}Q${x1},${y} ${x1},${y + r}V${y + t - r}Q${x1},${y + t} ${x1 - r},${y + t}H${x0}Z`;
  }
  return `M${x0},${y}H${x1 + r}Q${x1},${y} ${x1},${y + r}V${y + t - r}Q${x1},${y + t} ${x1 + r},${y + t}H${x0}Z`;
}

// Path for a vertical column from baseline yb (square) up to yt (rounded end).
function vBarPath(x, w, yb, yt, r = 4) {
  const ht = yb - yt;
  if (ht < 0.5) return "";
  r = Math.min(r, ht, w / 2);
  return `M${x},${yb}V${yt + r}Q${x},${yt} ${x + r},${yt}H${x + w - r}Q${x + w},${yt} ${x + w},${yt + r}V${yb}Z`;
}

function measure(svg, text, cls) {
  const t = s("text", { class: cls, x: -9999, y: -9999 }, svg);
  t.textContent = text;
  const w = t.getComputedTextLength();
  t.remove();
  return w;
}

const liveCharts = new Set();
window.addEventListener("themechange", () => {
  for (const c of liveCharts) {
    if (!c.isConnected || !c.__draw) { liveCharts.delete(c); continue; }
    c.__draw();
  }
});

function responsive(container, draw) {
  container.__draw = draw;
  liveCharts.add(container);
  draw();
  if (!container.__ro) {
    let last = container.clientWidth;
    container.__ro = new ResizeObserver(() => {
      if (Math.abs(container.clientWidth - last) > 4 && container.__draw) { last = container.clientWidth; container.__draw(); }
    });
    container.__ro.observe(container);
  }
}

// A colour may be given as a CSS custom property name ("--good"), resolved at draw time
// so charts repaint correctly when the theme changes.
const resolveColor = (c, fallback) => (c ? (c.startsWith("--") ? cssVar(c) : c) : cssVar(fallback));

/**
 * Horizontal bar chart (optionally diverging around zero).
 * rows: [{label, value, color? (hex or "--css-var"), valueText?, extra?}]
 * opts: {format, colorVar, refLines: [{value, label}], ariaLabel, maxLabel}
 * Negative values extend left of a zero baseline (diverging); the axis only spans the data's range.
 */
export function hBarChart(container, rows, opts = {}) {
  container.classList.add("chart");
  const format = opts.format || ((v) => fmt.num(v));
  responsive(container, () => {
    container.replaceChildren();
    if (!rows.length) { container.append(h("div", { class: "empty", text: "No data" })); return; }
    const width = Math.max(260, container.clientWidth);
    const rowH = 34, thick = Math.min(24, rowH - 12), axisH = 22;
    const top = (opts.refLines || []).some((l) => l.label) ? 22 : 6;
    const height = top + rows.length * rowH + axisH;
    const svg = s("svg", { width, height, role: "img", "aria-label": opts.ariaLabel || "Bar chart" });
    container.append(svg);

    const labelW = Math.min(opts.maxLabel || 170, Math.max(...rows.map((r) => measure(svg, r.label, "cat"))) + 12);
    const valW = Math.max(...rows.map((r) => measure(svg, r.valueText ?? format(r.value), "val"))) + 10;
    const values = rows.map((r) => r.value);
    let lo = Math.min(0, ...values);
    let hi = Math.max(0, ...values, ...(opts.refLines || []).map((l) => l.value));
    const hasNeg = lo < 0;
    const x0 = labelW + (hasNeg ? valW : 0), x1 = width - valW;
    const ticks = niceTicks(lo, hi, Math.max(2, Math.min(5, Math.floor((x1 - x0) / 64))));
    lo = Math.min(lo, ticks[0]); hi = Math.max(hi, ticks[ticks.length - 1]);
    const sx = (v) => x0 + ((v - lo) / (hi - lo)) * (x1 - x0);
    const plotBottom = top + rows.length * rowH;

    for (const t of ticks) {
      const x = Math.round(sx(t)) + 0.5;
      s("line", { class: "grid-line", x1: x, x2: x, y1: top, y2: plotBottom }, svg);
      const tl = s("text", { class: "tick", x, y: plotBottom + 15, "text-anchor": "middle" }, svg);
      tl.textContent = (opts.tickFormat || format)(t);
    }
    const zx = Math.round(sx(0)) + 0.5;
    s("line", { class: "baseline", x1: zx, x2: zx, y1: top, y2: plotBottom }, svg);
    for (const ref of opts.refLines || []) {
      const x = Math.round(sx(ref.value)) + 0.5;
      s("line", { class: "ref-line", x1: x, x2: x, y1: top, y2: plotBottom }, svg);
      if (ref.label) {
        const t = s("text", { x, y: top - 8, class: "tick", "text-anchor": "middle" }, svg);
        t.textContent = ref.label;
      }
    }

    rows.forEach((r, i) => {
      const y = top + i * rowH;
      const g = s("g", {}, svg);
      s("rect", { class: "mark-bg", x: 0, y, width, height: rowH, fill: "transparent", rx: 6 }, g);
      const cl = s("text", { class: "cat", x: labelW - 10, y: y + rowH / 2 + 4, "text-anchor": "end" }, g);
      cl.textContent = r.label;
      const color = resolveColor(r.color, opts.colorVar || "--series-1");
      const by = y + (rowH - thick) / 2;
      const end = sx(r.value);
      s("path", { class: "mark", d: hBarPath(sx(0), end, by, thick), fill: color }, g);
      const neg = r.value < 0;
      const vt = s("text", { class: "val", x: end + (neg ? -6 : 6), y: y + rowH / 2 + 4, "text-anchor": neg ? "end" : "start" }, g);
      vt.textContent = r.valueText ?? format(r.value);
      const hit = s("rect", { class: "hit", x: 0, y, width, height: rowH, tabindex: 0,
        "aria-label": `${r.label}: ${r.valueText ?? format(r.value)}` }, g);
      bindHover(g, hit, { value: r.valueText ?? format(r.value), label: r.label, color, extra: r.extra });
    });
  });
}

/**
 * Vertical column chart over an ordered category axis (e.g. days).
 * rows: [{label, value, tick?}]  opts: {format, colorVar, ariaLabel, labelMax}
 */
export function columnChart(container, rows, opts = {}) {
  container.classList.add("chart");
  const format = opts.format || ((v) => fmt.int(v));
  responsive(container, () => {
    container.replaceChildren();
    if (!rows.length) { container.append(h("div", { class: "empty", text: "No data" })); return; }
    const width = Math.max(260, container.clientWidth);
    const height = opts.height || 220;
    const svg = s("svg", { width, height, role: "img", "aria-label": opts.ariaLabel || "Column chart" });
    container.append(svg);
    const hi0 = Math.max(1, ...rows.map((r) => r.value));
    const ticks = niceTicks(0, hi0, 4);
    const hi = ticks[ticks.length - 1];
    const left = Math.max(...ticks.map((t) => measure(svg, format(t), "tick"))) + 12;
    const top = 18, bottom = 24, right = 4;
    const plotH = height - top - bottom;
    const band = (width - left - right) / rows.length;
    const w = Math.max(2, Math.min(24, band - 2));
    const sy = (v) => top + plotH - (v / hi) * plotH;

    for (const t of ticks) {
      const y = Math.round(sy(t)) + 0.5;
      s("line", { class: t === 0 ? "baseline" : "grid-line", x1: left, x2: width - right, y1: y, y2: y }, svg);
      const tl = s("text", { class: "tick", x: left - 8, y: y + 4, "text-anchor": "end" }, svg);
      tl.textContent = format(t);
    }
    const every = Math.ceil(rows.length / Math.max(1, Math.floor((width - left) / 56)));
    const maxIdx = opts.labelMax === false ? -1 : rows.reduce((m, r, i) => (r.value > rows[m].value ? i : m), 0);
    rows.forEach((r, i) => {
      const cx = left + i * band + band / 2;
      const g = s("g", {}, svg);
      s("rect", { class: "mark-bg", x: cx - band / 2, y: top, width: band, height: plotH, fill: "transparent", rx: 4 }, g);
      const color = cssVar(opts.colorVar || "--series-1");
      s("path", { class: "mark", d: vBarPath(cx - w / 2, w, sy(0), sy(r.value)), fill: color }, g);
      if (i % every === 0) {
        const tl = s("text", { class: "tick", x: cx, y: height - 6, "text-anchor": "middle" }, svg);
        tl.textContent = r.tick ?? r.label;
      }
      if (i === maxIdx && r.value > 0) {
        const vt = s("text", { class: "val", x: cx, y: sy(r.value) - 6, "text-anchor": "middle" }, g);
        vt.textContent = format(r.value);
      }
      const hit = s("rect", { class: "hit", x: cx - band / 2, y: top, width: band, height: plotH + 2, tabindex: 0,
        "aria-label": `${r.label}: ${format(r.value)}` }, g);
      bindHover(g, hit, { value: format(r.value), label: r.label, color });
    });
  });
}

/** Simple data table. columns: [{key, label, numeric?, format?}] */
export function dataTable(columns, rows) {
  return h("div", { class: "table-wrap" },
    h("table", { class: "data" },
      h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: c.numeric ? "n" : null, text: c.label })))),
      h("tbody", {}, rows.map((r) => h("tr", {}, columns.map((c) => {
        const v = typeof c.key === "function" ? c.key(r) : r[c.key];
        return h("td", { class: c.numeric ? "n" : null, text: c.format ? c.format(v, r) : v ?? "—" });
      })))),
    ));
}

/** Chart/table switcher: renders into `host`, a segmented control into `controls`. */
export function chartOrTable(host, controls, renderChart, renderTable) {
  let mode = host.__mode || "chart";
  const btnChart = h("button", { type: "button", "aria-pressed": "true", text: "Chart" });
  const btnTable = h("button", { type: "button", "aria-pressed": "false", text: "Table" });
  const paint = () => {
    host.__mode = mode;
    btnChart.setAttribute("aria-pressed", String(mode === "chart"));
    btnTable.setAttribute("aria-pressed", String(mode === "table"));
    host.replaceChildren();
    if (host.__ro) { host.__ro.disconnect(); host.__ro = null; host.__draw = null; }
    if (mode === "chart") renderChart(host); else host.append(renderTable());
  };
  btnChart.onclick = () => { mode = "chart"; paint(); };
  btnTable.onclick = () => { mode = "table"; paint(); };
  controls.replaceChildren(h("div", { class: "seg", role: "group", "aria-label": "View" }, btnChart, btnTable));
  paint();
}
