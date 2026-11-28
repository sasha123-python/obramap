// messages.html controller: conversation list (left) + chat (right; separate screen on phones).
// All user-provided text goes into the DOM via textContent — never innerHTML.
// Live updates come from inbox.js (WebSocket); while it is down this page polls.
import { api } from "./api.js";
import { getUser, loadMe, onAuthChange, openAuth } from "./auth.js";
import { isLive, onChatEvent, setOpenConversation, setUnread } from "./inbox.js";
import { clientAction, waitForWebhook } from "./payments.js";
import { $, STATUS_LABEL, busy, closeModal, fmtDate, hideLoading, initials, money, openModal, toCents, toast, toastError } from "./ui.js";

const CONTACT_RE = /[\w.+-]+@[\w-]+(\.[\w-]+)+|(?<!\d)(?:\+?\d[\s.\-()]?){9,}/; // same idea as the server
const QSTATUS = { pending: "Pendiente", accepted: "Aceptada", rejected: "Rechazada", withdrawn: "Retirada" };
const PAY = { pending: "Pendiente de pago", held: "Pagado · reservado", released: "Pagado al profesional",
  refunded: "Reembolsado", failed: "Pago fallido", cancelled: "Pago cancelado" };

let convs = [], cur = null, msgs = [], hasMore = false, readSent = 0, pollT = null, listPollT = null;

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
  wire();
  await loadList();
  const qs = new URLSearchParams(location.search);
  const cid = +qs.get("c");
  if (cid) await openConv(cid);
  if (qs.has("paid")) {
    toast("Pago recibido. Confirmando con Stripe…", "success");
    waitForWebhook(+qs.get("paid")).then(() => cur && reloadCurrent());
  }
  if (qs.has("cancelled")) toast("Pago cancelado");
  if (qs.has("paid") || qs.has("cancelled")) history.replaceState(null, "", cid ? `?c=${cid}` : location.pathname);
  syncPolling();
  hideLoading();
}

// ── conversation list ──
async function loadList() {
  try { convs = await api.get("/conversations"); } catch (e) { return toastError(e); }
  renderList();
}

function previewOf(c) {
  const m = c.last_message;
  if (!m) return c.request_status === "pending" ? "Nuevo encargo" : "Sin mensajes todavía";
  const body = m.kind === "photo" ? `📷 ${m.text || "Foto"}` : m.kind === "quote" ? `💶 Propuesta: ${money(m.quote?.price_cents, true)}` : m.text;
  return (m.mine ? "Tú: " : "") + body;
}

function renderList() {
  const q = $("#convSearch").value.trim().toLowerCase();
  const items = convs.filter(c => !q || `${c.other.name} ${c.job?.title ?? ""}`.toLowerCase().includes(q));
  setUnread(convs.reduce((s, c) => s + c.unread, 0));
  if (!items.length) {
    $("#convList").replaceChildren(h("div", { class: "empty" }, h("div", { class: "empty-icon" }, "💬"),
      h("div", { class: "empty-txt" }, convs.length ? "Sin resultados." :
        getUser().role === "client" ? "Aún no tienes conversaciones. Escribe a un profesional desde el mapa." :
          "Aún no tienes conversaciones. Escribe a un cliente desde una obra del mapa."),
      !convs.length && h("a", { class: "btn btn-primary btn-sm", style: "margin-top:12px", href: "./" }, "Ir al mapa")));
    return;
  }
  $("#convList").replaceChildren(...items.map(c => h("button", {
    class: `conv-item${cur?.id === c.id ? " active" : ""}${c.unread ? " unread" : ""}`, "data-id": c.id, type: "button",
  }, avatar(c.other),
  h("span", { class: "conv-body" },
    h("span", { class: "conv-top" }, h("b", { class: "conv-name" }, c.other.name),
      h("small", { class: "conv-time" }, listTime(c.last_message?.created_at || c.last_message_at))),
    c.job && h("span", { class: "conv-job" }, `🏗 ${c.job.title}`),
    h("span", { class: "conv-prev" }, c.blocked ? "🚫 Bloqueada" : previewOf(c))),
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
  history.replaceState(null, "", `?c=${cur.id}`);
  $("#chatEmpty").hidden = true;
  $("#chatView").hidden = false;
  $("#chatLayout").classList.add("show-chat");
  $("#msgInput").value = "";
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
  history.replaceState(null, "", location.pathname);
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
    " ", c.job ? c.job.title : (c.other.role === "contractor" ? "Profesional" : "Cliente"),
    c.payment_status && h("span", { class: "tag tag-meta", style: "margin-left:6px" }, `💳 ${PAY[c.payment_status]}`),
  ].filter(Boolean));
  $("#chatMenu").querySelector("[data-menu=block]").hidden = c.blocked;
  $("#chatMenu").querySelector("[data-menu=unblock]").hidden = !c.blocked_by_me;
  const blocked = c.blocked;
  $("#composer").hidden = blocked;
  $("#blockedNote").hidden = !blocked;
  $("#blockedNote").textContent = c.blocked_by_me ? "Has bloqueado esta conversación. Desbloquéala desde el menú ⋯ para escribir."
    : "Esta conversación está bloqueada.";
  updateContactHint();
}

// ── deal bar: every button maps to a server action; amounts are never sent from here ──
function renderDeal() {
  const c = cur, bar = $("#dealBar"), j = c.job;
  const items = [];
  const info = (t) => items.push(h("span", { class: "deal-info" }, t));
  const btn = (label, act, cls = "btn-primary") => items.push(h("button", { class: `btn ${cls} btn-sm`, type: "button", "data-deal": act }, label));
  if (!c.blocked) {
    if (c.my_role === "contractor") {
      if (c.request_status === "pending" && !c.initiated_by_me) {
        info("El cliente te pide este encargo.");
        btn("🤝 Aceptar encargo", "req-yes"); btn("Rechazar", "req-no", "btn-ghost");
      }
      if (c.can_quote) btn("💶 Enviar propuesta", "offer", c.request_status === "pending" ? "btn-ghost" : "btn-primary");
      if (!j && c.request_status !== "declined") info("Para enviar un presupuesto, pide al cliente que publique la obra y te escriba desde ella.");
      if (c.hired && j?.status === "in_progress") {
        if (c.payment_status === "held" && !c.work_done) btn("🔨 Marcar como terminada", "done");
        else if (c.payment_status === "held") info("✅ Marcada como terminada. Esperando la confirmación del cliente.");
        else info("⏳ Esperando el pago del cliente. Empieza cuando el pago quede reservado.");
      }
    } else {
      if (c.request_status === "pending") info("⏳ Esperando respuesta del profesional.");
      if (c.hired && j?.status === "in_progress") {
        if (!c.payment_status || ["pending", "cancelled", "failed"].includes(c.payment_status)) {
          info("Presupuesto aceptado. Paga de forma segura: el dinero queda reservado hasta que confirmes.");
          btn("💳 Pagar ahora", "pay");
        } else if (c.payment_status === "held") {
          info(c.work_done ? "🔨 El profesional ha marcado la obra como terminada." : `💳 ${money(c.payment_amount_cents, true)} reservados en ObraMap.`);
          btn("✅ Confirmar obra terminada", "confirm", c.work_done ? "btn-primary" : "btn-ghost");
        }
      }
    }
    if (j?.status === "completed" && c.hired) info("🎉 Obra completada.");
  }
  bar.replaceChildren(...items);
  bar.hidden = !items.length;
}

async function dealAction(act) {
  const c = cur;
  try {
    if (act === "req-yes" || act === "req-no") {
      cur = await api.post(`/conversations/${c.id}/request`, { accept: act === "req-yes" });
      renderDeal();
      if (act === "req-yes" && cur.can_quote) openOffer();
    }
    if (act === "offer") openOffer();
    if (act === "done") {
      if (!confirm("¿Has terminado la obra? El cliente revisará y confirmará para liberar el pago.")) return;
      await api.post(`/payments/jobs/${c.job.id}/done`);
      toast("Obra marcada como terminada", "success");
    }
    if (act === "pay") return pay(c);
    if (act === "confirm" && await clientAction("confirm", c.job.id)) { /* system message arrives via the chat */ }
    await reloadCurrent();
  } catch (e) { toastError(e); }
}

async function pay(c) {
  const { url } = await api.post(`/payments/jobs/${c.job.id}/checkout?conversation_id=${c.id}`);
  location.assign(url); // Stripe-hosted Checkout; comes back to this chat
}

function openOffer() {
  $("#offerJob").textContent = cur.job ? `${cur.job.title} · ${money(cur.job.budget_cents)}` : "";
  $("#oPrice").value = cur.job?.budget_cents ? cur.job.budget_cents / 100 : "";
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
  box.replaceChildren(...nodes);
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
  const bubble = h("div", { class: "bubble" },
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
      q?.days && h("div", { class: "muted" }, `Plazo: ${q.days} días`),
      h("div", { class: "msg-text", style: "margin-top:8px" }, q?.message ?? m.text),
      canAnswer && h("div", { class: "row", style: "margin-top:12px;gap:6px" },
        h("button", { class: "btn btn-primary btn-sm", type: "button", "data-quote-accept": q.id }, "Aceptar y pagar"),
        h("button", { class: "btn btn-ghost btn-sm", type: "button", "data-quote-reject": q.id }, "Rechazar")),
      h("div", { class: "msg-meta" }, hhmm(m.created_at), " ", ticks(m))));
}

async function acceptAndPay(qid) {
  const m = msgs.find(x => x.quote?.id === qid);
  if (!confirm(`¿Aceptar la propuesta por ${money(m.quote.price_cents, true)} y pagar? El dinero queda reservado en ObraMap hasta que confirmes la obra.`)) return;
  await api.post(`/quotes/${qid}/accept`);
  try { await pay(cur); }
  catch (e) {
    toastError(e); // e.g. the contractor has not activated payouts yet: accepted, pay later from here
    await reloadCurrent();
  }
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
  input.value = ""; autoGrow(); updateContactHint();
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
    if (here && addMessage(m)) {
      renderMsgs({});
      if (m.kind === "system" || m.kind === "quote") reloadCurrent(); // deal state changed
      markRead();
    }
    bumpConv(ev.conversation_id, m, { countUnread: !m.mine && !(here && document.visibilityState === "visible") });
  }
  if (ev.type === "read" && cur?.id === ev.conversation_id) {
    cur.other_last_read = Math.max(cur.other_last_read, ev.last_read);
    renderMsgs({});
  }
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
    const deal = list.some(m => m.kind === "system" || m.kind === "quote");
    let added = false;
    for (const m of list) added = addMessage(m) || added;
    const readMoved = d.other_last_read !== cur.other_last_read;
    cur = d;
    if (deal) return reloadCurrent();
    if (added || readMoved) { renderMsgs({}); renderHead(); }
    if (added) markRead();
  } catch { /* offline: try again on the next tick */ }
}

// ── wiring ──
function wire() {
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
  input.addEventListener("input", () => { autoGrow(); updateContactHint(); });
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

  $("#dealBar").addEventListener("click", (e) => {
    const b = e.target.closest("[data-deal]");
    if (b) busy(b, () => dealAction(b.dataset.deal));
  });
  $("#chatMsgs").addEventListener("click", (e) => {
    const a = e.target.closest("[data-quote-accept]"), r = e.target.closest("[data-quote-reject]");
    const more = e.target.closest("[data-more]");
    if (a) busy(a, () => acceptAndPay(+a.dataset.quoteAccept).catch(toastError));
    if (r) busy(r, () => rejectQuote(+r.dataset.quoteReject).catch(toastError));
    if (more) busy(more, loadOlder);
  });

  // menu ⋯
  const menu = $("#chatMenu"), mbtn = $("#chatMenuBtn");
  const setMenu = (open) => { menu.hidden = !open; mbtn.setAttribute("aria-expanded", String(open)); };
  mbtn.addEventListener("click", (e) => { e.stopPropagation(); setMenu(menu.hidden); });
  document.addEventListener("click", () => setMenu(false));
  menu.addEventListener("click", (e) => {
    const b = e.target.closest("[data-menu]");
    if (!b) return;
    setMenu(false);
    if (b.dataset.menu === "report") return openModal("reportOverlay");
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
    busy(e.submitter, async () => {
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
