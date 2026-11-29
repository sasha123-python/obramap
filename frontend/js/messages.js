// messages.html controller: conversation list (left) + chat (right; separate screen on phones).
// All user-provided text goes into the DOM via textContent — never innerHTML.
// Live updates come from inbox.js (WebSocket); while it is down this page polls.
import { api } from "./api.js";
import { getUser, loadMe, onAuthChange, openAuth } from "./auth.js";
import { isLive, onChatEvent, sendTyping, setOpenConversation, setUnread } from "./inbox.js";
import { clientAction, waitForWebhook } from "./payments.js";
import {
  $, STATUS_LABEL, busy, cat, closeModal, count, errorState, fmtDate, hideLoading, iconNode, initials, money, openModal, toCents,
  toast, toastError,
} from "./ui.js";

const CONTACT_RE = /[\w.+-]+@[\w-]+(\.[\w-]+)+|(?<!\d)(?:\+?\d[\s.\-()]?){9,}/; // same idea as the server
const QSTATUS = { pending: "Pendiente", accepted: "Aceptada", rejected: "Rechazada", withdrawn: "Retirada" };
const PAY = { pending: "Pendiente de pago", held: "Pagado · reservado", released: "Pagado al profesional",
  refunded: "Reembolsado", failed: "Pago fallido", cancelled: "Pago cancelado", disputed: "Disputa bancaria" };

const FILTERS = {
  all: (c) => !c.archived, unread: (c) => !c.archived && c.unread > 0, offer: (c) => !c.archived && c.has_offer,
  action: (c) => !c.archived && c.needs_action, archived: (c) => c.archived,
};
const INFO_FIELDS = { size: "Superficie", floor: "Planta", elevator: "Ascensor", access: "Acceso", dates: "Fechas", budget_cents: "Presupuesto", note: "Nota" };

let convs = [], cur = null, msgs = [], hasMore = false, readSent = 0, pollT = null, listPollT = null;
let filter = "all", jobFilter = null;
const typing = new Map();     // conversation id → timeout clearing "escribiendo…"
const infoDraft = {};         // info-request message id → {field: value}: survives re-renders of the list
let replies = null, templates = null; // loaded once per page, then cached

// ── tiny DOM builder: h("div", {class: "x"}, "text", child) ──
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("data-")) el.setAttribute(k, v);
    else if (k in el) el[k] = v;
    else el.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k instanceof Node ? k : String(k));
  return el;
}
const avatar = (party, cls = "avatar") => party.avatar_url
  ? h("img", { class: `${cls} avatar-img`, src: party.avatar_url, alt: "" })
  : h("span", { class: cls }, initials(party.name));
const hhmm = (iso) => new Date(iso).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
function dayLabel(iso) {
  const d = new Date(iso), t = new Date();
  const diff = Math.round((new Date(t.toDateString()) - new Date(d.toDateString())) / 864e5);
  return diff === 0 ? "Hoy" : diff === 1 ? "Ayer" : fmtDate(iso, { day: "numeric", month: "long", year: "numeric" });
}
function listTime(iso) {
  const d = new Date(iso);
  return d.toDateString() === new Date().toDateString() ? hhmm(iso) : fmtDate(iso);
}

// ── page ──
export async function initMessagesPage() {
  await loadMe();
  onAuthChange(() => location.reload());
  if (!getUser()) {
    $("#chatLayout").replaceChildren(h("div", { class: "empty", style: "margin:auto" },
      h("div", { class: "empty-icon" }, "🔒"), h("div", { class: "empty-txt" }, "Inicia sesión para ver tus mensajes."),
      h("button", { class: "btn btn-primary", style: "margin-top:14px", onclick: () => openAuth("login") }, "Acceder")));
    return hideLoading();
  }
  const qs = new URLSearchParams(location.search);
  jobFilter = +qs.get("job") || null;
  wire();
  await loadList();
  const cid = +qs.get("c");
  if (cid) await openConv(cid);
  if (qs.has("paid")) {
    toast("Pago recibido. Confirmando con Stripe…", "success");
    waitForWebhook(+qs.get("paid")).then(() => cur && reloadCurrent());
  }
  if (qs.has("cancelled")) toast("Pago cancelado");
  if (qs.has("paid") || qs.has("cancelled")) history.replaceState(null, "", pageUrl(cid));
  syncPolling();
  hideLoading();
}

// ── conversation list ──
// ?job=<id> narrows the list to one job's chats (from "💬 Mensajes" on the owner's job); kept in the URL
const pageUrl = (cid) => {
  const p = new URLSearchParams();
  if (jobFilter) p.set("job", jobFilter);
  if (cid) p.set("c", cid);
  return p.toString() ? `?${p}` : location.pathname;
};

async function loadList() {
  try { convs = await api.get("/conversations", jobFilter ? { job_id: jobFilter } : undefined); }
  catch (e) { return convs.length ? toastError(e) : errorState($("#convList"), e, loadList); } // first load: inline + retry
  renderJobFilter();
  renderList();
}

function renderJobFilter() {
  const bar = $("#jobFilterBar");
  bar.hidden = !jobFilter;
  if (!jobFilter) return;
  const job = convs.find(c => c.job)?.job;
  bar.replaceChildren(h("span", { class: "grow" }, iconNode(job ? cat(job.category).icon : "obras", 18),
    job?.title || `Obra #${jobFilter}`), h("a", { href: "messages.html" }, "Ver todas"));
}

function previewOf(c) {
  const m = c.last_message;
  if (!m) return c.request_status === "pending" ? "Nuevo encargo" : "Sin mensajes todavía";
  const body = m.kind === "photo" ? `📷 ${m.text || "Foto"}` : m.kind === "quote" ? `💶 Propuesta: ${money(m.quote?.price_cents, true)}`
    : m.kind === "info_request" ? "📋 Solicitud de fotos y medidas" : m.text;
  return (m.mine ? "Tú: " : "") + body;
}

function ago(iso) {
  const min = Math.round((Date.now() - new Date(iso)) / 60000);
  if (min < 1) return "hace un momento";
  if (min < 60) return `hace ${min} min`;
  if (min < 24 * 60) return `hace ${Math.round(min / 60)} h`;
  return `el ${fmtDate(iso)}`;
}

function renderList() {
  const q = $("#convSearch").value.trim().toLowerCase();
  const items = convs.filter(c => FILTERS[filter](c) && (!q || `${c.other.name} ${c.job?.title ?? ""}`.toLowerCase().includes(q)));
  if (!jobFilter) setUnread(convs.reduce((s, c) => s + c.unread, 0)); // a job-filtered list is not the whole inbox
  for (const b of $("#convFilters").children) {
    const k = b.dataset.filter, n = k === "all" ? 0 : convs.filter(FILTERS[k]).length;
    b.classList.toggle("active", k === filter);
    b.dataset.count = n && k !== "archived" ? n : "";
  }
  if (!items.length) {
    const none = !convs.length;
    $("#convList").replaceChildren(h("div", { class: "empty" }, h("div", { class: "empty-icon" }, iconNode("mensajes", 64)),
      h("div", { class: "empty-txt" }, !none ? "Sin resultados." :
        jobFilter ? "Aún no hay conversaciones sobre esta obra. Los profesionales que te escriban aparecerán aquí." :
          getUser().role === "client" ? "Aún no tienes conversaciones. Escribe a un profesional desde el mapa." :
            "Aún no tienes conversaciones. Escribe a un cliente desde una obra del mapa."),
      none && h("a", { class: "btn btn-primary btn-sm", style: "margin-top:12px", href: "./" }, "Ir al mapa")));
    return;
  }
  $("#convList").replaceChildren(...items.map(c => h("button", {
    class: `conv-item${cur?.id === c.id ? " active" : ""}${c.unread ? " unread" : ""}`, "data-id": c.id, type: "button",
  }, avatar(c.other),
  h("span", { class: "conv-body" },
    h("span", { class: "conv-top" }, h("b", { class: "conv-name" }, c.other.name),
      h("small", { class: "conv-time" }, listTime(c.last_message?.created_at || c.last_message_at))),
    c.job && h("span", { class: "conv-job" }, iconNode(cat(c.job.category).icon, 16), c.job.title),
    typing.has(c.id) && !c.blocked ? h("span", { class: "conv-prev typing" }, "escribiendo…")
      : h("span", { class: "conv-prev" }, c.blocked ? "🚫 Bloqueada" : previewOf(c))),
  c.unread ? h("span", { class: "count-badge" }, c.unread > 99 ? "99+" : c.unread) : null)));
}

// ── open a conversation ──
async function openConv(id) {
  try {
    const [d, list] = await Promise.all([api.get(`/conversations/${id}`), api.get(`/conversations/${id}/messages`)]);
    cur = d; msgs = list; hasMore = list.length === 50; readSent = 0;
  } catch (e) {
    toastError(e);
    return closeConv();
  }
  setOpenConversation(cur.id);
  history.replaceState(null, "", pageUrl(cur.id));
  closePop();
  $("#chatEmpty").hidden = true;
  $("#chatView").hidden = false;
  $("#chatLayout").classList.add("show-chat");
  $("#msgInput").value = ""; hintFor = "";
  renderHead(); renderDeal(); renderMsgs({ toBottom: true }); renderList();
  markRead();
  if (matchMedia("(min-width: 769px)").matches) $("#msgInput").focus();
}

function closeConv() {
  cur = null; msgs = [];
  setOpenConversation(null);
  $("#chatLayout").classList.remove("show-chat");
  $("#chatView").hidden = true;
  $("#chatEmpty").hidden = false;
  history.replaceState(null, "", pageUrl(null));
  closePop();
  renderList();
}

async function reloadCurrent() {
  if (!cur) return;
  const id = cur.id;
  try {
    const [d, list] = await Promise.all([api.get(`/conversations/${id}`), api.get(`/conversations/${id}/messages`)]);
    if (cur?.id !== id) return;
    cur = d;
    // keep older pages already loaded; replace the latest page (quote card statuses may have changed)
    const firstNew = list[0]?.id ?? Infinity;
    msgs = [...msgs.filter(m => m.id < firstNew), ...list];
    renderHead(); renderDeal(); renderMsgs({});
    markRead();
  } catch (e) { toastError(e); }
}

function renderHead() {
  const c = cur;
  $("#chatAvatar").replaceWith(Object.assign(avatar(c.other), { id: "chatAvatar" }));
  const name = $("#chatName");
  name.replaceChildren(c.other.role === "contractor"
    ? h("a", { href: `contractor.html?id=${c.other.id}` }, c.other.name) : c.other.name);
  const sub = $("#chatSub");
  sub.replaceChildren(...[
    c.job ? h("span", { class: `tag tag-st-${c.job.status}` }, STATUS_LABEL[c.job.status] || c.job.status) : h("span", { class: "tag tag-meta" }, "Consulta"),
    " ", c.job && iconNode(cat(c.job.category).icon, 16, "ic-inline"),
    c.job ? c.job.title : (c.other.role === "contractor" ? "Profesional" : "Cliente"),
    c.payment_status && h("span", { class: "tag tag-meta", style: "margin-left:6px" }, `💳 ${PAY[c.payment_status]}`),
  ].filter(Boolean));
  $("#chatMenu").querySelector("[data-menu=block]").hidden = c.blocked;
  $("#chatMenu").querySelector("[data-menu=unblock]").hidden = !c.blocked_by_me;
  $("#chatMenu").querySelector("[data-menu=archive]").hidden = c.archived;
  $("#chatMenu").querySelector("[data-menu=unarchive]").hidden = !c.archived;
  const blocked = c.blocked, pro = c.my_role === "contractor";
  $("#composer").hidden = blocked;
  $("#chatTools").hidden = blocked;
  if (blocked) closePop();
  $("#chatTools").querySelector("[data-tool=templates]").hidden = !pro;
  $("#chatTools").querySelector("[data-tool=info]").hidden = !pro;
  renderStatus();
  $("#blockedNote").hidden = !blocked;
  $("#blockedNote").textContent = c.blocked_by_me ? "Has bloqueado esta conversación. Desbloquéala desde el menú ⋯ para escribir."
    : "Esta conversación está bloqueada.";
  updateContactHint();
}

// "escribiendo…" / "en línea" / "visto hace …" under the name
function renderStatus() {
  if (!cur) return;
  const el = $("#chatStatus"), t = typing.has(cur.id) && !cur.blocked;
  el.className = `chat-status${t ? " typing" : cur.other_online ? " online" : ""}`;
  el.textContent = t ? "escribiendo…" : cur.other_online ? "en línea"
    : cur.other_last_seen ? `visto ${ago(cur.other_last_seen)}` : "";
}

function setTyping(cid, on) {
  clearTimeout(typing.get(cid));
  if (on) typing.set(cid, setTimeout(() => setTyping(cid, false), 4000));
  else if (!typing.delete(cid)) return; // nothing changed
  if (cur?.id === cid) renderStatus();
  renderList();
}

// ── deal bar (pinned above the composer): where the deal stands + the single next action ──
// Every button maps to a server action; amounts are never sent from here.
const DEAL_STEPS = ["Aceptado", "Pagado", "Terminada", "Confirmada"];

/** What the deal bar shows for the current conversation (null = nothing to show). */
function dealState(c) {
  const j = c.job, pro = c.my_role === "contractor";
  const s = { step: 0, title: "", text: "", primary: null, secondary: [] };
  const act = (label, a, cls) => ({ label, act: a, cls });
  if (c.blocked) return null;
  if (c.hired && j?.status === "completed") return { ...s, step: 4, title: "🎉 Obra completada", text: pro ? "El pago se ha transferido a tu cuenta." : "Gracias por usar ObraMap." };
  if (c.hired && j?.status === "in_progress") {
    const held = c.payment_status === "held";
    if (c.payment_status === "disputed") {
      return { ...s, step: 2, title: "⚖️ Disputa bancaria abierta", text: "El banco del cliente ha abierto una disputa. El dinero queda congelado hasta que Stripe la resuelva." };
    }
    // c.dispute_open: in-app dispute, needs the field in ConversationDetail (backend); undefined = no dispute
    if (held && c.dispute_open) {
      return { ...s, step: c.work_done ? 3 : 2, title: "⚖️ Disputa abierta",
               text: "El pago está congelado hasta que ObraMap revise el caso y decida." };
    }
    if (!held && !["pending", "cancelled", "failed", null, undefined].includes(c.payment_status)) {
      return { ...s, step: 1, title: `💳 ${PAY[c.payment_status] || c.payment_status}` };
    }
    if (!held) {
      return pro
        ? { ...s, step: 1, title: "⏳ Esperando el pago del cliente", text: "Empieza la obra cuando el pago quede reservado en ObraMap." }
        : { ...s, step: 1, title: "Presupuesto aceptado", text: "Paga de forma segura: el dinero queda reservado hasta que confirmes la obra.",
            primary: act("💳 Pagar ahora", "pay") };
    }
    const amount = money(c.payment_amount_cents, true);
    if (pro) {
      return c.work_done
        ? { ...s, step: 3, title: "✅ Marcada como terminada", text: "Esperando a que el cliente confirme. Después recibirás el pago." }
        : { ...s, step: 2, title: `💳 ${amount} reservados`, text: "Cuando acabes, márcala como terminada para que el cliente confirme y se libere el pago.",
            primary: act("🔨 Marcar como terminada", "done") };
    }
    return c.work_done
      ? { ...s, step: 3, title: "🔨 El profesional ha terminado", text: `Revisa la obra. Al confirmar, ObraMap transfiere ${amount} al profesional.`,
          primary: act("✅ Confirmar obra terminada", "confirm"),
          secondary: [act("⚖️ Abrir disputa", "dispute", "btn-danger")] }
      : { ...s, step: 2, title: `💳 ${amount} reservados en ObraMap`, text: "Confirma solo cuando la obra esté terminada: entonces se transfiere el pago.",
          primary: act("✅ Confirmar obra terminada", "confirm") };
  }
  if (pro) {
    const pending = c.request_status === "pending" && !c.initiated_by_me;
    if (pending) {
      s.title = "El cliente te pide este encargo";
      s.primary = act("🤝 Aceptar encargo", "req-yes");
      s.secondary.push(act("Rechazar", "req-no", "btn-ghost"));
      if (c.can_quote) s.secondary.push(act("💶 Enviar propuesta", "offer", "btn-ghost"));
      return s;
    }
    if (c.can_quote) return { ...s, title: "💶 ¿Tienes precio?", text: "Envía una propuesta: el cliente podrá aceptarla y pagar aquí mismo.", primary: act("💶 Enviar propuesta", "offer") };
    if (!j && c.request_status !== "declined") return { ...s, text: "Para enviar un presupuesto, pide al cliente que publique la obra y te escriba desde ella." };
    return null;
  }
  if (c.request_status === "pending") return { ...s, title: "⏳ Esperando respuesta del profesional" };
  return null;
}

function renderDeal() {
  const bar = $("#dealBar"), d = cur && dealState(cur);
  bar.hidden = !d;
  if (!d) { bar.replaceChildren(); return updateDealHint(); }
  const btn = (b, big) => h("button", { class: `btn ${b.cls || "btn-primary"}${big ? " deal-main" : ""}`, type: "button", "data-deal": b.act }, b.label);
  bar.classList.toggle("has-action", !!d.primary);
  bar.replaceChildren(...[ // replaceChildren would print `false` for a missing actions row
    h("div", { class: "deal-status" },
      d.step > 0 && h("ol", { class: "deal-steps", "aria-label": `Paso ${d.step} de ${DEAL_STEPS.length}` },
        DEAL_STEPS.map((t, i) => h("li", { class: i < d.step ? "done" : i === d.step ? "next" : "" }, t))),
      d.title && h("div", { class: "deal-title" }, d.title),
      d.text && h("div", { class: "deal-info" }, d.text)),
    (d.primary || d.secondary.length > 0) && h("div", { class: "deal-actions" },
      d.secondary.map(b => btn(b, false)), d.primary && btn(d.primary, true))].filter(Boolean));
  updateDealHint();
}

// People write «hecho» / «confirmo» in the chat instead of pressing the button: point them to it.
const DONE_WORDS = /(^|[^\p{L}])(hecho|hecha|terminad[oa]s?|acabad[oa]s?|list[oa]|confirm[oa]|confirmad[oa])(?![\p{L}])/iu;
let hintFor = ""; // text that triggered the hint after sending; cleared when the user types something else

function updateDealHint() {
  const el = $("#dealHint"), d = cur && dealState(cur);
  const a = d?.primary?.act;
  const text = $("#msgInput").value || hintFor;
  const show = (a === "done" || a === "confirm") && DONE_WORDS.test(text);
  el.hidden = !show;
  $("#dealBar").classList.toggle("pulse", show);
  if (!show) return;
  el.replaceChildren(
    h("span", { class: "grow" }, a === "done"
      ? "💡 Escribirlo en el chat no avisa a ObraMap. Pulsa «Marcar como terminada» para que el cliente pueda confirmar y cobres."
      : "💡 Un mensaje no libera el pago. Si la obra está terminada, pulsa «Confirmar obra terminada»."),
    h("button", { class: "btn btn-primary btn-sm", type: "button", "data-deal": a }, a === "done" ? "Marcar ahora" : "Confirmar ahora"));
}

async function dealAction(act) {
  const c = cur;
  hintFor = "";
  try {
    if (act === "req-yes" || act === "req-no") {
      cur = await api.post(`/conversations/${c.id}/request`, { accept: act === "req-yes" });
      renderDeal();
      if (act === "req-yes" && cur.can_quote) openOffer();
    }
    if (act === "offer") openOffer();
    if (act === "dispute" && !await clientAction("dispute", c.job.id)) return; // asks the reason, posts, toasts
    if (act === "done") {
      if (!confirm("¿Has terminado la obra? El cliente revisará y confirmará para liberar el pago.")) return updateDealHint();
      await api.post(`/payments/jobs/${c.job.id}/done`);
      toast("Obra marcada como terminada", "success");
    }
    // clientAction shows the server's reason (e.g. contractor not onboarded) as a toast
    if (act === "pay") return void await clientAction("checkout", c.job.id, c.id);
    if (act === "confirm" && !await clientAction("confirm", c.job.id)) return updateDealHint();
    await reloadCurrent();
  } catch (e) { toastError(e); }
}

function openOffer() {
  $("#offerJob").textContent = cur.job ? `${cur.job.title} · ${money(cur.job.budget_cents)}` : "";
  $("#oPrice").value = cur.job?.budget_cents ? cur.job.budget_cents / 100 : "";
  $("#oSend").hidden = !cur.can_quote; // "＋ Nueva plantilla" also opens this form where no proposal can be sent
  openModal("offerOverlay");
}

// ── messages ──
function renderMsgs({ toBottom = false } = {}) {
  const box = $("#chatMsgs");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  const nodes = [];
  if (hasMore) nodes.push(h("button", { class: "btn btn-ghost btn-sm load-more", type: "button", "data-more": "1" }, "Ver mensajes anteriores"));
  if (!msgs.length) nodes.push(h("div", { class: "empty" }, h("div", { class: "empty-txt" },
    cur.my_role === "client" ? "Cuéntale al profesional qué necesitas." : "Preséntate y pregunta los detalles de la obra.")));
  let day = "";
  for (const m of msgs) {
    const d = dayLabel(m.created_at);
    if (d !== day) { nodes.push(h("div", { class: "msg-day" }, d)); day = d; }
    nodes.push(msgNode(m));
  }
  // keep the cursor if the client is filling an info-request form while a message/read event re-renders
  const a = document.activeElement, form = a?.closest?.("[data-info-form]");
  const keep = form && { mid: form.dataset.infoForm, name: a.name };
  box.replaceChildren(...nodes);
  if (keep) box.querySelector(`[data-info-form="${keep.mid}"] [name="${keep.name}"]`)?.focus({ preventScroll: true });
  box.dataset.stick = toBottom || nearBottom ? "1" : "";
  if (box.dataset.stick) box.scrollTop = box.scrollHeight;
}
// photos load after layout: keep the chat pinned to the bottom if it was there
function stickBottom() {
  const box = $("#chatMsgs");
  if (box.dataset.stick) box.scrollTop = box.scrollHeight;
}

function ticks(m) {
  if (!m.mine) return null;
  const read = m.read || m.id <= (cur?.other_last_read ?? 0);
  return h("span", { class: `ticks${read ? " read" : ""}`, title: read ? "Leído" : "Enviado" }, read ? "✓✓" : "✓");
}

function msgNode(m) {
  if (m.kind === "system") return h("div", { class: "msg-sys", "data-mid": m.id }, m.text);
  if (m.kind === "quote") return quoteNode(m);
  if (m.kind === "info_request") return infoNode(m);
  const bubble = h("div", { class: "bubble" },
    m.is_auto && h("div", { class: "msg-auto" }, "🤖 Respuesta automática"),
    m.photo_url && h("a", { href: m.photo_url, target: "_blank", rel: "noopener" },
      h("img", { class: "msg-photo", src: m.photo_url, alt: "Foto enviada", onload: stickBottom })),
    m.text && h("div", { class: "msg-text" }, m.text),
    h("div", { class: "msg-meta" }, hhmm(m.created_at), " ", ticks(m)));
  return h("div", { class: `msg ${m.mine ? "mine" : "theirs"}`, "data-mid": m.id }, bubble,
    m.contact_warning && h("div", { class: "msg-warn" }, "🛡 Paga dentro de ObraMap para estar protegido"));
}

function quoteNode(m) {
  const q = m.quote, c = cur;
  const canAnswer = q && c.my_role === "client" && q.status === "pending" && c.job?.status === "open" && !c.blocked;
  return h("div", { class: `msg ${m.mine ? "mine" : "theirs"}`, "data-mid": m.id },
    h("div", { class: "quote-card" },
      h("div", { class: "quote-head" }, h("span", { class: "detail-cat" }, "💶 Propuesta"),
        q && h("span", { class: `tag ${q.status === "accepted" ? "tag-st-open" : q.status === "pending" ? "tag-st-in_progress" : "tag-st-expired"}` }, QSTATUS[q.status])),
      h("div", { class: "quote-price" }, q ? money(q.price_cents, true) : "—"),
      q?.days && h("div", { class: "muted" }, `Plazo: ${count(q.days, "día", "días")}`),
      h("div", { class: "msg-text", style: "margin-top:8px" }, q?.message ?? m.text),
      canAnswer && h("div", { class: "row", style: "margin-top:12px;gap:6px" },
        h("button", { class: "btn btn-primary btn-sm", type: "button", "data-quote-accept": q.id }, "Aceptar y pagar"),
        h("button", { class: "btn btn-ghost btn-sm", type: "button", "data-quote-reject": q.id }, "Rechazar")),
      h("div", { class: "msg-meta" }, hhmm(m.created_at), " ", ticks(m))));
}

// ── "📋 Pedir fotos y medidas": checklist card; the client answers inside it ──
function infoNode(m) {
  const info = m.info, c = cur;
  const keys = new Set(info?.items?.map(i => i.key) ?? []);
  const canAnswer = info && !info.answered && c.my_role === "client" && !c.blocked;
  return h("div", { class: `msg ${m.mine ? "mine" : "theirs"}`, "data-mid": m.id },
    h("div", { class: "quote-card info-card" },
      h("div", { class: "quote-head" }, h("span", { class: "detail-cat" }, "📋 Detalles para el presupuesto"),
        info && h("span", { class: `tag ${info.answered ? "tag-st-open" : "tag-st-in_progress"}` }, info.answered ? "Respondido" : "Pendiente")),
      info ? h("ul", { class: "info-list" }, info.items.map(i => h("li", { class: info.answered ? "done" : "" }, i.label)))
        : h("div", { class: "msg-text" }, m.text),
      info?.note && h("div", { class: "msg-text muted", style: "margin-top:6px" }, info.note),
      info?.answered && info.answers && answersNode(info.answers),
      canAnswer && infoForm(m.id, keys),
      info && !info.answered && !canAnswer && h("div", { class: "muted", style: "margin-top:8px;font-size:12px" },
        c.my_role === "contractor" ? "Esperando la respuesta del cliente." : ""),
      h("div", { class: "msg-meta" }, hhmm(m.created_at), " ", ticks(m))));
}

function answersNode(a) {
  const val = (k, v) => k === "size_m2" ? `${v} m²` : k === "elevator" ? (v ? "Sí" : "No") : k === "budget_cents" ? money(v) : String(v);
  const rows = Object.entries(a).filter(([, v]) => v != null && v !== "")
    .map(([k, v]) => h("div", { class: "info-ans" }, h("span", { class: "muted" }, INFO_FIELDS[k === "size_m2" ? "size" : k] || k), h("b", {}, val(k, v))));
  return rows.length ? h("div", { class: "info-answers" }, rows) : null;
}

function infoForm(mid, keys) {
  const d = infoDraft[mid] ||= {};
  const field = (name, label, attrs) => h("div", { class: "fg" }, h("label", { class: "fl" }, label),
    h(attrs.tag || "input", { class: "fi", name, value: d[name] ?? "", ...attrs, tag: null }));
  const elevator = h("select", { class: "fi", name: "elevator" },
    h("option", { value: "" }, "—"), h("option", { value: "yes" }, "Sí"), h("option", { value: "no" }, "No"));
  elevator.value = d.elevator ?? "";
  return h("form", { class: "info-form", "data-info-form": mid, novalidate: true },
    h("div", { class: "form-row" },
      field("size_m2", "Superficie (m²)", { type: "number", min: "1", max: "100000", step: "0.5", inputMode: "decimal" }),
      field("floor", "Planta", { type: "number", min: "-5", max: "100", step: "1", inputMode: "numeric" }),
      h("div", { class: "fg" }, h("label", { class: "fl" }, "Ascensor"), elevator)),
    keys.has("access") && field("access", "Acceso / aparcamiento", { maxLength: 300 }),
    keys.has("dates") && field("dates", "Fechas disponibles", { maxLength: 300, placeholder: "Ej.: a partir del 15, por las mañanas" }),
    keys.has("budget") && field("budget", "Presupuesto orientativo (€)", { type: "number", min: "0", step: "1" }),
    field("note", "Comentario (opcional)", { tag: "textarea", rows: 2, maxLength: 1000 }),
    h("div", { class: "row", style: "gap:6px" },
      h("button", { class: "btn btn-ghost btn-sm", type: "button", "data-info-photo": "1" }, "📷 Añadir fotos"),
      h("button", { class: "btn btn-primary btn-sm", type: "submit" }, "Enviar")));
}

async function answerInfo(form) {
  const mid = +form.dataset.infoForm, v = (n) => form.elements[n]?.value.trim() ?? "";
  const body = {};
  if (v("size_m2")) body.size_m2 = +v("size_m2");
  if (v("floor")) body.floor = Math.round(+v("floor"));
  if (v("elevator")) body.elevator = v("elevator") === "yes";
  if (v("access")) body.access = v("access");
  if (v("dates")) body.dates = v("dates");
  if (v("budget")) body.budget_cents = toCents(v("budget"));
  if (v("note")) body.note = v("note");
  if (!Object.keys(body).length) return toast("Rellena al menos un dato", "error");
  const m = await api.post(`/conversations/${cur.id}/info-request/${mid}/answer`, body);
  delete infoDraft[mid];
  replaceMessage(m);
  toast("Datos enviados", "success");
}

function replaceMessage(m) {
  const i = msgs.findIndex(x => x.id === m.id);
  if (i < 0) return;
  msgs[i] = m;
  renderMsgs({});
}

async function acceptAndPay(qid) {
  const m = msgs.find(x => x.quote?.id === qid);
  if (!confirm(`¿Aceptar la propuesta por ${money(m.quote.price_cents, true)} y pagar? El dinero queda reservado en ObraMap hasta que confirmes la obra.`)) return;
  await api.post(`/quotes/${qid}/accept`);
  // redirects to Stripe Checkout; on failure (e.g. the contractor has not activated payouts yet) it shows a toast
  // and the quote stays accepted: the client pays later from the deal bar
  await clientAction("checkout", cur.job.id, cur.id);
  await reloadCurrent();
}

async function rejectQuote(qid) {
  if (!confirm("¿Rechazar esta propuesta? El profesional podrá enviarte otra.")) return;
  await api.post(`/quotes/${qid}/reject`);
  await reloadCurrent();
}

function addMessage(m) {
  if (msgs.some(x => x.id === m.id)) return false;
  msgs.push(m);
  msgs.sort((a, b) => a.id - b.id);
  return true;
}

function bumpConv(cid, m, { countUnread }) {
  const c = convs.find(x => x.id === cid);
  if (!c) return loadList(); // a brand-new conversation
  c.last_message = m; c.last_message_at = m.created_at;
  if (!m.mine) c.archived = false; // the server brings an archived chat back for the recipient
  if (countUnread) c.unread += 1;
  convs = [c, ...convs.filter(x => x !== c)];
  renderList();
}

async function markRead() {
  if (!cur || document.visibilityState !== "visible") return;
  const last = msgs.at(-1)?.id || 0;
  const conv = convs.find(x => x.id === cur.id);
  if (last <= readSent && !conv?.unread) return;
  readSent = last;
  if (conv) { conv.unread = 0; renderList(); }
  api.post(`/conversations/${cur.id}/read`, { last_id: last }).catch(() => {});
}

// ── sending ──
async function send() {
  const input = $("#msgInput");
  const text = input.value.trim();
  if (!text || !cur) return;
  const m = await api.post(`/conversations/${cur.id}/messages`, { text });
  hintFor = text; // keep pointing at the deal button after «hecho» was sent as text
  input.value = ""; autoGrow(); updateContactHint(); updateDealHint();
  if (addMessage(m)) renderMsgs({ toBottom: true });
  bumpConv(cur.id, m, { countUnread: false });
  if (m.contact_warning) toast("Paga dentro de ObraMap para estar protegido");
}

async function sendPhoto(file) {
  if (!/^image\/(jpeg|png|webp)$/.test(file.type)) return toast("Solo JPG, PNG o WEBP", "error");
  if (file.size > 5 * 1024 * 1024) return toast("La foto supera 5 MB", "error");
  const fd = new FormData();
  fd.append("file", file);
  fd.append("text", $("#msgInput").value.trim());
  const m = await api.upload(`/conversations/${cur.id}/photos`, fd);
  $("#msgInput").value = ""; autoGrow();
  if (addMessage(m)) renderMsgs({ toBottom: true });
  bumpConv(cur.id, m, { countUnread: false });
}

function autoGrow() {
  const t = $("#msgInput");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, 140) + "px";
}
function updateContactHint() {
  $("#contactHint").hidden = !cur || cur.protected || !CONTACT_RE.test($("#msgInput").value);
}

// ── live events + polling fallback ──
function onEvent(ev) {
  if (ev.type === "live") return syncPolling(ev.live);
  if (ev.type === "message") {
    const m = ev.message, here = cur?.id === ev.conversation_id;
    if (!m.mine && typing.has(ev.conversation_id)) { clearTimeout(typing.get(ev.conversation_id)); typing.delete(ev.conversation_id); }
    if (here && addMessage(m)) {
      renderMsgs({});
      if (m.kind === "system" || m.kind === "quote") reloadCurrent(); // deal state changed
      markRead();
    }
    if (here) renderStatus();
    bumpConv(ev.conversation_id, m, { countUnread: !m.mine && !(here && document.visibilityState === "visible") });
  }
  if (ev.type === "read" && cur?.id === ev.conversation_id) {
    cur.other_last_read = Math.max(cur.other_last_read, ev.last_read);
    renderMsgs({});
  }
  if (ev.type === "typing" && ev.user_id !== getUser()?.id && convs.some(c => c.id === ev.conversation_id)) {
    setTyping(ev.conversation_id, true);
  }
  if (ev.type === "presence") {
    for (const c of [cur, ...convs]) {
      if (c?.other.id !== ev.user_id) continue;
      c.other_online = ev.online;
      if (ev.last_seen) c.other_last_seen = ev.last_seen;
    }
    if (!ev.online) for (const c of convs) if (c.other.id === ev.user_id && typing.has(c.id)) setTyping(c.id, false);
    renderStatus();
  }
  if (ev.type === "info_answered" && cur?.id === ev.conversation_id) reloadCurrent();
}

function syncPolling(live = isLive()) {
  clearInterval(pollT); clearInterval(listPollT); pollT = listPollT = null;
  if (live) { if (cur) reloadCurrent(); return; }
  pollT = setInterval(pollCurrent, 4000);
  listPollT = setInterval(loadList, 15000);
}

async function pollCurrent() {
  if (!cur || document.visibilityState !== "visible") return;
  const after = msgs.at(-1)?.id || 0;
  try {
    const list = await api.get(`/conversations/${cur.id}/messages`, { after });
    const d = await api.get(`/conversations/${cur.id}`);
    // an answered info request only shows up as a new summary message: refresh the cards then too
    const deal = list.some(m => ["system", "quote", "info_request"].includes(m.kind))
      || (list.length && msgs.some(m => m.kind === "info_request" && m.info && !m.info.answered));
    let added = false;
    for (const m of list) added = addMessage(m) || added;
    const readMoved = d.other_last_read !== cur.other_last_read;
    cur = d;
    if (deal) return reloadCurrent();
    if (added || readMoved) { renderMsgs({}); renderHead(); } else renderStatus();
    if (added) markRead();
  } catch { /* offline: try again on the next tick */ }
}

// ── chat tools: one popover above the composer (quick replies / proposal templates) ──
let popTool = null;
function closePop() {
  popTool = null;
  $("#toolPop").hidden = true;
  for (const b of $("#chatTools").children) b.classList.remove("on");
}

async function openTool(tool) {
  if (tool === "info") { closePop(); return openModal("infoOverlay"); }
  if (popTool === tool) return closePop();
  try {
    if (tool === "replies") replies ??= await api.get("/chat/replies");
    if (tool === "templates") templates ??= await api.get("/chat/offer-templates");
  } catch (e) { return toastError(e); }
  popTool = tool;
  for (const b of $("#chatTools").children) b.classList.toggle("on", b.dataset.tool === tool);
  renderPop();
  $("#toolPop").hidden = false;
}

function renderPop() {
  const pop = $("#toolPop");
  if (popTool === "replies") {
    const own = replies.items, list = own.length ? own : replies.suggestions.map(text => ({ text }));
    pop.replaceChildren(
      h("div", { class: "pop-head" }, own.length ? "Tus respuestas rápidas" : "Sugerencias"),
      ...list.map(r => h("div", { class: "pop-row" },
        h("button", { class: "pop-item", type: "button", "data-insert": r.text }, r.text),
        r.id && h("button", { class: "pop-del", type: "button", "data-del-reply": r.id, "aria-label": "Eliminar", title: "Eliminar" }, "✕"))),
      h("div", { class: "pop-foot" },
        h("button", { class: "btn btn-ghost btn-sm", type: "button", "data-save-reply": "1" }, "💾 Guardar el texto escrito como respuesta rápida")));
  }
  if (popTool === "templates") {
    const can = cur?.can_quote;
    pop.replaceChildren(...[ // replaceChildren would print `false` for the skipped notes
      h("div", { class: "pop-head" }, "Plantillas de propuesta"),
      !can && h("div", { class: "muted pop-note" }, cur?.job ? "Ahora no puedes enviar una propuesta en esta conversación."
        : "Las propuestas solo se envían en conversaciones sobre una obra."),
      !templates.length && h("div", { class: "muted pop-note" }, "Aún no tienes plantillas. Crea una desde el formulario de propuesta."),
      h("div", { class: "tpl-grid" }, templates.map(t => h("div", { class: "pop-row" },
        h("button", { class: "tpl-card", type: "button", "data-send-tpl": t.id, disabled: !can, title: t.message },
          h("b", {}, t.title), h("span", { class: "tpl-price" }, money(t.price_cents, true)),
          t.days && h("small", { class: "muted" }, count(t.days, "día", "días"))),
        h("button", { class: "pop-del", type: "button", "data-del-tpl": t.id, "aria-label": "Eliminar plantilla", title: "Eliminar" }, "✕")))),
      h("div", { class: "pop-foot" },
        h("button", { class: "btn btn-ghost btn-sm", type: "button", "data-new-tpl": "1" }, "＋ Nueva plantilla"))].filter(Boolean));
  }
}

function insertText(text) {
  const t = $("#msgInput");
  t.value = t.value.trim() ? `${t.value.trimEnd()} ${text}` : text;
  autoGrow(); updateContactHint(); closePop();
  t.focus();
  t.setSelectionRange(t.value.length, t.value.length);
}

async function popAction(b) {
  const d = b.dataset;
  if (d.insert != null) return insertText(d.insert);
  if (d.saveReply) {
    const text = $("#msgInput").value.trim();
    if (!text) return toast("Escribe primero el texto en el mensaje", "error");
    replies.items.push(await api.post("/chat/replies", { text }));
    toast("Respuesta rápida guardada", "success");
  }
  if (d.delReply) {
    await api.del(`/chat/replies/${d.delReply}`);
    replies.items = replies.items.filter(r => r.id !== +d.delReply);
  }
  if (d.sendTpl) {
    const t = templates.find(x => x.id === +d.sendTpl);
    const m = await api.post(`/conversations/${cur.id}/quote`, { price_cents: t.price_cents, days: t.days, message: t.message });
    closePop();
    if (addMessage(m)) renderMsgs({ toBottom: true });
    toast("Propuesta enviada", "success");
    return reloadCurrent();
  }
  if (d.delTpl) {
    if (!confirm("¿Eliminar esta plantilla?")) return;
    await api.del(`/chat/offer-templates/${d.delTpl}`);
    templates = templates.filter(t => t.id !== +d.delTpl);
  }
  if (d.newTpl) { closePop(); return openOffer(); }
  renderPop();
}

async function saveTemplate() {
  const price_cents = toCents($("#oPrice").value), message = $("#oMsg").value.trim();
  const title = $("#oTitle").value.trim() || message.slice(0, 40);
  if (!price_cents || price_cents < 2000) return toast("El precio mínimo es 20 €", "error");  // backend: MIN_PAYMENT_CENTS
  if (message.length < 10) return toast("Describe qué incluye (mín. 10 caracteres)", "error");
  const t = await api.post("/chat/offer-templates", { title, price_cents, days: $("#oDays").value ? +$("#oDays").value : null, message });
  templates = [...(templates ?? await api.get("/chat/offer-templates")).filter(x => x.id !== t.id), t]
    .sort((a, b) => a.title.localeCompare(b.title));
  toast("Plantilla guardada", "success");
}

let autoReply; // undefined until loaded
async function openAutoReply() {
  try { autoReply ??= (await api.get("/chat/auto-reply")).text; } catch (e) { return toastError(e); }
  $("#autoOn").checked = !!autoReply;
  if (autoReply) $("#autoText").value = autoReply;
  openModal("autoOverlay");
}

// ── wiring ──
function wire() {
  const pro = getUser().role === "contractor";
  $("#autoReplyBtn").hidden = !pro;
  $("#convFilters").addEventListener("click", (e) => {
    const b = e.target.closest("[data-filter]");
    if (b && b.dataset.filter !== filter) { filter = b.dataset.filter; renderList(); }
  });
  $("#chatTools").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tool]");
    if (b) { e.stopPropagation(); busy(b, () => openTool(b.dataset.tool)); }
  });
  $("#toolPop").addEventListener("click", (e) => {
    e.stopPropagation();
    const b = e.target.closest("button");
    if (b && !b.disabled) busy(b, () => popAction(b).catch(toastError));
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && popTool) closePop(); });
  setInterval(renderStatus, 60000); // keeps "visto hace N min" current (no request)
  $("#oSaveTpl").hidden = !pro;
  $("#oSaveTpl").addEventListener("click", (e) => busy(e.currentTarget, () => saveTemplate().catch(toastError)));

  $("#infoForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const items = [...e.target.querySelectorAll("input[name=infoItem]:checked")].map(i => i.value);
    if (!items.length) return toast("Marca al menos un dato", "error");
    busy(e.submitter, async () => {
      try {
        const m = await api.post(`/conversations/${cur.id}/info-request`, { items, note: $("#infoNote").value.trim() || null });
        closeModal("infoOverlay"); $("#infoNote").value = "";
        if (addMessage(m)) renderMsgs({ toBottom: true });
        bumpConv(cur.id, m, { countUnread: false });
      } catch (err) { toastError(err); }
    });
  });

  $("#autoReplyBtn").addEventListener("click", (e) => busy(e.currentTarget, openAutoReply));
  $("#autoForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const on = $("#autoOn").checked, text = $("#autoText").value.trim();
    if (on && !text) return toast("Escribe el mensaje automático", "error");
    busy(e.submitter, async () => {
      try {
        autoReply = (await api.put("/chat/auto-reply", { text: on ? text : null })).text;
        closeModal("autoOverlay");
        toast(autoReply ? "Respuesta automática activada" : "Respuesta automática desactivada", "success");
      } catch (err) { toastError(err); }
    });
  });

  // info-request answer form (inside a message card): keep drafts, upload photos, submit
  $("#chatMsgs").addEventListener("input", (e) => {
    const f = e.target.closest("[data-info-form]");
    if (f && e.target.name) (infoDraft[f.dataset.infoForm] ||= {})[e.target.name] = e.target.value;
  });
  $("#chatMsgs").addEventListener("submit", (e) => {
    const f = e.target.closest("[data-info-form]");
    if (!f) return;
    e.preventDefault();
    busy(e.submitter, () => answerInfo(f).catch(toastError));
  });

  onChatEvent(onEvent);
  $("#convList").addEventListener("click", (e) => {
    const b = e.target.closest(".conv-item");
    if (b && +b.dataset.id !== cur?.id) openConv(+b.dataset.id);
    else if (b) $("#chatLayout").classList.add("show-chat");
  });
  let searchT;
  $("#convSearch").addEventListener("input", () => { clearTimeout(searchT); searchT = setTimeout(renderList, 150); });
  $("#chatBack").addEventListener("click", closeConv);

  const input = $("#msgInput");
  input.addEventListener("input", () => {
    hintFor = "";
    autoGrow(); updateContactHint(); updateDealHint();
    if (cur && input.value.trim()) sendTyping(cur.id); // throttled to ≤1 per 2 s in inbox.js
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#composer").requestSubmit(); }
  });
  $("#composer").addEventListener("submit", (e) => {
    e.preventDefault();
    busy($("#sendBtn"), () => send().catch(toastError));
  });
  $("#photoInput").addEventListener("change", (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (f) busy($("#sendBtn"), () => sendPhoto(f).catch(toastError));
  });

  for (const el of [$("#dealBar"), $("#dealHint")]) el.addEventListener("click", (e) => {
    const b = e.target.closest("[data-deal]");
    if (b) busy(b, () => dealAction(b.dataset.deal));
  });  $("#chatMsgs").addEventListener("click", (e) => {
    const a = e.target.closest("[data-quote-accept]"), r = e.target.closest("[data-quote-reject]");
    const more = e.target.closest("[data-more]");
    if (e.target.closest("[data-info-photo]")) $("#photoInput").click(); // same upload as the composer 📷
    if (a) busy(a, () => acceptAndPay(+a.dataset.quoteAccept).catch(toastError));
    if (r) busy(r, () => rejectQuote(+r.dataset.quoteReject).catch(toastError));
    if (more) busy(more, loadOlder);
  });

  // menu ⋯
  const menu = $("#chatMenu"), mbtn = $("#chatMenuBtn");
  const setMenu = (open) => { menu.hidden = !open; mbtn.setAttribute("aria-expanded", String(open)); };
  mbtn.addEventListener("click", (e) => { e.stopPropagation(); setMenu(menu.hidden); });
  document.addEventListener("click", () => { setMenu(false); if (popTool) closePop(); });
  menu.addEventListener("click", (e) => {
    const b = e.target.closest("[data-menu]");
    if (!b) return;
    setMenu(false);
    if (b.dataset.menu === "report") return openModal("reportOverlay");
    if (b.dataset.menu === "archive" || b.dataset.menu === "unarchive") return archive(b.dataset.menu === "archive");
    const block = b.dataset.menu === "block";
    if (block && !confirm(`¿Bloquear a ${cur.other.name}? No podréis escribiros hasta que desbloquees.`)) return;
    api.post(`/conversations/${cur.id}/${block ? "block" : "unblock"}`)
      .then(d => { cur = d; renderHead(); renderDeal(); renderMsgs({}); loadList(); toast(block ? "Usuario bloqueado" : "Usuario desbloqueado"); })
      .catch(toastError);
  });

  $("#reportForm").addEventListener("submit", (e) => {
    e.preventDefault();
    busy(e.submitter, async () => {
      try {
        await api.post(`/conversations/${cur.id}/report`, { reason: $("#repReason").value });
        if ($("#repBlock").checked && !cur.blocked) { cur = await api.post(`/conversations/${cur.id}/block`); renderHead(); renderDeal(); }
        closeModal("reportOverlay"); e.target.reset();
        toast("Gracias. Revisaremos la denuncia.", "success");
      } catch (err) { toastError(err); }
    });
  });

  $("#offerForm").addEventListener("submit", (e) => {
    e.preventDefault();
    if (!cur.can_quote) return busy($("#oSaveTpl"), () => saveTemplate().catch(toastError)); // Enter in template-only mode
    busy(e.submitter || $("#oSend"), async () => {
      try {
        const m = await api.post(`/conversations/${cur.id}/quote`, {
          price_cents: toCents($("#oPrice").value),
          days: $("#oDays").value ? +$("#oDays").value : null,
          message: $("#oMsg").value,
        });
        closeModal("offerOverlay"); e.target.reset();
        addMessage(m);
        toast("Propuesta enviada", "success");
        await reloadCurrent();
      } catch (err) { toastError(err); }
    });
  });

  $("#chatMsgs").addEventListener("scroll", (e) => {
    const b = e.currentTarget;
    b.dataset.stick = b.scrollHeight - b.scrollTop - b.clientHeight < 120 ? "1" : "";
  }, { passive: true });
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") markRead(); });
  window.addEventListener("focus", markRead);
}

async function archive(archived) {
  const id = cur.id;
  try { await api.post(`/conversations/${id}/archive`, { archived }); } catch (e) { return toastError(e); }
  const c = convs.find(x => x.id === id);
  if (c) c.archived = archived;
  if (cur?.id === id) { cur.archived = archived; renderHead(); }
  renderList();
  toast(archived ? "Conversación archivada" : "Conversación recuperada de Archivados");
}

async function loadOlder() {
  if (!cur || !msgs.length) return;
  const box = $("#chatMsgs"), h0 = box.scrollHeight;
  try {
    const older = await api.get(`/conversations/${cur.id}/messages`, { before: msgs[0].id });
    hasMore = older.length === 50;
    msgs = [...older, ...msgs];
    renderMsgs({});
    box.scrollTop = box.scrollHeight - h0; // keep the reading position
  } catch (e) { toastError(e); }
}
