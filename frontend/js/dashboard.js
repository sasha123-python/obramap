// dashboard.html controller: client → my jobs + quotes + reviews;
// contractor → my quotes + mark work done. Free platform: no payments.
import { api } from "./api.js";
import { accountHtml, bindAccount } from "./account.js";
import { getUser, loadMe, onAuthChange, openAuth } from "./auth.js";
import { acceptQuote, quoteTag, quotesHtml, withdrawQuote } from "./quotes.js";
import * as reviews from "./reviews.js";
import {
  $, STATUS_LABEL, busy, catLabel, count, errorState, esc, fmtDate, hideLoading, icon, money, toast, toastError,
} from "./ui.js";

export async function initDashboard() {
  await loadMe();
  onAuthChange(render);
  await render();
  hideLoading();
}

async function render() {
  const u = getUser();
  const box = $("#content");
  if (!u) {
    box.innerHTML = `<div class="empty"><div class="empty-icon">🔒</div><div class="empty-txt">Inicia sesión para ver tu panel.</div>
      <button class="btn btn-primary" style="margin-top:14px" id="dashLogin">Acceder</button></div>`;
    $("#dashLogin").onclick = () => openAuth("login");
    return;
  }
  box.innerHTML = `<h1 class="h1">Hola, ${esc(u.name.split(" ")[0])}</h1>
    <p class="muted">${u.role === "client" ? "Tus obras y presupuestos." : "Tus presupuestos y trabajos."}</p>
    <div id="dashBody"><div class="spin" style="margin:30px auto"></div></div>
    <div id="accountSlot">${accountHtml(u)}</div>`;
  bindAccount($("#accountSlot"));
  try {
    if (u.role === "client") await renderClient();
    else await renderPro();
  } catch (e) { errorState($("#dashBody"), e, render); }
  if (location.hash === "#cuenta") $("#cuenta")?.scrollIntoView({ block: "start" });
}

// ── client ──
async function renderClient() {
  const [jobs] = await Promise.all([api.get("/jobs/mine"), reviews.loadMine()]);
  const body = $("#dashBody");
  if (!jobs.length) {
    body.innerHTML = `<div class="empty"><div class="empty-icon">${icon("obras", 64)}</div><div class="empty-txt">Aún no has publicado obras.</div>
      <a class="btn btn-primary" style="margin-top:14px" href="./">Publicar en el mapa</a></div>`;
    return;
  }
  body.innerHTML = `<h2 class="h2">Mis obras (${jobs.length})</h2>` + jobs.map(jobHtml).join("");
  body.onclick = async (e) => {
    const t = e.target;
    const tog = t.closest("[data-toggle]");
    if (tog) return toggleQuotes(+tog.dataset.toggle, jobs.find(j => j.id === +tog.dataset.toggle));
    if (t.closest("[data-accept]")) { if (await acceptQuote(t.closest("[data-accept]"))) render(); return; }
    const act = t.closest("[data-job-act]");
    if (act) busy(act, async () => { if (await clientJobAction(act.dataset.jobAct, +act.dataset.job)) render(); });
    const rev = t.closest("[data-review]");
    if (rev) reviews.openReviewModal(+rev.dataset.review, render);
  };
  const hash = location.hash.match(/^#job-(\d+)$/);
  if (hash) {
    const j = jobs.find(x => x.id === +hash[1]);
    if (j) { await toggleQuotes(j.id, j); document.getElementById(`job-${j.id}`)?.scrollIntoView({ block: "start" }); }
  }
}

async function clientJobAction(act, jobId) {
  try {
    if (act === "confirm") {
      if (!confirm("¿Confirmar que el trabajo está terminado? Podrás dejar una valoración al profesional.")) return false;
      await api.post(`/jobs/${jobId}/confirm`);
      toast("Trabajo confirmado. ¡Ya puedes dejar tu valoración!", "success");
      return true;
    }
    if (act === "cancel") {
      if (!confirm("¿Cancelar esta obra en curso?")) return false;
      await api.post(`/jobs/${jobId}/cancel`);
      toast("Obra cancelada");
      return true;
    }
  } catch (e) { toastError(e); }
  return false;
}

function progressHtml(j) {
  if (j.status !== "in_progress") return "";
  return `<div class="contact-box" style="margin-top:10px"><div class="row" style="justify-content:space-between">
    <span class="muted">${j.work_done_at ? "🔨 El profesional ha marcado el trabajo como terminado." : "En curso. Coordina los detalles y el pago en el chat."}</span>
    <div class="row" style="gap:6px">
      <a class="btn btn-ghost btn-sm" href="messages.html?job=${j.id}">💬 Chat</a>
      <button class="btn btn-primary btn-sm" data-job-act="confirm" data-job="${j.id}">✅ Confirmar terminado</button>
      ${!j.work_done_at ? `<button class="btn btn-ghost btn-sm" data-job-act="cancel" data-job="${j.id}">Cancelar</button>` : ""}
    </div></div></div>`;
}

function jobHtml(j) {
  return `<div class="panel" id="job-${j.id}" style="margin-bottom:12px">
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <div style="flex:1;min-width:220px">
        <div class="row" style="gap:6px;margin-bottom:6px"><span class="tag tag-st-${j.status}">${STATUS_LABEL[j.status]}</span>
          <span class="tag tag-cat">${catLabel(j.category)}</span>${j.district ? `<span class="tag tag-dist">📍 ${esc(j.district)}</span>` : ""}</div>
        <div class="card-title" style="font-size:16px">${esc(j.title)}</div>
        <div class="muted" style="font-size:12px;margin-top:4px">${esc(j.address)} · publicada el ${fmtDate(j.created_at)}</div>
      </div>
      <div class="job-side"><div class="card-price" style="font-size:16px">${money(j.budget_cents)}</div>
        <button class="btn btn-ghost btn-sm" data-toggle="${j.id}">💬 Presupuestos${j.quotes_count ? ` (${j.quotes_count})` : ""}</button></div>
    </div>
    ${progressHtml(j)}
    ${j.status === "completed" ? reviews.reviewSlotHtml(j) : ""}
    <div id="quotes-${j.id}" hidden></div>
  </div>`;
}

async function toggleQuotes(jobId, job) {
  const slot = document.getElementById(`quotes-${jobId}`);
  if (!slot.hidden) { slot.hidden = true; return; }
  slot.hidden = false;
  slot.innerHTML = `<div class="spin" style="margin:14px auto"></div>`;
  try { slot.innerHTML = `<div style="margin-top:14px">${quotesHtml(job, await api.get(`/jobs/${jobId}/quotes`))}</div>`; }
  catch (e) { slot.innerHTML = ""; toastError(e); }
}

// ── contractor ──
async function renderPro() {
  const quotes = await api.get("/quotes/mine");
  const body = $("#dashBody");
  body.innerHTML = `<h2 class="h2">Mis presupuestos (${quotes.length})</h2>
    ${quotes.length ? quotes.map(q => `<div class="list-item">
      <div class="grow"><div class="row" style="gap:6px">${quoteTag(q.status)}<span class="tag tag-st-${q.job_status}">Obra: ${STATUS_LABEL[q.job_status]}</span></div>
        <div class="card-title" style="margin-top:6px">${esc(q.job_title)}</div>
        <div class="muted" style="font-size:12px">${fmtDate(q.created_at)}${q.days ? ` · ${count(q.days, "día", "días")}` : ""}</div></div>
      <div class="actions" style="flex-direction:column;align-items:flex-end">
        <div class="card-price">${money(q.price_cents, true)}</div>
        ${q.status === "pending" ? `<button class="btn btn-ghost btn-sm" data-withdraw="${q.id}">Retirar</button>` : ""}
        ${q.status === "accepted" && q.job_status === "in_progress"
          ? `<button class="btn btn-primary btn-sm" data-done="${q.job_id}">🔨 Trabajo terminado</button>` : ""}
      </div></div>`).join("")
    : `<div class="empty"><div class="empty-icon">💶</div><div class="empty-txt">Aún no has enviado presupuestos.</div>
       <a class="btn btn-primary" style="margin-top:14px" href="./">Buscar obras en el mapa</a></div>`}`;
  body.onclick = async (e) => {
    const w = e.target.closest("[data-withdraw]");
    if (w && await withdrawQuote(+w.dataset.withdraw)) return render();
    const d = e.target.closest("[data-done]");
    if (d) busy(d, async () => {
      if (!confirm("¿Marcar este trabajo como terminado? Avisaremos al cliente para que lo confirme.")) return;
      try {
        await api.post(`/jobs/${+d.dataset.done}/done`);
        toast("Trabajo marcado como terminado", "success");
        render();
      } catch (err) { toastError(err); }
    });
  };
}
