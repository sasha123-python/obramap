// admin.html controller: Denuncias y sanciones (reports queue, user search/filters, read-only chat, warnings 1-3, ban/unban, journal).
import { api } from "./api.js";
import { getUser, loadMe, onAuthChange, refreshAdminBadge, requireAuth } from "./auth.js";
import { t, tp } from "./i18n.js";
import {
  $, ICON_SRC, askText, busy, catName, closeModal, debounce, errorState, esc, fmtDate, hideLoading, money, openLightbox, openModal,
  reasonLabel, toast, toastError,
} from "./ui.js";

// labels: admin.rf.<key>, admin.uf.<key>, admin.target.<key>, admin.rstate.<key>, admin.action.<key>
const REPORT_FILTERS = ["open", "resolved", "dismissed", "all"];
const USER_FILTERS = ["all", "warned", "banned"];
const TARGET_ICON = { profile: "👤", chat: "💬", job: "🏗" };
const REPORT_STATE = { open: "st-open", resolved: "st-done", dismissed: "st-wait" };
const JOURNAL_ACTIONS = ["warn", "unwarn", "ban", "unban", "dismiss_report", "view_chat", "delete_photo"];
const targetLabel = (k) => (k in TARGET_ICON ? `${TARGET_ICON[k]} ${t(`admin.target.${k}`)}` : k);
const stateOf = (s) => [s in REPORT_STATE ? t(`admin.rstate.${s}`) : s, REPORT_STATE[s] || "st-wait"];
const actionLabel = (a) => (JOURNAL_ACTIONS.includes(a) ? t(`admin.action.${a}`) : a);
const roleLabel = (r) => t(r === "contractor" ? "chat.role_pro" : "chat.role_client");

const st = {
  tab: "reports", // reports | users | stats
  rFilter: "open", uFilter: "all", q: "", statsDays: 30,
  reports: [], users: [], stats: null, platformStats: null,
  listSeq: 0, detailSeq: 0,
  currentReport: null, currentUser: null,
  modal: null, // { action: "warn"|"ban"|"unban", userId, userName, reportId, defaultReason, needsPassword }
  pushed: false,
};

const dt = (iso) => (iso ? fmtDate(iso, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");
const day = (iso) => (iso ? fmtDate(iso, { day: "numeric", month: "short", year: "numeric" }) : "—");
const SPINNER = () => `<div class="spin adm-spin" role="status" aria-label="${esc(t("common.loading"))}"></div>`;
const safeUrl = (u) => (typeof u === "string" && /^\/(?!\/)/.test(u) ? u : null);

export async function initAdminPage() {
  await loadMe();
  await boot();
  hideLoading();
  if (getUser()?.is_admin) import("./tour.js").then(m => m.maybeAutoStartTour("admin"));
  onAuthChange((u) => (u ? location.reload() : gate("login")));
  window.addEventListener("hashchange", (e) => {
    st.pushed = /^#[ru]-\d+$/.test(location.hash) && !new URL(e.oldURL).hash;
    route();
  });
  bindSanctionForm();
}

async function boot() {
  const u = getUser();
  if (!u) return gate("login");
  if (!u.is_admin) return gate("forbidden");
  renderShell();
  await loadList();
  route();
}

function gate(kind) {
  closeModal("sanctionOverlay");
  document.body.classList.remove("adm-detail-open");
  const box = $("#content");
  if (kind === "login") {
    box.innerHTML = `<div class="panel adm-gate"><div class="empty-icon">🔒</div>
      <h1 class="adm-gate-title">${esc(t("admin.gate_login_title"))}</h1>
      <p class="muted">${esc(t("admin.gate_login_text"))}</p>
      <button class="btn btn-primary adm-big" type="button" id="admLogin">${esc(t("nav.login"))}</button></div>`;
    $("#admLogin").addEventListener("click", () => requireAuth("login").then(() => location.reload()));
  } else {
    box.innerHTML = `<div class="panel adm-gate"><div class="empty-icon">⛔</div>
      <h1 class="adm-gate-title">${esc(t("admin.gate_forbidden_title"))}</h1>
      <p class="muted">${esc(t("admin.gate_forbidden_text"))}</p>
      <a class="btn btn-ghost adm-big" href="./">← ${esc(t("common.go_map"))}</a></div>`;
  }
}

function renderShell() {
  $("#content").innerHTML = `
    <h1 class="h1">${esc(t("admin.title"))}</h1>
    <p class="muted">${esc(t("admin.subtitle"))}</p>
    <div class="adm-stats" id="admStats">${statsHtml(null)}</div>
    <div class="tabs adm-tabs" role="tablist">
      <button class="tab active" type="button" data-tab="reports" role="tab">${esc(t("admin.tab_reports"))} <span class="count-badge" id="admTabBadge" hidden></span></button>
      <button class="tab" type="button" data-tab="users" role="tab">${esc(t("admin.tab_users"))}</button>
      <button class="tab" type="button" data-tab="stats" role="tab">${esc(t("admin.tab_stats"))}</button>
    </div>
    <div class="adm-toolbar" id="admToolbar">
      <div class="adm-filters" id="admFilters" role="group" aria-label="${esc(t("admin.filters"))}"></div>
      <input class="fi adm-search" type="search" id="admSearch" placeholder="${esc(t("admin.search_reports"))}"
             aria-label="${esc(t("index.search"))}" maxlength="100" autocomplete="off">
    </div>
    <section class="adm-stats-pane" id="admStatsPane" hidden></section>
    <div class="adm-layout" id="admLayout">
      <section class="adm-list" id="admList" aria-live="polite">${SPINNER()}</section>
      <section class="adm-detail" id="admDetail" hidden aria-label="${esc(t("admin.detail"))}">
        <div class="adm-detail-bar">
          <button class="btn btn-ghost btn-sm" type="button" id="admBack">← ${esc(t("common.back"))}</button>
          <span class="adm-detail-id" id="admDetailId"></span>
        </div>
        <div class="adm-detail-body" id="admDetailBody"></div>
      </section>
    </div>
    <details class="panel adm-journal" id="admJournal">
      <summary>${esc(t("admin.journal"))}</summary>
      <div id="admJournalBody">${SPINNER()}</div>
    </details>`;

  renderFilterPills();

  $(".adm-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tab]");
    if (!b || b.dataset.tab === st.tab) return;
    st.tab = b.dataset.tab;
    st.q = "";
    $("#admSearch").value = "";
    $("#admSearch").placeholder = t(st.tab === "reports" ? "admin.search_reports" : "admin.search_users");
    for (const tabEl of document.querySelectorAll(".adm-tabs [data-tab]")) tabEl.classList.toggle("active", tabEl.dataset.tab === st.tab);
    const isStats = st.tab === "stats";
    $("#admToolbar").hidden = isStats;
    $("#admLayout").hidden = isStats;
    $("#admStatsPane").hidden = !isStats;
    if (isStats) {
      closeDetail();
      loadPlatformStats();
    } else {
      renderFilterPills();
      closeDetail();
      loadList();
    }
  });

  $("#admFilters").addEventListener("click", (e) => {
    const b = e.target.closest("[data-filter]");
    if (!b) return;
    const f = b.dataset.filter;
    if (st.tab === "reports") { if (f === st.rFilter) return; st.rFilter = f; }
    else { if (f === st.uFilter) return; st.uFilter = f; }
    renderFilterPills();
    loadList();
  });

  const search = debounce(() => {
    const q = $("#admSearch").value.trim();
    if (q === st.q) return;
    st.q = q;
    loadList();
  }, 300);
  $("#admSearch").addEventListener("input", search);
  $("#admBack").addEventListener("click", backToList);
  $("#admDetail").addEventListener("click", onDetailClick);
  $("#admJournal").addEventListener("toggle", (e) => { if (e.currentTarget.open) loadJournal(); });
}

function renderFilterPills() {
  const reports = st.tab === "reports";
  const list = reports ? REPORT_FILTERS : USER_FILTERS;
  const active = reports ? st.rFilter : st.uFilter;
  $("#admFilters").innerHTML = list.map((k) =>
    `<button type="button" class="filter-btn${k === active ? " active" : ""}" data-filter="${k}" aria-pressed="${k === active}">${esc(t(`admin.${reports ? "rf" : "uf"}.${k}`))}</button>`
  ).join("");
}

function statsHtml(s) {
  const v = (x) => (s ? x : "—");
  return `
    <div class="adm-stat"><div class="adm-stat-n accent">${v(s?.open_reports)}</div><div class="adm-stat-l">${esc(t("admin.open_reports"))}</div></div>
    <div class="adm-stat"><div class="adm-stat-n">${v(s?.warned_users)}</div><div class="adm-stat-l">${esc(t("admin.warned_users"))}</div></div>
    <div class="adm-stat"><div class="adm-stat-n" style="color:var(--red)">${v(s?.banned_users)}</div><div class="adm-stat-l">${esc(t("admin.banned_users"))}</div></div>`;
}

async function loadPlatformStats() {
  const pane = $("#admStatsPane");
  if (!pane) return;
  pane.innerHTML = SPINNER();
  try {
    const data = await api.get("/admin/stats", { days: st.statsDays });
    st.platformStats = data;
    renderPlatformStats(data);
  } catch (e) {
    if (e.status === 401) return gate("login");
    if (e.status === 403) return gate("forbidden");
    errorState(pane, e, loadPlatformStats);
  }
}

function svgLineChart(series, lines) {
  const W = 520, H = 165, padL = 28, padR = 10, padT = 12, padB = 24;
  const cw = W - padL - padR, ch = H - padT - padB;
  const maxVal = Math.max(1, ...series.flatMap(pt => lines.map(l => pt[l.key] || 0)));
  const n = Math.max(1, series.length - 1);
  const x = (i) => padL + (series.length === 1 ? cw / 2 : (i / n) * cw);
  const y = (v) => padT + ch - (v / maxVal) * ch;

  const grid = [0, 0.5, 1].map(f => {
    const gy = padT + ch * (1 - f);
    const lbl = Math.round(maxVal * f);
    return `<line x1="${padL}" y1="${gy.toFixed(1)}" x2="${W - padR}" y2="${gy.toFixed(1)}" stroke="#2e2e2e" stroke-dasharray="3,3"/>
      <text x="${padL - 5}" y="${(gy + 3).toFixed(1)}" text-anchor="end" fill="#888" font-size="10">${lbl}</text>`;
  }).join("");

  const paths = lines.map(l => {
    const pts = series.map((pt, i) => `${x(i).toFixed(1)},${y(pt[l.key] || 0).toFixed(1)}`).join(" ");
    const dots = series.length <= 31 ? series.map((pt, i) =>
      `<circle cx="${x(i).toFixed(1)}" cy="${y(pt[l.key] || 0).toFixed(1)}" r="2.5" fill="${l.color}"><title>${pt.day}: ${pt[l.key] || 0}</title></circle>`
    ).join("") : "";
    return `<polyline fill="none" stroke="${l.color}" stroke-width="2" stroke-linejoin="round" points="${pts}"/>${dots}`;
  }).join("");

  const firstLbl = series[0]?.day?.slice(5) || "";
  const midLbl = series[Math.floor(series.length / 2)]?.day?.slice(5) || "";
  const lastLbl = series[series.length - 1]?.day?.slice(5) || "";
  const xLbls = `<text x="${padL}" y="${H - 4}" fill="#888" font-size="10">${esc(firstLbl)}</text>
    <text x="${(padL + cw / 2).toFixed(1)}" y="${H - 4}" text-anchor="middle" fill="#888" font-size="10">${esc(midLbl)}</text>
    <text x="${W - padR}" y="${H - 4}" text-anchor="end" fill="#888" font-size="10">${esc(lastLbl)}</text>`;

  return `<svg class="adm-chart-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${grid}${paths}${xLbls}</svg>
    <div class="adm-legend">${lines.map(l => `<span><i style="background:${l.color}"></i>${esc(l.label)}</span>`).join("")}</div>`;
}

function barsHtml(items, labelFn = (x) => x) {
  if (!items?.length) return `<p class="muted">—</p>`;
  const max = Math.max(1, ...items.map(i => i.count));
  return `<div class="adm-bars">${items.map(i => `
    <div class="adm-bar-row">
      <span class="adm-bar-name" title="${esc(labelFn(i.name))}">${esc(labelFn(i.name))}</span>
      <div class="adm-bar-track"><div class="adm-bar-fill" style="width:${Math.round((i.count / max) * 100)}%"></div></div>
      <span class="adm-bar-val">${i.count}</span>
    </div>`).join("")}</div>`;
}

function renderPlatformStats(d) {
  const pane = $("#admStatsPane");
  if (!pane) return;
  const tot = d.totals;
  pane.innerHTML = `
    <div class="row" style="justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px">
      <div class="adm-filters" id="admStatsRange">
        ${[7, 30, 90].map(n => `<button type="button" class="filter-btn${d.days === n ? " active" : ""}" data-days="${n}">${esc(t(`admin.days_${n}`))}</button>`).join("")}
      </div>
      <span class="hint">${esc(d.last_computed_at ? t("admin.updated_at", { date: dt(d.last_computed_at) }) : t("admin.stats_pending"))}</span>
    </div>
    <div class="adm-kpi-grid">
      <div class="adm-kpi"><div class="adm-kpi-n">${tot.new_users}</div><div class="adm-kpi-l">${esc(t("admin.new_users"))}</div>
        <div class="adm-kpi-sub">${esc(t("admin.clients"))}: ${tot.new_clients} · ${esc(t("admin.contractors"))}: ${tot.new_contractors}</div></div>
      <div class="adm-kpi"><div class="adm-kpi-n">${tot.new_jobs}</div><div class="adm-kpi-l">${esc(t("admin.new_jobs"))}</div></div>
      <div class="adm-kpi"><div class="adm-kpi-n">${tot.new_chats}</div><div class="adm-kpi-l">${esc(t("admin.new_chats"))}</div></div>
      <div class="adm-kpi"><div class="adm-kpi-n">${tot.new_reports}</div><div class="adm-kpi-l">${esc(t("admin.new_reports"))}</div></div>
      <div class="adm-kpi"><div class="adm-kpi-n" style="color:var(--red)">${tot.new_bans}</div><div class="adm-kpi-l">${esc(t("admin.new_bans"))}</div></div>
    </div>
    <div class="adm-charts">
      <div class="adm-chart-card">
        <h3>${esc(t("admin.new_users"))}</h3>
        ${svgLineChart(d.series, [
          { key: "new_clients", label: t("admin.clients"), color: "#f5a623" },
          { key: "new_contractors", label: t("admin.contractors"), color: "#22c55e" },
        ])}
      </div>
      <div class="adm-chart-card">
        <h3>${esc(t("admin.new_jobs"))} / ${esc(t("admin.new_chats"))}</h3>
        ${svgLineChart(d.series, [
          { key: "new_jobs", label: t("admin.new_jobs"), color: "#f5a623" },
          { key: "new_chats", label: t("admin.new_chats"), color: "#38bdf8" },
        ])}
      </div>
      <div class="adm-chart-card">
        <h3>${esc(t("admin.new_reports"))} / ${esc(t("admin.new_bans"))}</h3>
        ${svgLineChart(d.series, [
          { key: "new_reports", label: t("admin.new_reports"), color: "#f97316" },
          { key: "new_bans", label: t("admin.new_bans"), color: "#e8380e" },
        ])}
      </div>
      <div class="adm-chart-card">
        <h3>${esc(t("admin.top_categories"))}</h3>
        ${barsHtml(d.top_categories, catName)}
      </div>
      <div class="adm-chart-card">
        <h3>${esc(t("admin.top_districts"))}</h3>
        ${barsHtml(d.top_districts)}
      </div>
    </div>`;

  $("#admStatsRange")?.addEventListener("click", (e) => {
    const b = e.target.closest("[data-days]");
    if (!b || +b.dataset.days === st.statsDays) return;
    st.statsDays = +b.dataset.days;
    loadPlatformStats();
  });
}

// ── list ──
async function loadList() {
  const box = $("#admList");
  if (!box) return;
  const my = ++st.listSeq;
  box.classList.add("is-loading");
  try {
    if (st.tab === "reports") {
      const r = await api.get("/admin/reports", { filter: st.rFilter, q: st.q });
      if (my !== st.listSeq) return;
      st.reports = r.items || [];
      st.stats = r.stats;
      $("#admStats").innerHTML = statsHtml(r.stats);
      const badge = $("#admTabBadge");
      if (badge) { badge.textContent = r.stats?.open_reports || ""; badge.hidden = !r.stats?.open_reports; }
      renderReportsList();
    } else {
      const [users, repMeta] = await Promise.all([
        api.get("/admin/users", { filter: st.uFilter, q: st.q }),
        api.get("/admin/reports", { filter: "open" }),
      ]);
      if (my !== st.listSeq) return;
      st.users = users || [];
      st.stats = repMeta.stats;
      $("#admStats").innerHTML = statsHtml(repMeta.stats);
      renderUsersList();
    }
  } catch (e) {
    if (my !== st.listSeq) return;
    if (e.status === 401) return gate("login");
    if (e.status === 403) return gate("forbidden");
    errorState(box, e, loadList);
  } finally {
    if (my === st.listSeq) box.classList.remove("is-loading");
  }
}

function userBadges(u) {
  const out = [];
  if (u.banned_at) out.push(`<span class="adm-badge kind-cb">🚫 ${esc(t("admin.banned"))}</span>`);
  else if (u.warnings_count > 0) out.push(`<span class="adm-badge st-open">⚠️ ${u.warnings_count}/3</span>`);
  return out.join("");
}

function renderReportsList() {
  const box = $("#admList");
  if (!st.reports.length) {
    box.innerHTML = `<div class="empty"><div class="empty-icon">${st.rFilter === "open"
      ? `<img class="ic" src="${ICON_SRC("sin-disputas")}" srcset="/assets/icons/sin-disputas@2x.webp 2x" alt="" width="64" height="64">`
      : "🗂"}</div>
      <div class="empty-txt">${esc(t(st.rFilter === "open" ? "admin.no_open_reports" : "admin.no_reports"))}</div></div>`;
    return;
  }
  box.innerHTML = st.reports.map((r) => {
    const [sl, sc] = stateOf(r.status);
    return `<a class="adm-row" href="#r-${r.id}" data-id="r-${r.id}">
      <div class="adm-row-top">
        <span class="adm-badge kind-internal">${esc(targetLabel(r.target_type))}</span>
        <span class="adm-badge ${sc}">${esc(sl)}</span>
        ${userBadges(r.reported_user)}
      </div>
      <div class="adm-row-title">${esc(reasonLabel(r.reason))}${r.job_title ? ` · ${esc(r.job_title)}` : ""}</div>
      <div class="muted" style="font-size:12px">${esc(r.comment.slice(0, 140))}${r.comment.length > 140 ? "…" : ""}</div>
      <div class="adm-parties">
        <div class="adm-party"><span class="adm-party-l">${esc(t("admin.reported"))}</span><span class="adm-pname">${esc(r.reported_user.name)}</span><small>${esc(r.reported_user.email)}</small></div>
        <div class="adm-party"><span class="adm-party-l">${esc(t("admin.reporter"))}</span><span class="adm-pname">${esc(r.reporter.name)}</span><small>${esc(r.reporter.email)}</small></div>
      </div>
      <div class="adm-dates"><span>${day(r.created_at)}</span><span class="adm-pid">#${r.id}</span></div>
    </a>`;
  }).join("");
  markActive();
}

function renderUsersList() {
  const box = $("#admList");
  if (!st.users.length) {
    box.innerHTML = `<div class="empty"><div class="empty-icon">👤</div><div class="empty-txt">${esc(t("admin.no_users"))}</div></div>`;
    return;
  }
  box.innerHTML = st.users.map((u) => `<a class="adm-row" href="#u-${u.id}" data-id="u-${u.id}">
    <div class="adm-row-top">
      <span class="adm-badge kind-internal">${esc(roleLabel(u.role))}</span>
      ${userBadges(u)}
      ${u.open_reports_count ? `<span class="adm-badge st-wait">${esc(tp("count.open_report", u.open_reports_count))}</span>` : ""}
    </div>
    <div class="adm-row-title">${esc(u.name)}</div>
    <div class="muted" style="font-size:12px">${esc(u.email)}</div>
    <div class="adm-dates"><span>${esc(t("admin.joined", { date: day(u.created_at) }))}</span><span class="adm-pid">#${u.id}</span></div>
  </a>`).join("");
  markActive();
}

function markActive() {
  const curKey = location.hash.slice(1);
  for (const a of document.querySelectorAll("#admList .adm-row")) a.classList.toggle("active", a.dataset.id === curKey);
}

// ── routing / detail ──
function route() {
  if (!$("#admDetail")) return;
  const rm = /^#r-(\d+)$/.exec(location.hash);
  const um = /^#u-(\d+)$/.exec(location.hash);
  if (rm) openReportDetail(+rm[1]);
  else if (um) openUserDetail(+um[1]);
  else closeDetail();
}

function backToList() {
  if (st.pushed) return history.back();
  history.pushState(null, "", location.pathname + location.search);
  closeDetail();
}

function showDetailPanel() {
  $("#admDetail").hidden = false;
  $("#admLayout").classList.add("has-detail");
  document.body.classList.add("adm-detail-open");
}

function closeDetail() {
  const box = $("#admDetail");
  if (!box) return;
  st.detailSeq++;
  st.currentReport = null;
  st.currentUser = null;
  box.hidden = true;
  $("#admLayout").classList.remove("has-detail");
  document.body.classList.remove("adm-detail-open");
  markActive();
}

const section = (title, html, cls = "") => `<section class="panel adm-sec ${cls}"><h3 class="adm-sec-title">${title}</h3>${html}</section>`;

async function openReportDetail(id) {
  const my = ++st.detailSeq;
  showDetailPanel();
  markActive();
  $("#admDetailId").textContent = t("admin.report_n", { id });
  $("#admDetailBody").innerHTML = SPINNER();
  try {
    const d = await api.get(`/admin/reports/${id}`);
    if (my !== st.detailSeq) return;
    st.currentReport = d; st.currentUser = null;
    renderReportDetail(d);
  } catch (e) {
    if (my !== st.detailSeq) return;
    if (e.status === 401) return gate("login");
    if (e.status === 403) return gate("forbidden");
    errorState($("#admDetailBody"), e, () => openReportDetail(id));
  }
}

async function openUserDetail(id) {
  const my = ++st.detailSeq;
  showDetailPanel();
  markActive();
  $("#admDetailId").textContent = t("admin.user_n", { id });
  $("#admDetailBody").innerHTML = SPINNER();
  try {
    const d = await api.get(`/admin/users/${id}`);
    if (my !== st.detailSeq) return;
    st.currentUser = d; st.currentReport = null;
    renderUserDetail(d);
  } catch (e) {
    if (my !== st.detailSeq) return;
    if (e.status === 401) return gate("login");
    if (e.status === 403) return gate("forbidden");
    errorState($("#admDetailBody"), e, () => openUserDetail(id));
  }
}

function warningsHtml(list) {
  if (!list.length) return `<p class="muted">${esc(t("admin.no_warnings"))}</p>`;
  return `<ul class="adm-jlist">${list.map((w) => `<li>
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <div><b>${esc(reasonLabel(w.reason))}</b> ${w.revoked_at ? `<span class="tag tag-meta">${esc(t("admin.w_revoked"))}</span>` : `<span class="adm-badge st-open">${esc(t("admin.w_active"))}</span>`}
        <div class="hint">${esc(t("admin.by", { date: dt(w.created_at), email: w.admin_email }))}</div></div>
      ${!w.revoked_at ? `<button class="btn btn-ghost btn-sm" type="button" data-revoke="${w.id}">${esc(t("admin.revoke"))}</button>` : ""}
    </div>
    <div class="adm-j-comment">${esc(w.comment)}</div>
    ${w.revoked_at ? `<div class="hint" style="margin-top:4px">${esc(t("admin.revoked_on", { date: dt(w.revoked_at), comment: w.revoke_comment || "" }))}</div>` : ""}
  </li>`).join("")}</ul>`;
}

function sanctionActionsHtml(u, report = null) {
  const me = getUser();
  const actions = esc(t("admin.actions"));
  if (me && me.id === u.id) return section(actions, `<p class="muted">${esc(t("errors.no_self_warn_ban"))}</p>`, "adm-decide");
  const btns = [];
  if (!u.banned_at) {
    btns.push(`<button class="btn btn-primary adm-big" type="button" data-sanction="warn">⚠️ ${esc(t("admin.warn_btn", { n: u.warnings_count }))}</button>`);
    btns.push(`<button class="btn btn-danger adm-big" type="button" data-sanction="ban">🚫 ${esc(t("admin.ban_now"))}</button>`);
  } else {
    btns.push(`<button class="btn btn-ghost adm-big" type="button" data-sanction="unban">✅ ${esc(t("admin.unban"))}</button>`);
  }
  if (report && report.status === "open") {
    btns.push(`<button class="btn btn-ghost adm-big" type="button" data-dismiss="${report.id}">${esc(t("admin.dismiss"))}</button>`);
  }
  return section(actions, `<div class="adm-actions">${btns.join("")}</div>`, "adm-decide");
}

const bannedNote = (u) => (u.banned_at
  ? `<div class="adm-note bad">${esc(t("admin.banned_on", { date: dt(u.banned_at), reason: u.ban_reason || "" }))}</div>` : "");

function renderReportDetail(d) {
  const r = d.row, u = r.reported_user;
  const [sl, sc] = stateOf(r.status);
  $("#admDetailBody").innerHTML = `
    <section class="panel adm-sec adm-head">
      <div class="adm-row-top">
        <span class="adm-badge kind-internal">${esc(targetLabel(r.target_type))}</span>
        <span class="adm-badge ${sc}">${esc(sl)}</span>
        ${userBadges(u)}
      </div>
      <h2 class="adm-title">${esc(reasonLabel(r.reason))}</h2>
      <div class="muted adm-sub">${esc(t("admin.report_n", { id: r.id }))} · ${dt(r.created_at)}${r.job_title ? ` · ${esc(t("admin.job_title", { title: r.job_title }))}` : ""}</div>
      <div class="adm-parties">
        <div class="adm-party"><span class="adm-party-l">${esc(t("admin.reported"))}</span>
          <a href="#u-${u.id}" class="adm-pname">${esc(u.name)}</a><small>${esc(u.email)} · ${esc(t("admin.warnings_of_3", { n: u.warnings_count }))}</small></div>
        <div class="adm-party"><span class="adm-party-l">${esc(t("admin.reporter"))}</span>
          <a href="#u-${r.reporter.id}" class="adm-pname">${esc(r.reporter.name)}</a><small>${esc(r.reporter.email)}</small></div>
      </div>
      <div class="adm-reason"><span class="fl">${esc(t("admin.report_text"))}</span><p>${esc(r.comment)}</p></div>
      ${bannedNote(u)}
    </section>
    ${d.job_photos?.length ? section(esc(t("admin.job_photos", { n: d.job_photos.length })), `<div class="photo-grid">${d.job_photos.map((p, i) => `
      <div class="photo-item" data-adm-photo-idx="${i}">
        <img src="${esc(p.thumb_url)}" alt="" loading="lazy">
        <button class="photo-item-del" type="button" data-del-photo="${p.id}" aria-label="${esc(t("photos.delete"))}">✕</button>
      </div>`).join("")}</div>`) : ""}
    ${d.has_chat ? section(esc(t("admin.chat_title")), `<div id="admChat"><button class="btn btn-ghost adm-big" type="button" data-act="chat">
      💬 ${esc(t("admin.view_chat"))}</button><p class="hint">${esc(t("admin.chat_hint"))}</p></div>`) : ""}
    ${section(esc(t("admin.warnings_of", { name: u.name, n: u.warnings_count })), warningsHtml(d.warnings || []))}
    ${sanctionActionsHtml(u, r)}
    ${section(esc(t("admin.journal")), journalHtml(d.journal || []))}`;
}

function renderUserDetail(d) {
  const u = d.user;
  $("#admDetailBody").innerHTML = `
    <section class="panel adm-sec adm-head">
      <div class="adm-row-top">
        <span class="adm-badge kind-internal">${esc(roleLabel(u.role))}</span>
        ${userBadges(u)}
      </div>
      <h2 class="adm-title">${esc(u.name)}</h2>
      <div class="muted adm-sub">${esc(u.email)} · ${esc(t("admin.joined", { date: dt(u.created_at) }))} · ${esc(t(u.email_verified ? "admin.email_verified" : "admin.email_unverified"))}</div>
      ${bannedNote(u)}
    </section>
    ${section(esc(t("admin.warnings_n", { n: u.warnings_count })), warningsHtml(d.warnings || []))}
    ${sanctionActionsHtml(u, null)}
    ${section(esc(t("admin.reports_received", { n: d.reports.length })), d.reports.length
      ? `<ul class="adm-jlist">${d.reports.map((r) => `<li><a href="#r-${r.id}"><b>#${r.id} · ${esc(reasonLabel(r.reason))}</b></a>
          <span class="muted">(${esc(stateOf(r.status)[0])}) · ${day(r.created_at)}</span>
          <div class="adm-j-comment">${esc(r.comment)}</div></li>`).join("")}</ul>`
      : `<p class="muted">${esc(t("admin.no_reports"))}</p>`)}
    ${section(esc(t("admin.journal")), journalHtml(d.journal || []))}`;
}

function journalHtml(items) {
  if (!items.length) return `<p class="muted">${esc(t("admin.no_actions"))}</p>`;
  return `<ul class="adm-jlist">${items.map((j) => `<li>
    <div class="adm-j-top"><b>${esc(actionLabel(j.action))}</b>
      ${j.target_user_email ? ` · ${esc(j.target_user_email)}` : ""}
      ${j.report_id ? ` · <a href="#r-${j.report_id}">${esc(t("admin.report_n", { id: j.report_id }))}</a>` : ""}</div>
    <div class="hint">${dt(j.at)} · ${esc(j.admin_email)}</div>
    ${j.comment ? `<div class="adm-j-comment">${esc(j.comment)}</div>` : ""}</li>`).join("")}</ul>`;
}

// ── detail click handlers ──
async function onDetailClick(e) {
  const delPh = e.target.closest("[data-del-photo]");
  if (delPh) {
    if (!confirm(t("admin.delete_photo_q"))) return;
    return busy(delPh, async () => {
      try {
        await api.del(`/admin/job-photos/${+delPh.dataset.delPhoto}`);
        toast(t("photos.deleted"), "success");
        if (st.currentReport) await openReportDetail(st.currentReport.row.id);
      } catch (err) { toastError(err); }
    });
  }
  const phItem = e.target.closest("[data-adm-photo-idx]");
  if (phItem && st.currentReport?.job_photos?.length) {
    return openLightbox(st.currentReport.job_photos, +phItem.dataset.admPhotoIdx, {
      onAdminDelete: async (pid) => {
        await api.del(`/admin/job-photos/${pid}`);
        toast(t("photos.deleted"), "success");
        await openReportDetail(st.currentReport.row.id);
      },
    });
  }
  const chatBtn = e.target.closest("[data-act='chat']");
  if (chatBtn) return loadChat(chatBtn);

  const sanc = e.target.closest("[data-sanction]");
  if (sanc) {
    const r = st.currentReport?.row;
    const u = r ? r.reported_user : st.currentUser?.user;
    const needsPassword = r ? st.currentReport.needs_password : st.currentUser.needs_password;
    if (!u) return;
    openSanctionModal({
      action: sanc.dataset.sanction, userId: u.id, userName: `${u.name} (${u.email})`,
      reportId: r?.id || null, defaultReason: r?.reason || "other", needsPassword,
    });
    return;
  }

  const rev = e.target.closest("[data-revoke]");
  if (rev) {
    const comment = await askText({
      title: t("admin.revoke"), label: t("admin.reason_required"),
      placeholder: t("admin.revoke_ph"), min: 5, confirmLabel: t("admin.revoke"),
    });
    if (!comment) return;
    await busy(rev, async () => {
      try {
        await api.post(`/admin/warnings/${+rev.dataset.revoke}/revoke`, { comment });
        toast(t("admin.action.unwarn"), "success");
        await refreshAfterAction();
      } catch (err) { toastError(err); }
    });
    return;
  }

  const dis = e.target.closest("[data-dismiss]");
  if (dis) {
    const comment = await askText({
      title: t("admin.dismiss"), label: t("admin.reason_required"),
      placeholder: t("admin.dismiss_ph"), min: 5, confirmLabel: t("admin.dismiss_short"),
    });
    if (!comment) return;
    await busy(dis, async () => {
      try {
        await api.post(`/admin/reports/${+dis.dataset.dismiss}/dismiss`, { comment });
        toast(t("admin.action.dismiss_report"), "success");
        await refreshAfterAction();
      } catch (err) { toastError(err); }
    });
  }
}

async function loadChat(btn) {
  const id = st.currentReport?.row.id;
  if (!id) return;
  await busy(btn, async () => {
    try {
      const msgs = await api.get(`/admin/reports/${id}/messages`);
      if (st.currentReport?.row.id !== id) return;
      $("#admChat").innerHTML = msgs.length
        ? `<div class="adm-chat">${msgs.map(msgHtml).join("")}</div>`
        : `<p class="muted">${esc(t("admin.no_messages"))}</p>`;
    } catch (err) { toastError(err); }
  });
}

function msgHtml(m) {
  const time = `<div class="msg-meta">${dt(m.at)}</div>`;
  if (m.side === "system") return `<div class="msg-sys">${esc(m.body)}${time}</div>`;
  const pro = m.side === "contractor";
  const photoUrl = safeUrl(m.photo_url);
  const photo = photoUrl ? `<a href="${esc(photoUrl)}" target="_blank" rel="noopener"><img class="msg-photo" src="${esc(photoUrl)}" loading="lazy" alt="${esc(t("chat.photo"))}"></a>` : "";
  const text = m.body ? `<div class="msg-text">${esc(m.body)}</div>` : "";
  const content = m.price_cents != null
    ? `<div class="quote-card"><div class="detail-cat">${esc(t("chat.quote_tag"))}</div><div class="quote-price">${money(m.price_cents, true)}</div>${text}${time}</div>`
    : `<div class="bubble">${photo}${text}${time}</div>`;
  return `<div class="msg ${pro ? "mine" : "theirs"}">
    <div class="adm-sender">${esc(m.sender)} · ${esc(roleLabel(pro ? "contractor" : "client"))}</div>${content}</div>`;
}

async function loadJournal() {
  const box = $("#admJournalBody");
  box.innerHTML = SPINNER();
  try { box.innerHTML = journalHtml(await api.get("/admin/actions", { limit: 100 })); }
  catch (e) { errorState(box, e, loadJournal); }
}

// ── sanction modal (warn / ban / unban) ──
function openSanctionModal(cfg) {
  st.modal = cfg;
  const isWarn = cfg.action === "warn", isBan = cfg.action === "ban";
  $("#sancTitle").innerHTML = t(isWarn ? "admin.m_warn_html" : isBan ? "admin.m_ban_html" : "admin.m_unban_html");
  $("#sancTarget").textContent = cfg.userName;
  $("#sancReasonWrap").hidden = !isWarn && !isBan;
  $("#sancReason").value = cfg.defaultReason || "other";
  $("#sancComment").value = "";
  $("#sancPass").value = "";
  $("#sancConf").value = "";
  const needAuth = !isWarn;
  $("#sancPassWrap").hidden = !needAuth || !cfg.needsPassword;
  $("#sancConfWrap").hidden = !needAuth || cfg.needsPassword;
  updateCount();
  const btn = $("#sancSubmit");
  btn.textContent = t(isWarn ? "admin.m_warn_btn" : isBan ? "admin.m_ban_btn" : "admin.m_unban_btn");
  btn.className = `btn ${isBan ? "btn-danger" : "btn-primary"}`;
  openModal("sanctionOverlay");
}

function updateCount() {
  const n = $("#sancComment").value.trim().length;
  $("#sancCount").textContent = n < 5 ? t("admin.min_chars", { n }) : `${n}/2000`;
}

function bindSanctionForm() {
  $("#sancComment").addEventListener("input", updateCount);
  $("#sanctionForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const m = st.modal;
    if (!m) return;
    const comment = $("#sancComment").value.trim();
    if (comment.length < 5) { $("#sancComment").focus(); return toast(t("errors.report_reason_short"), "error"); }
    const body = { comment };
    if (m.action === "warn" || m.action === "ban") {
      body.reason = $("#sancReason").value;
      if (m.reportId) body.report_id = m.reportId;
    }
    if (m.action === "ban" || m.action === "unban") {
      if (m.needsPassword) {
        const p = $("#sancPass").value;
        if (!p) { $("#sancPass").focus(); return toast(t("admin.need_password"), "error"); }
        body.password = p;
      } else {
        const c = $("#sancConf").value.trim();
        if (c.toUpperCase() !== t("word.confirm")) { $("#sancConf").focus(); return toast(t("errors.confirm_word", { word: t("word.confirm") }), "error"); }
        body.confirm = c;
      }
    }
    busy($("#sancSubmit"), async () => {
      try {
        const res = await api.post(`/admin/users/${m.userId}/${m.action}`, body);
        $("#sancPass").value = "";
        closeModal("sanctionOverlay");
        if (m.action === "warn") {
          toast(res.user.banned_at ? t("admin.auto_banned") : t("admin.warn_sent", { n: res.user.warnings_count }), "success");
        } else if (m.action === "ban") {
          toast(t("admin.ban_done"), "success");
        } else {
          toast(t("admin.unban_done"), "success");
        }
        await refreshAfterAction();
      } catch (err) { toastError(err); }
    });
  });
}

async function refreshAfterAction() {
  refreshAdminBadge();
  loadList();
  if ($("#admJournal")?.open) loadJournal();
  if (st.currentReport) await openReportDetail(st.currentReport.row.id);
  else if (st.currentUser) await openUserDetail(st.currentUser.user.id);
}
