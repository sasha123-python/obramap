// admin.html controller: disputes list (stats, filters, search), detail (#d-<payment_id>), chat (journaled by the
// server, so only on click), per-payment and global action journal, resolve (refund / release) with exact amounts.
import { api } from "./api.js";
import { getUser, loadMe, onAuthChange, refreshAdminBadge, requireAuth } from "./auth.js";
import {
  $, ICON_SRC, busy, closeModal, debounce, errorState, esc, fmtDate, hideLoading, money, openModal, toast, toastError,
} from "./ui.js";

const FILTERS = [["open", "Abiertas"], ["resolved", "Resueltas"], ["chargebacks", "Contracargos"], ["all", "Todas"]];
const KIND = {
  internal:   ["⚖️", "Disputa ObraMap", "kind-internal"],
  chargeback: ["🏦", "Contracargo bancario", "kind-cb"],
};
const STATE = {
  open:            ["Abierta", "st-open"],
  waiting_stripe:  ["Esperando a Stripe", "st-wait"],
  resolved_client: ["A favor del cliente", "st-done"],
  resolved_pro:    ["A favor del profesional", "st-done"],
  closed:          ["Cerrada", "st-done"],
};
const PAY = {
  pending: "Pago pendiente", held: "Pago retenido", released: "Pago liberado", refunded: "Pago devuelto",
  failed: "Pago fallido", cancelled: "Pago cancelado", disputed: "Pago en disputa",
};
const TRANSFER = {
  none: "Sin transferir", requested: "Transferencia solicitada", done: "Transferido al profesional",
  reversed: "Transferencia revertida",
};
const CB_STATUS = {
  warning_needs_response: "Aviso previo: requiere respuesta", warning_under_review: "Aviso previo: en revisión",
  warning_closed: "Aviso previo cerrado", needs_response: "Requiere respuesta", under_review: "En revisión del banco",
  won: "Ganado", lost: "Perdido", charge_refunded: "Cargo devuelto", prevented: "Evitado",
};
const CB_REASON = {
  fraudulent: "Fraude", product_not_received: "Servicio no recibido", product_unacceptable: "Servicio no aceptable",
  duplicate: "Cargo duplicado", credit_not_processed: "Reembolso no procesado", subscription_canceled: "Suscripción cancelada",
  unrecognized: "Cargo no reconocido", general: "General", bank_cannot_process: "El banco no puede procesarlo",
  customer_initiated: "Iniciado por el cliente", debit_not_authorized: "Débito no autorizado", incorrect_account_details: "Datos de cuenta incorrectos",
  insufficient_funds: "Fondos insuficientes", check_returned: "Cheque devuelto",
};
const REVERSAL = {
  done:       ["ok",   "Transferencia recuperada"],
  partial:    ["warn", "Transferencia recuperada solo en parte"],
  failed:     ["bad",  "Recuperación fallida: revisar a mano (README → Chargeback)"],
  not_needed: ["dim",  "No hacía falta recuperar la transferencia"],
};
const tlImg = (name) => `<img class="ic" src="${ICON_SRC(name)}" alt="" width="16" height="16">`;
const TL_ICON = { job: tlImg("obras"), quote: tlImg("mensajes"), checkout: "💳", stripe: "⚡", done: "✅", dispute: "⚠️",
  resolved: "⚖️", transfer: "💸", admin: tlImg("admin") };
const JOURNAL_ACTION = { refund: "Devolución al cliente", release: "Pago al profesional", view_chat: "Consulta del chat" };

const st = {
  filter: "open", q: "", items: [], stats: null,
  listSeq: 0, detailSeq: 0, current: null, action: null, pushed: false,
};

const dt = (iso) => (iso ? fmtDate(iso, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");
const day = (iso) => (iso ? fmtDate(iso, { day: "numeric", month: "short", year: "numeric" }) : "—");
const SPINNER = `<div class="spin adm-spin" role="status" aria-label="Cargando"></div>`;
const isOpenState = (s) => s === "open" || s === "waiting_stripe";
// only our own paths (photos) or https links (Stripe Dashboard) end up in href/src
const safeUrl = (u, httpsOnly = false) =>
  typeof u === "string" && (/^https:\/\//.test(u) || (!httpsOnly && /^\/(?!\/)/.test(u))) ? u : null;

// ── entry ──
export async function initAdminPage() {
  await loadMe();
  await boot();
  hideLoading();
  // logged in from the topbar → full start; logged out → back to the gate
  onAuthChange((u) => (u ? location.reload() : gate("login")));
  // «Volver» may use history.back() only when the previous entry is the list itself (not another dispute)
  window.addEventListener("hashchange", (e) => {
    st.pushed = /^#d-\d+$/.test(location.hash) && !new URL(e.oldURL).hash;
    route();
  });
  bindResolveForm();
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
  closeModal("resolveOverlay");
  document.body.classList.remove("adm-detail-open");
  const box = $("#content");
  if (kind === "login") {
    box.innerHTML = `<div class="panel adm-gate"><div class="empty-icon">🔒</div>
      <h1 class="adm-gate-title">Inicia sesión como administrador</h1>
      <p class="muted">Esta página es solo para el equipo de ObraMap.</p>
      <button class="btn btn-primary adm-big" type="button" id="admLogin">Iniciar sesión</button></div>`;
    $("#admLogin").addEventListener("click", () => requireAuth("login").then(() => location.reload()));
  } else {
    box.innerHTML = `<div class="panel adm-gate"><div class="empty-icon">⛔</div>
      <h1 class="adm-gate-title">Solo para administradores</h1>
      <p class="muted">Tu cuenta no tiene acceso a la gestión de disputas.</p>
      <a class="btn btn-ghost adm-big" href="./">← Volver al mapa</a></div>`;
  }
}

function renderShell() {
  $("#content").innerHTML = `
    <h1 class="h1">Disputas</h1>
    <p class="muted">Reclamaciones dentro de ObraMap y contracargos bancarios. Las más urgentes, primero.</p>
    <div class="adm-stats" id="admStats">${statsHtml(null)}</div>
    <div class="adm-toolbar">
      <div class="adm-filters" role="group" aria-label="Filtrar disputas">
        ${FILTERS.map(([k, l]) => `<button type="button" class="filter-btn${k === st.filter ? " active" : ""}" data-filter="${k}"
          aria-pressed="${k === st.filter}">${l}${k === "open" ? ` <span class="count-badge" id="admOpenCount" hidden></span>` : ""}</button>`).join("")}
      </div>
      <input class="fi adm-search" type="search" id="admSearch" placeholder="Buscar obra, persona, email o nº de pago"
             aria-label="Buscar disputas" maxlength="100" autocomplete="off">
    </div>
    <div class="adm-layout" id="admLayout">
      <section class="adm-list" id="admList" aria-live="polite">${SPINNER}</section>
      <section class="adm-detail" id="admDetail" hidden aria-label="Detalle de la disputa">
        <div class="adm-detail-bar">
          <button class="btn btn-ghost btn-sm" type="button" id="admBack">← Volver</button>
          <span class="adm-detail-id" id="admDetailId"></span>
        </div>
        <div class="adm-detail-body" id="admDetailBody"></div>
      </section>
    </div>
    <details class="panel adm-journal" id="admJournal">
      <summary>Registro de acciones</summary>
      <div id="admJournalBody">${SPINNER}</div>
    </details>`;

  $(".adm-filters").addEventListener("click", (e) => {
    const b = e.target.closest("[data-filter]");
    if (!b || b.dataset.filter === st.filter) return; // same pill: no request
    st.filter = b.dataset.filter;
    for (const p of document.querySelectorAll(".adm-filters [data-filter]")) {
      const on = p.dataset.filter === st.filter;
      p.classList.toggle("active", on);
      p.setAttribute("aria-pressed", on);
    }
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

// ── list ──
async function loadList() {
  const box = $("#admList");
  if (!box) return;
  const my = ++st.listSeq;
  if (st.items.length) box.classList.add("is-loading");
  else box.innerHTML = SPINNER;
  try {
    const r = await api.get("/admin/disputes", { filter: st.filter, q: st.q });
    if (my !== st.listSeq) return; // a newer filter / search won
    st.items = r.items || [];
    st.stats = r.stats;
    $("#admStats").innerHTML = statsHtml(r.stats);
    const badge = $("#admOpenCount");
    if (badge) { badge.textContent = r.stats?.open ?? ""; badge.hidden = !r.stats?.open; }
    renderList();
  } catch (e) {
    if (my !== st.listSeq) return;
    if (e.status === 401) return gate("login");
    if (e.status === 403) return gate("forbidden");
    st.items = [];
    errorState(box, e, loadList);
  } finally {
    if (my === st.listSeq) box.classList.remove("is-loading");
  }
}

function statsHtml(s) {
  const v = (x) => (s ? x : "—");
  return `
    <div class="adm-stat"><div class="adm-stat-n accent">${v(s?.open)}</div><div class="adm-stat-l">Disputas abiertas</div></div>
    <div class="adm-stat adm-stat-money"><div class="adm-stat-n">${s ? money(s.blocked_cents, true) : "—"}</div><div class="adm-stat-l">Dinero bloqueado</div></div>
    <div class="adm-stat"><div class="adm-stat-n green">${v(s?.resolved_30d)}</div><div class="adm-stat-l">Resueltas en 30 días</div></div>`;
}

function renderList() {
  const box = $("#admList");
  if (!st.items.length) {
    box.innerHTML = `<div class="empty"><div class="empty-icon">${st.filter === "open"
      ? `<img class="ic" src="${ICON_SRC("sin-disputas")}" srcset="/assets/icons/sin-disputas@2x.webp 2x" alt="" width="64" height="64">`
      : "🗂"}</div>
      <div class="empty-txt">${st.filter === "open" ? "No hay disputas abiertas" : "No hay disputas"}</div></div>`;
    return;
  }
  box.innerHTML = st.items.map(rowHtml).join("");
  markActive(st.current?.row.payment_id ?? currentHashId());
}

function badges(r) {
  const [ki, kl, kc] = KIND[r.kind] || KIND.internal;
  const [sl, sc] = STATE[r.state] || [r.state, "st-wait"];
  return `<span class="adm-badge ${kc}">${ki} ${kl}</span><span class="adm-badge ${sc}">${esc(sl)}</span>`;
}

function statusTags(r) {
  return `<span class="tag tag-meta">${esc(PAY[r.payment_status] || r.payment_status)}</span>
    <span class="tag tag-meta">${esc(TRANSFER[r.transfer_state] || r.transfer_state)}</span>
    ${r.refund_requested ? `<span class="tag adm-tag-warn">Pidió devolución</span>` : ""}`;
}

function daysLeft(n) {
  if (n == null) return "";
  const t = n < 0 ? "plazo vencido" : n === 0 ? "vence hoy" : n === 1 ? "queda 1 día" : `quedan ${n} días`;
  return `<span class="adm-due${n <= 3 ? " urgent" : ""}">${t}</span>`;
}

function party(label, p) {
  return `<div class="adm-party"><span class="adm-party-l">${label}</span>
    <span class="adm-pname">${esc(p?.name || "—")}</span><small>${esc(p?.email || "")}</small></div>`;
}

function rowHtml(r) {
  const id = +r.payment_id;
  const due = r.stripe_due_by
    ? `<span>Pruebas hasta ${day(r.stripe_due_by)}</span>${isOpenState(r.state) ? daysLeft(r.days_left) : ""}` : "";
  return `<a class="adm-row" href="#d-${id}" data-id="${id}">
    <div class="adm-row-top">${badges(r)}</div>
    <div class="adm-row-title">${esc(r.job_title)}</div>
    <div class="adm-row-amount"><b>${money(r.amount_cents, true)}</b><span class="muted">comisión ${money(r.fee_cents, true)}</span></div>
    <div class="adm-parties">${party("Cliente", r.client)}${party("Profesional", r.contractor)}</div>
    <div class="adm-tags">${statusTags(r)}</div>
    <div class="adm-dates"><span>Abierta ${day(r.opened_at)}</span>${due}<span class="adm-pid">#${id}</span></div>
  </a>`;
}

function markActive(id) {
  for (const a of document.querySelectorAll("#admList .adm-row")) a.classList.toggle("active", +a.dataset.id === id);
}

// ── detail (location.hash = #d-<payment_id>, so the back button closes it) ──
function currentHashId() {
  const m = /^#d-(\d+)$/.exec(location.hash);
  return m ? +m[1] : null;
}

function route() {
  if (!$("#admDetail")) return;
  const id = currentHashId();
  if (id) openDetail(id);
  else closeDetail();
}

function backToList() {
  if (st.pushed) return history.back(); // hashchange → closeDetail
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
  st.current = null;
  box.hidden = true;
  $("#admLayout").classList.remove("has-detail");
  document.body.classList.remove("adm-detail-open");
  markActive(null);
}

async function openDetail(id, force = false) {
  const box = $("#admDetail");
  if (!force && st.current?.row.payment_id === id && !box.hidden) return;
  const my = ++st.detailSeq;
  showDetailPanel();
  markActive(id);
  $("#admDetailId").textContent = `Pago #${id}`;
  const body = $("#admDetailBody");
  if (!force || !st.current) body.innerHTML = SPINNER;
  box.scrollTop = 0;
  try {
    const d = await api.get(`/admin/disputes/${id}`);
    if (my !== st.detailSeq) return;
    renderDetail(d);
  } catch (e) {
    if (my !== st.detailSeq) return;
    if (e.status === 401) return gate("login");
    if (e.status === 403) return gate("forbidden");
    st.current = null;
    errorState(body, e, () => openDetail(id, true));
  }
}

const section = (title, html, cls = "") => `<section class="panel adm-sec ${cls}"><h3 class="adm-sec-title">${title}</h3>${html}</section>`;

function renderDetail(d) {
  st.current = d;
  const r = d.row;
  $("#admDetailId").textContent = `Pago #${+r.payment_id}`;
  $("#admDetailBody").innerHTML =
    headerHtml(d) + stripeHtml(d) + timelineHtml(d.timeline || []) +
    section("Chat entre las partes", `<div id="admChat"><button class="btn btn-ghost adm-big" type="button" data-act="chat">
      💬 Ver chat (queda registrado)</button><p class="hint">Cada consulta del chat se apunta en el registro de acciones.</p></div>`) +
    section("Registro de este pago", journalHtml(d.journal || [])) +
    actionsHtml(d);
  markActive(r.payment_id);
}

function headerHtml(d) {
  const r = d.row;
  const reason = r.reason ? (r.kind === "chargeback" ? CB_REASON[r.reason] || r.reason : r.reason) : null;
  const resolved = r.resolved_at
    ? `<div class="adm-resolved">Resuelta ${dt(r.resolved_at)}${r.resolution ? ` · ${r.resolution === "refund" ? "devolución al cliente" : "pago al profesional"}` : ""}</div>` : "";
  return `<section class="panel adm-sec adm-head">
    <div class="adm-row-top">${badges(r)}</div>
    <h2 class="adm-title">${esc(r.job_title)}</h2>
    <div class="muted adm-sub">Pago #${+r.payment_id} · Obra #${+r.job_id} · abierta ${dt(r.opened_at)}</div>
    <div class="adm-amounts">
      <div><span class="fl">Importe</span><b class="accent">${money(r.amount_cents, true)}</b></div>
      <div><span class="fl">Comisión</span><b>${money(r.fee_cents, true)}</b></div>
      <div><span class="fl">Al profesional</span><b>${money(r.payout_cents, true)}</b></div>
    </div>
    <div class="adm-parties">${party("Cliente", r.client)}${party("Profesional", r.contractor)}</div>
    <div class="adm-tags">${statusTags(r)}</div>
    ${reason ? `<div class="adm-reason"><span class="fl">${r.kind === "chargeback" ? "Motivo del banco" : "Motivo del cliente"}</span><p>${esc(reason)}</p></div>` : ""}
    ${resolved}
  </section>`;
}

function extLink(url, label) {
  const u = safeUrl(url, true);
  return u ? `<a class="btn btn-ghost adm-ext" href="${esc(u)}" target="_blank" rel="noopener">${label} ↗</a>` : "";
}

function stripeHtml(d) {
  const c = d.chargeback;
  const payLink = extLink(d.payment_dashboard_url, "Ver el pago en Stripe Dashboard");
  if (!c) return payLink ? section("Stripe", `<div class="adm-links">${payLink}</div>`) : "";
  const outcome = c.outcome === "won"
    ? `<div class="adm-note ok">Contracargo ganado: el banco ha dado la razón a ObraMap.</div>`
    : c.outcome === "lost" ? `<div class="adm-note bad">Contracargo perdido: el banco ha devuelto el dinero al cliente.</div>` : "";
  const [rc, rl] = (c.outcome === "lost" && REVERSAL[c.reversal]) || [];
  const reversal = rl ? `<div class="adm-note ${rc}">${esc(rl)}</div>` : "";
  return section("🏦 Contracargo bancario", `
    <dl class="adm-kv">
      <dt>Estado en Stripe</dt><dd>${esc(CB_STATUS[c.status] || c.status || "—")}</dd>
      <dt>Motivo</dt><dd>${esc(CB_REASON[c.reason] || c.reason || "—")}</dd>
      <dt>Plazo para pruebas</dt><dd>${dt(c.due_by)} ${isOpenState(d.row.state) ? daysLeft(d.row.days_left) : ""}</dd>
      <dt>ID</dt><dd><code>${esc(c.dispute_id)}</code></dd>
    </dl>
    ${outcome}${reversal}
    <div class="adm-links">${extLink(c.dashboard_url, "Ver en Stripe Dashboard")}${payLink}</div>`, "adm-cb");
}

function timelineHtml(items) {
  if (!items.length) return section("Historial", `<p class="muted">Sin eventos.</p>`);
  return section("Historial", `<ol class="adm-timeline">${items.map(t => `<li>
    <span class="tl-dot" aria-hidden="true">${TL_ICON[t.kind] || "•"}</span>
    <div class="tl-body"><div class="tl-text">${esc(t.text)}</div><div class="hint">${dt(t.at)}</div></div></li>`).join("")}</ol>`);
}

function journalHtml(items, withPayment = false) {
  if (!items.length) return `<p class="muted">Sin acciones todavía.</p>`;
  return `<ul class="adm-jlist">${items.map(j => `<li>
    <div class="adm-j-top"><b>${esc(JOURNAL_ACTION[j.action] || j.action)}</b>${j.amount_cents != null ? ` · ${money(j.amount_cents, true)}` : ""}
      ${withPayment && j.payment_id ? ` · <a href="#d-${+j.payment_id}">Pago #${+j.payment_id}</a>` : ""}</div>
    <div class="hint">${dt(j.at)} · ${esc(j.admin_email)}</div>
    ${j.comment ? `<div class="adm-j-comment">${esc(j.comment)}</div>` : ""}</li>`).join("")}</ul>`;
}

function actionsHtml(d) {
  const a = d.actions || {};
  const btns = [];
  if (a.refund) btns.push(`<button class="btn btn-danger adm-big" type="button" data-resolve="refund">↩ Devolver al cliente</button>`);
  if (a.release) btns.push(`<button class="btn btn-primary adm-big" type="button" data-resolve="release">✓ Pagar al profesional</button>`);
  const html = btns.length
    ? `<div class="adm-actions">${btns.join("")}</div><p class="hint">Antes de confirmar verás los importes exactos.</p>`
    : `<p class="muted">${esc(a.blocked_reason || "No hay acciones disponibles.")}</p>`;
  return section("Decisión", html, "adm-decide");
}

function onDetailClick(e) {
  const chat = e.target.closest("[data-act='chat']");
  if (chat) return loadChat(chat);
  const res = e.target.closest("[data-resolve]");
  if (res) openResolve(res.dataset.resolve);
}

// ── chat (read-only; every GET is journaled server-side) ──
async function loadChat(btn) {
  const id = st.current?.row.payment_id;
  if (!id) return;
  await busy(btn, async () => {
    try {
      const msgs = await api.get(`/admin/disputes/${id}/messages`);
      if (st.current?.row.payment_id !== id) return;
      $("#admChat").innerHTML = msgs.length
        ? `<div class="adm-chat">${msgs.map(msgHtml).join("")}</div>`
        : `<p class="muted">No hay mensajes entre las partes.</p>`;
    } catch (err) {
      if (err.status === 401) return gate("login");
      toastError(err);
    }
  });
}

function msgHtml(m) {
  const time = `<div class="msg-meta">${dt(m.at)}</div>`;
  if (m.side === "system") return `<div class="msg-sys">${esc(m.body)}${time}</div>`;
  const pro = m.side === "contractor";
  const photoUrl = safeUrl(m.photo_url);
  const photo = photoUrl ? `<a href="${esc(photoUrl)}" target="_blank" rel="noopener" title="Abrir la foto">
    <img class="msg-photo" src="${esc(photoUrl)}" loading="lazy" alt="Foto de ${esc(m.sender)}"></a>` : "";
  const text = m.body ? `<div class="msg-text">${esc(m.body)}</div>` : "";
  const content = m.price_cents != null
    ? `<div class="quote-card"><div class="detail-cat">Presupuesto</div><div class="quote-price">${money(m.price_cents, true)}</div>${text}${time}</div>`
    : `<div class="bubble">${photo}${text}${time}</div>`;
  return `<div class="msg ${pro ? "mine" : "theirs"}">
    <div class="adm-sender">${esc(m.sender)} · ${pro ? "profesional" : "cliente"}</div>${content}</div>`;
}

// ── global journal (loaded every time it is opened) ──
async function loadJournal() {
  const box = $("#admJournalBody");
  box.innerHTML = SPINNER;
  try {
    box.innerHTML = journalHtml(await api.get("/admin/actions", { limit: 100 }), true);
  } catch (e) {
    if (e.status === 401) return gate("login");
    errorState(box, e, loadJournal);
  }
}

// ── resolve ──
function splitHtml(s) {
  const fee = s.stripe_fee_cents == null ? `<span class="muted">no disponible todavía</span>` : money(s.stripe_fee_cents, true);
  const keeps = s.platform_keeps_cents < 0
    ? `<dt class="neg">ObraMap pierde</dt><dd class="neg">${money(-s.platform_keeps_cents, true)}</dd>`
    : `<dt>ObraMap se queda</dt><dd>${money(s.platform_keeps_cents, true)}</dd>`;
  return `<dl class="adm-split">
    <dt>El cliente recibe</dt><dd>${money(s.client_gets_cents, true)}</dd>
    <dt>El profesional recibe</dt><dd>${money(s.contractor_gets_cents, true)}</dd>
    ${s.contractor_returns_cents > 0 ? `<dt class="warn">Se retira al profesional (reversal)</dt><dd class="warn">${money(s.contractor_returns_cents, true)}</dd>` : ""}
    ${keeps}
    <dt>Comisión de Stripe</dt><dd>${fee}</dd>
    <dt>Comisión de Stripe la paga</dt><dd>${esc(s.stripe_fee_payer || "ObraMap")}</dd>
  </dl>`;
}

function openResolve(action) {
  const d = st.current;
  if (!d) return;
  const s = d.preview?.[action];
  if (!s) return toast("No hay importes para esta acción", "error");
  st.action = action;
  const refund = action === "refund";
  $("#resTitle").innerHTML = refund ? "Devolver <span>al cliente</span>" : "Pagar <span>al profesional</span>";
  $("#resJob").textContent = `${d.row.job_title} · Pago #${d.row.payment_id}`;
  $("#resSplit").innerHTML = splitHtml(s);
  $("#resComment").value = "";
  $("#resPass").value = "";
  $("#resConf").value = "";
  $("#resPassWrap").hidden = !d.needs_password;
  $("#resConfWrap").hidden = d.needs_password;
  updateCount();
  const btn = $("#resSubmit");
  btn.textContent = refund ? "Confirmar devolución" : "Confirmar pago";
  btn.className = `btn ${refund ? "btn-danger" : "btn-primary"}`;
  openModal("resolveOverlay");
}

function updateCount() {
  const n = $("#resComment").value.trim().length;
  $("#resCount").textContent = n < 10 ? `Mínimo 10 caracteres (${n}/10)` : `${n}/2000`;
}

function bindResolveForm() {
  $("#resComment").addEventListener("input", updateCount);
  $("#resolveForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const d = st.current, action = st.action;
    if (!d || !action) return;
    const comment = $("#resComment").value.trim();
    if (comment.length < 10) { $("#resComment").focus(); return toast("Explica la decisión (mínimo 10 caracteres)", "error"); }
    const body = { action, comment };
    if (d.needs_password) {
      const p = $("#resPass").value;
      if (!p) { $("#resPass").focus(); return toast("Escribe tu contraseña", "error"); }
      body.password = p;
    } else {
      const c = $("#resConf").value.trim();
      if (c !== "CONFIRMAR") { $("#resConf").focus(); return toast("Escribe CONFIRMAR para continuar", "error"); }
      body.confirm = c;
    }
    const id = d.row.payment_id;
    busy($("#resSubmit"), async () => {
      try {
        const res = await api.post(`/admin/disputes/${id}/resolve`, body);
        $("#resPass").value = "";
        closeModal("resolveOverlay");
        toast(action === "refund" ? "Devolución hecha. Avisamos a las dos partes." : "Pago al profesional hecho. Avisamos a las dos partes.", "success");
        refreshAdminBadge();
        if (st.current?.row.payment_id === id) renderDetail(res);
        loadList();
        if ($("#admJournal")?.open) loadJournal();
      } catch (err) {
        toastError(err);
        if (err.status === 401) return gate("login");
        if (err.status === 409) { // already resolved elsewhere (or no longer possible): show the fresh state
          closeModal("resolveOverlay");
          openDetail(id, true);
          loadList();
        } else if (err.status === 403) {
          $("#resPass").value = "";
          (d.needs_password ? $("#resPass") : $("#resConf")).focus();
        }
      }
    });
  });
}
