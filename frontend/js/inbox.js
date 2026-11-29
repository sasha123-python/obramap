// Messenger client shared by every page: one WebSocket (push only) with polling fallback,
// the unread badge in the topbar, and the "Escribir al maestro / al cliente" buttons.
// Loaded by auth.js, so pages do not import it themselves.
import { API_BASE, api } from "./api.js";
import { getUser, loadMe, onAuthChange, requireAuth } from "./auth.js";
import { $, busy, closeModal, fmtDate, money, openModal, toast, toastError } from "./ui.js";

const WS_URL = API_BASE.replace(/^http/, "ws") + "/ws";
const listeners = new Set();
let ws = null, live = false, retry = 0, pingT = null, pollT = null, reconnectT = null, unread = 0;

/** Subscribe to {type:"message"|"read"|"typing"|"presence"|"info_answered"|"live", ...}. Returns an unsubscribe fn. */
export const onChatEvent = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
export const isLive = () => live;
/** "escribiendo…" for the other side; throttled here to ≤1 event per 2 s (the server throttles too). */
let typingAt = 0;
export function sendTyping(conversationId) {
  const now = Date.now();
  if (now - typingAt < 2000 || ws?.readyState !== 1) return;
  typingAt = now;
  ws.send(JSON.stringify({ type: "typing", conversation_id: conversationId }));
}
const emit = (ev) => listeners.forEach(fn => { try { fn(ev); } catch (e) { console.error(e); } });

function setLive(v) {
  if (live === v) return;
  live = v;
  emit({ type: "live", live: v });
}

// ── badge ──
export function setUnread(n) {
  unread = Math.max(0, n | 0);
  const b = document.getElementById("msgBadge");
  if (!b) return;
  b.textContent = unread > 99 ? "99+" : String(unread);
  b.hidden = !unread;
}
export const refreshUnread = () => api.get("/conversations/unread").then(r => setUnread(r.unread)).catch(() => {});

// ── socket with exponential backoff; while it is down the page polls ──
function connect() {
  clearTimeout(reconnectT);
  if (!getUser() || !getUser().email_verified || ws) return; // chat needs a confirmed email (server closes 4403)
  try { ws = new WebSocket(WS_URL); } catch { return scheduleReconnect(); }
  ws.onopen = () => {
    retry = 0; setLive(true);
    clearInterval(pollT); pollT = null;
    pingT = setInterval(() => ws?.readyState === 1 && ws.send('{"type":"ping"}'), 25000);
    refreshUnread(); // catch up on anything missed while disconnected
  };
  ws.onmessage = (e) => {
    let ev; try { ev = JSON.parse(e.data); } catch { return; }
    if (ev.type === "message" && !ev.message.mine && !onChatPage(ev.conversation_id)) setUnread(unread + 1);
    if (["message", "read", "typing", "presence", "info_answered"].includes(ev.type)) emit(ev);
  };
  ws.onclose = (e) => {
    clearInterval(pingT); ws = null; setLive(false);
    // 4401: the session was revoked (logout elsewhere, password change) or expired → re-check, no reconnect loop
    if (e.code === 4401) { loadMe(); return; }
    if (e.code === 4403) return; // email not confirmed: no socket until it is (no reconnect loop)
    startPolling();
    if (getUser()) scheduleReconnect();
  };
}
function scheduleReconnect() {
  const delay = Math.min(30000, 1000 * 2 ** retry++) + Math.random() * 500;
  reconnectT = setTimeout(connect, delay);
}
function startPolling() {
  if (pollT || !getUser()) return;
  pollT = setInterval(refreshUnread, 30000);
}
function disconnect() {
  clearTimeout(reconnectT); clearInterval(pollT); clearInterval(pingT); pollT = null;
  if (ws) { ws.onclose = null; ws.close(); ws = null; }
  setLive(false); setUnread(0);
}

/** The messages page marks the open conversation as read itself; don't bump the badge for it. */
let openConversation = null;
export const setOpenConversation = (id) => { openConversation = id; };
const onChatPage = (cid) => openConversation === cid && document.visibilityState === "visible";

onAuthChange((u) => {
  if (u) { setUnread(unread); refreshUnread(); connect(); } else disconnect();
});
if (getUser()) { refreshUnread(); connect(); }

// ── "Escribir al maestro" / "Escribir al cliente" (delegated; capture so cards don't also select) ──
document.addEventListener("click", (e) => {
  const b = e.target.closest?.("[data-chat-pro], [data-chat-job]");
  if (!b) return;
  e.preventDefault(); e.stopPropagation();
  busy(b, () => (b.dataset.chatPro ? writeToPro(+b.dataset.chatPro)
    : writeToClient(+b.dataset.chatJob, +b.dataset.jobOwner || null)).catch(toastError));
}, true);

const openChat = (c) => location.assign(`messages.html?c=${c.id}`);

export async function writeToPro(contractorId) {
  const u = await requireAuth("login");            // anonymous → login, then continue right here
  if (u.role !== "client") return toast("Solo los clientes pueden escribir a profesionales", "error");
  if (u.id === contractorId) return;
  const jobs = (await api.get("/jobs/mine")).filter(j => j.status === "open" || j.status === "in_progress");
  const jobId = jobs.length ? await pickJob(jobs) : null;
  if (jobId === undefined) return; // cancelled
  openChat(await api.post("/conversations", { contractor_id: contractorId, job_id: jobId }));
}

/** "💬 Mensajes" on a job: contractor → chat with the owner; the owner (after logging in here) → that job's chats. */
export async function writeToClient(jobId, ownerId = null) {
  const u = await requireAuth("login");
  if (ownerId && u.id === ownerId) return location.assign(`messages.html?job=${jobId}`);
  if (u.role !== "contractor") return toast("Solo los profesionales pueden escribir al cliente", "error");
  openChat(await api.post("/conversations", { job_id: jobId }));
}

/** Which of my jobs is the chat about? Resolves job id, null (general question) or undefined (cancel). */
function pickJob(jobs) {
  if (!$("#chatJobOverlay")) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="chatJobOverlay" role="dialog" aria-modal="true" aria-label="Elegir obra">
      <form class="modal" id="chatJobForm">
        <div class="modal-title">¿Sobre qué <span>obra</span>?</div>
        <p class="muted" style="margin-bottom:14px">Así el profesional podrá enviarte un presupuesto y pagarás de forma segura.</p>
        <div class="pick-list" id="chatJobList"></div>
        <div class="mf"><button type="button" class="btn btn-ghost" data-close>Cancelar</button>
          <button class="btn btn-primary" type="submit">Abrir chat</button></div>
      </form>
    </div>`);
  }
  const list = $("#chatJobList");
  list.replaceChildren(...jobs.map((j, i) => pickRow(String(j.id), j.title, `${money(j.budget_cents)} · ${fmtDate(j.created_at)}`, i === 0)),
    pickRow("", "Solo una consulta", "Sin obra concreta", false));
  openModal("chatJobOverlay");
  return new Promise((resolve) => {
    const form = $("#chatJobForm"), ov = $("#chatJobOverlay");
    const done = (v) => { form.onsubmit = null; obs.disconnect(); closeModal("chatJobOverlay"); resolve(v); };
    form.onsubmit = (e) => {
      e.preventDefault();
      const v = form.querySelector("input[name=chatJob]:checked")?.value;
      done(v ? +v : null);
    };
    // closed with Esc / backdrop / Cancelar → undefined
    const obs = new MutationObserver(() => { if (!ov.classList.contains("open")) done(undefined); });
    obs.observe(ov, { attributes: true, attributeFilter: ["class"] });
  });
}

function pickRow(value, title, sub, checked) {
  const label = document.createElement("label");
  label.className = "pick-row";
  const input = Object.assign(document.createElement("input"), { type: "radio", name: "chatJob", value, checked });
  const txt = document.createElement("span");
  const b = document.createElement("b"); b.textContent = title;
  const s = document.createElement("small"); s.textContent = sub;
  txt.append(b, s);
  label.append(input, txt);
  return label;
}
