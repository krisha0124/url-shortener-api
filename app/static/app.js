import { $, api, ApiError, chartOrTable, columnChart, copyText, dataTable, fmt, h, hBarChart, initThemeToggle, toast } from "/static/ui.js";

initThemeToggle($("#theme-toggle"));

const STORE = "shortlinks.v1";
const ALIAS_RE = /^[A-Za-z0-9_-]{3,32}$/;
const DAY = 86_400_000;
const rtf = new Intl.RelativeTimeFormat("en-US", { numeric: "auto" });

const state = { links: load(), live: new Map(), selected: null, detailsTimer: null };

function load() {
  try { return JSON.parse(localStorage.getItem(STORE)) || []; } catch { return []; }
}
function save() { localStorage.setItem(STORE, JSON.stringify(state.links.slice(0, 100))); }

function relTime(iso) {
  const diff = new Date(iso).getTime() - Date.now();
  const abs = Math.abs(diff);
  const [n, unit] = abs < 60_000 ? [diff / 1000, "second"] : abs < 3_600_000 ? [diff / 60_000, "minute"]
    : abs < DAY ? [diff / 3_600_000, "hour"] : [diff / DAY, "day"];
  return rtf.format(Math.round(n), unit);
}

function linkStatus(link, live) {
  if (live === "missing") return { cls: "neutral", text: "Deleted" };
  if (!link.expires_at) return { cls: "good", text: "Active" };
  const left = new Date(link.expires_at).getTime() - Date.now();
  if (left <= 0) return { cls: "critical", text: "Expired" };
  return { cls: left < DAY ? "warning" : "good", text: `Expires ${relTime(link.expires_at)}` };
}

// ================================================================ health
async function refreshHealth() {
  const badge = $("#health-badge");
  try {
    const { data } = await api("/health");
    badge.className = `badge ${data.redis ? "good" : "warning"} hide-sm`;
    badge.textContent = data.redis ? "All systems normal" : "Cache offline";
    $("#footer").replaceChildren(...[
      h("span", {}, h("i", { class: `dot ${data.redis ? "good" : "warning"}` }),
        data.redis ? "Redis cache connected" : "Redis unavailable: redirects are served from Postgres"),
      h("span", { text: "Clicks are logged in the background, so counts can lag a second or two." }),
      data.clicks_dropped ? h("span", { text: `${fmt.int(data.clicks_dropped)} clicks dropped under load` }) : null,
    ].filter(Boolean));
  } catch {
    badge.className = "badge critical hide-sm";
    badge.textContent = "Service unreachable";
  }
}
refreshHealth();
setInterval(refreshHealth, 10_000);

// ================================================================ create
$("#alias-prefix").textContent = `${location.host}/`;

$("#expiry").addEventListener("change", () => {
  const custom = $("#expiry").value === "custom";
  $("#expiry-at-field").hidden = !custom;
  if (custom && !$("#expiry-at").value) {
    const d = new Date(Date.now() + 7 * DAY);
    d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
    $("#expiry-at").value = d.toISOString().slice(0, 16);
  }
});

$("#alias").addEventListener("input", () => {
  const v = $("#alias").value.trim();
  const hint = $("#alias-hint");
  const bad = v && !ALIAS_RE.test(v);
  hint.classList.toggle("error", Boolean(bad));
  hint.textContent = bad ? "Use 3–32 letters, numbers, - or _" : "3–32 letters, numbers, - or _";
});

function showError(msg) {
  const el = $("#create-error");
  el.textContent = msg;
  el.hidden = !msg;
}

function showQuota(headers) {
  const left = headers?.get("x-ratelimit-remaining"), limit = headers?.get("x-ratelimit-limit");
  if (left == null) return;
  $("#quota").textContent = `${left} of ${limit} quick creations left. The allowance refills over time, so normal use never hits it.`;
}

$("#create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showError("");
  const url = $("#url").value.trim();
  try {
    const u = new URL(url);
    if (!["http:", "https:"].includes(u.protocol)) throw new Error();
  } catch {
    showError("Enter a full web address starting with http:// or https://");
    $("#url").focus();
    return;
  }
  const body = { url };
  const alias = $("#alias").value.trim();
  if (alias) {
    if (!ALIAS_RE.test(alias)) { showError("Custom alias must be 3–32 letters, numbers, - or _"); $("#alias").focus(); return; }
    body.custom_alias = alias;
  }
  const exp = $("#expiry").value;
  if (exp === "custom") {
    const at = $("#expiry-at").value;
    if (!at || new Date(at) <= new Date()) { showError("Choose an expiry date in the future"); return; }
    body.expires_at = new Date(at).toISOString();
  } else if (exp) {
    body.expires_in_seconds = Number(exp);
  }

  const btn = $("#create-btn");
  btn.disabled = true;
  try {
    const { data, headers } = await api("/api/links", { method: "POST", body });
    showQuota(headers);
    const { delete_token, ...link } = data;
    state.links.unshift({ ...link, delete_token });
    save();
    state.live.set(link.code, link);
    renderCreated(data);
    renderLinks();
    select(link.code);
    $("#url").value = "";
    $("#alias").value = "";
  } catch (ex) {
    if (!(ex instanceof ApiError)) { showError("Could not reach the service. Is it running?"); return; }
    showQuota(ex.headers);
    if (ex.status === 429) showError(`Slow down: too many links in a short time. Try again in ${ex.headers.get("retry-after") || "a few"} seconds.`);
    else if (ex.status === 409) showError(`“${alias}” is already taken. Try another alias.`);
    else showError(String(ex.message).replace(/^url: /, "").replace(/^Value error, /, ""));
  } finally {
    btn.disabled = false;
  }
});

function renderCreated(link) {
  const box = $("#created");
  box.hidden = false;
  box.replaceChildren(h("div", { class: "result" },
    h("div", { class: "result-top" },
      h("span", { class: "badge good", text: "Link ready" }),
      h("a", { class: "short-url", href: link.short_url, target: "_blank", rel: "noopener", text: link.short_url }),
      h("div", { class: "spacer", style: { flex: 1 } }),
      h("button", { class: "btn primary sm", type: "button", text: "Copy", onclick: () => copyText(link.short_url) }),
      h("a", { class: "btn sm", href: link.short_url, target: "_blank", rel: "noopener", text: "Open" }),
    ),
    h("div", { class: "dest", text: `→ ${link.target_url}` }),
    h("div", { class: "token-box" },
      h("span", { text: link.expires_at ? `Expires ${fmt.date(link.expires_at)}.` : "Never expires." }),
      h("span", { text: "Delete token (shown once, saved in this browser):" }),
      h("code", { text: link.delete_token }),
      h("button", { class: "btn ghost sm", type: "button", text: "Copy token", onclick: () => copyText(link.delete_token) }),
    ),
  ));
}

// ================================================================ your links
async function refreshLive() {
  const recent = state.links.slice(0, 25);
  await Promise.all(recent.map(async (l) => {
    try {
      const { data } = await api(`/api/links/${encodeURIComponent(l.code)}`);
      state.live.set(l.code, data);
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 404) state.live.set(l.code, "missing");
    }
  }));
  renderLinks();
}

let lastCounts = new Map();
function renderLinks() {
  const host = $("#links");
  if (!state.links.length) {
    host.replaceChildren(h("div", { class: "empty" },
      h("strong", { text: "No links yet" }),
      h("div", { class: "small", style: { marginTop: "4px" }, text: "Shorten a URL above and it will appear here with live click counts." })));
    return;
  }
  const rows = state.links.map((l) => {
    const live = state.live.get(l.code);
    const clicks = live && live !== "missing" ? live.click_count : null;
    const st = linkStatus(l, live);
    const changed = clicks != null && lastCounts.has(l.code) && lastCounts.get(l.code) !== clicks;
    if (clicks != null) lastCounts.set(l.code, clicks);
    const tr = h("tr", { class: state.selected === l.code ? "selected" : null, tabindex: 0, "aria-label": `Details for ${l.code}` },
      h("td", { class: "code-cell" },
        h("a", { href: l.short_url, target: "_blank", rel: "noopener", text: `/${l.code}`, onclick: (e) => e.stopPropagation() })),
      h("td", { class: "dest-cell hide-xs", title: l.target_url, text: l.target_url.replace(/^https?:\/\//, "") }),
      h("td", { class: `n ${changed ? "bump" : ""}`, text: clicks == null ? "—" : fmt.int(clicks) }),
      h("td", { class: "hide-xs muted", title: fmt.date(l.created_at), text: relTime(l.created_at) }),
      h("td", {}, h("span", { class: `badge ${st.cls}`, text: st.text })),
      h("td", {}, h("div", { class: "actions" },
        h("button", { class: "btn ghost", type: "button", text: "Copy", "aria-label": `Copy ${l.short_url}`,
          onclick: (e) => { e.stopPropagation(); copyText(l.short_url); } }),
        live === "missing"
          ? h("button", { class: "btn ghost", type: "button", text: "Remove", onclick: (e) => { e.stopPropagation(); forget(l.code); } })
          : h("button", { class: "btn ghost danger", type: "button", text: "Delete", "aria-label": `Delete ${l.code}`,
            onclick: (e) => { e.stopPropagation(); remove(l); } }),
      )),
    );
    tr.addEventListener("click", () => select(l.code));
    tr.addEventListener("keydown", (e) => { if (e.key === "Enter") select(l.code); });
    return tr;
  });
  host.replaceChildren(h("div", { class: "table-wrap" }, h("table", { class: "data links" },
    h("thead", {}, h("tr", {},
      h("th", { text: "Short link" }), h("th", { class: "hide-xs", text: "Destination" }), h("th", { class: "n", text: "Clicks" }),
      h("th", { class: "hide-xs", text: "Created" }), h("th", { text: "Status" }), h("th", { class: "n", text: "" }))),
    h("tbody", {}, rows))));
}

function forget(code) {
  state.links = state.links.filter((l) => l.code !== code);
  save();
  if (state.selected === code) select(null);
  renderLinks();
}

async function remove(link) {
  if (!confirm(`Delete ${link.short_url}? People using it will get “not found”.`)) return;
  try {
    await api(`/api/links/${encodeURIComponent(link.code)}`, { method: "DELETE", headers: { "X-Delete-Token": link.delete_token } });
    toast("Link deleted");
    if ($("#created .short-url")?.textContent === link.short_url) $("#created").hidden = true;
    forget(link.code);
  } catch (ex) {
    toast(ex instanceof ApiError && ex.status === 404 ? "Already deleted" : `Could not delete: ${ex.message}`);
    if (ex instanceof ApiError && ex.status === 404) forget(link.code);
  }
}

$("#lookup-form").addEventListener("submit", (e) => {
  e.preventDefault();
  let code = $("#lookup").value.trim();
  try { code = new URL(code).pathname.slice(1) || code; } catch { /* plain code */ }
  if (code) select(code);
});

// ================================================================ details
function select(code) {
  state.selected = code;
  clearTimeout(state.detailsTimer);
  renderLinks();
  renderDetails(true);
}

function detailsEmpty() {
  $("#details").replaceChildren(
    h("div", { class: "card-head" }, h("div", {}, h("h2", { text: "Link analytics" }), h("p", { class: "card-sub", text: "Clicks per day and where they came from" }))),
    h("div", { class: "empty small", text: "Select a link to see its analytics." }));
}

async function renderDetails(first = false) {
  const code = state.selected;
  if (!code) { detailsEmpty(); return; }
  const panel = $("#details");
  if (first) panel.classList.add("loading-frame");
  try {
    const [{ data: link }, { data: stats }] = await Promise.all([
      api(`/api/links/${encodeURIComponent(code)}`),
      api(`/api/links/${encodeURIComponent(code)}/stats`),
    ]);
    if (state.selected !== code) return;
    paintDetails(link, stats, first);
  } catch (ex) {
    if (state.selected !== code) return;
    panel.replaceChildren(
      h("div", { class: "card-head" }, h("div", {}, h("h2", { text: `/${code}` }))),
      h("div", { class: "empty small", text: ex instanceof ApiError && ex.status === 404 ? "No link with that code exists." : "Could not load analytics." }));
    return;
  } finally {
    panel.classList.remove("loading-frame");
  }
  state.detailsTimer = setTimeout(() => renderDetails(), 5000);
}

function last30(stats) {
  const byDay = new Map(stats.last_30_days.map((d) => [d.date, d.clicks]));
  const today = Date.now();
  return Array.from({ length: 30 }, (_, i) => {
    const d = new Date(today - (29 - i) * DAY);
    const iso = d.toISOString().slice(0, 10);
    const utc = new Date(`${iso}T00:00:00Z`);
    return {
      label: utc.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" }),
      tick: utc.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" }),
      value: byDay.get(iso) || 0,
    };
  });
}

function refLabel(ref) {
  try { const u = new URL(ref); return u.host + (u.pathname === "/" ? "" : u.pathname); } catch { return ref; }
}

function paintDetails(link, stats, first) {
  const days = last30(stats);
  const week = days.slice(-7).reduce((a, d) => a + d.value, 0);
  const busiest = days.reduce((m, d) => (d.value > m.value ? d : m), days[0]);
  const own = state.links.find((l) => l.code === link.code);
  const st = linkStatus(link);
  const sig = JSON.stringify([stats, link.click_count]);
  if (!first && $("#details").dataset.sig === sig) return; // nothing new: keep tooltips and table/chart choice steady
  $("#details").dataset.sig = sig;

  const chart = h("div"), refHost = h("div"), refCtl = h("div");
  $("#details").replaceChildren(
    h("div", { class: "card-head" },
      h("div", { style: { minWidth: 0 } },
        h("h2", {}, h("a", { class: "short-url", style: { fontSize: "17px" }, href: link.short_url, target: "_blank", rel: "noopener", text: link.short_url.replace(/^https?:\/\//, "") })),
        h("div", { class: "detail-url", text: `→ ${link.target_url}` })),
      h("span", { class: `badge ${st.cls}`, text: st.text })),
    h("div", { class: "details-tiles" },
      tile("Total clicks", fmt.int(stats.total_clicks)),
      tile("Last 7 days", fmt.int(week)),
      tile("Busiest day", busiest.value ? busiest.tick : "—", busiest.value ? `${fmt.int(busiest.value)} clicks` : "No clicks yet")),
    h("div", { class: "section-title", text: "Clicks per day, last 30 days (UTC)" }),
    chart,
    h("div", { class: "row between" }, h("div", { class: "section-title", text: "Top referrers" }), refCtl),
    refHost,
    h("div", { class: "row", style: { marginTop: "14px" } },
      h("button", { class: "btn sm", type: "button", text: "Copy link", onclick: () => copyText(link.short_url) }),
      h("a", { class: "btn sm", href: link.short_url, target: "_blank", rel: "noopener", text: "Open" }),
      h("span", { class: "small muted", text: `Created ${fmt.date(link.created_at)}${link.is_custom ? " · custom alias" : ""}` }),
      own ? null : h("span", { class: "small muted", text: "· not created in this browser" })),
  );
  columnChart(chart, days, { ariaLabel: "Clicks per day", height: 180 });
  if (!stats.top_referrers.length) {
    refHost.replaceChildren(h("div", { class: "empty small", style: { padding: "16px" },
      text: "No referrers yet. Direct visits, apps and privacy settings don’t send one." }));
  } else {
    const rows = stats.top_referrers.map((r) => ({ label: refLabel(r.referrer), value: r.clicks, extra: r.referrer }));
    chartOrTable(refHost, refCtl,
      (el) => hBarChart(el, rows, { format: (v) => fmt.int(v), ariaLabel: "Top referrers", maxLabel: 180 }),
      () => dataTable([{ key: "extra", label: "Referrer" }, { key: "value", label: "Clicks", numeric: true, format: (v) => fmt.int(v) }], rows));
  }
}

function tile(label, value, note) {
  return h("div", { class: "tile" }, h("div", { class: "tile-label", text: label }), h("div", { class: "tile-value", text: value }),
    note ? h("div", { class: "tile-note", text: note }) : null);
}

// ================================================================ start
renderLinks();
if (state.links[0]) select(state.links[0].code); else detailsEmpty();
refreshLive();
setInterval(refreshLive, 5000);
