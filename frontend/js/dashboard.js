// dashboard.html controller: client → my jobs + quotes (+ payments, reviews);
// contractor → my quotes (+ payouts). Payment/review parts come from payments.js / reviews.js.
import { api } from "./api.js";
import { accountHtml, bindAccount } from "./account.js";
import { getUser, loadMe, onAuthChange, openAuth } from "./auth.js";
import * as payments from "./payments.js";
import { acceptQuote, quoteTag, quotesHtml, withdrawQuote } from "./quotes.js";
import * as reviews from "./reviews.js";
import {
  $, STATUS_LABEL, busy, catLabel, count, errorState, esc, fmtDate, hideLoading, icon, money, toast, toastError,
} from "./ui.js";

const ext = { payments, reviews };

export async function initDashboard() {
  await loadMe();
  onAuthChange(render);
  await render();
  hideLoading();
  // back from Stripe: the webhook may arrive a moment later, so refresh once
  const qs = new URLSearchParams(location.search);
  if (qs.has("paid")) {
    toast("Pago recibido. Confirmando con Stripe…", "success");
    payments.waitForWebhook(+qs.get("paid")).then(render);
  }
  if (qs.has("cancelled")) toast("Pago cancelado");
  if (qs.has("onboarding")) toast("Datos de cobro actualizados", "success");
  if ([...qs.keys()].length) history.replaceState(null, "", location.pathname + location.hash);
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
    <p class="muted">${u.role === "client" ? "Tus obras, presupuestos y pagos." : "Tus presupuestos y cobros."}</p>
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
  const jobs = await api.get("/jobs/mine");
  const [pays] = await Promise.all([ext.payments ? ext.payments.loadPayments() : {}, ext.reviews?.loadMine()]);
  const body = $("#dashBody");
  if (!jobs.length) {
    body.innerHTML = `<div class="empty"><div class="empty-icon">${icon("obras", 64)}</div><div class="empty-txt">Aún no has publicado obras.</div>
      <a class="btn btn-primary" style="margin-top:14px" href="./">Publicar en el mapa</a></div>`;
    return;
  }
  body.innerHTML = `<h2 class="h2">Mis obras (${jobs.length})</h2>` + jobs.map(j => jobHtml(j, pays[j.id])).join("");
  body.onclick = async (e) => {
    const t = e.target;
    const tog = t.closest("[data-toggle]");
    if (tog) return toggleQuotes(+tog.dataset.toggle, jobs.find(j => j.id === +tog.dataset.toggle));
    if (t.closest("[data-accept]")) { if (await acceptQuote(t.closest("[data-accept]"))) render(); return; }
    const act = t.closest("[data-pay-act]");
    if (act && ext.payments) busy(act, async () => { if (await ext.payments.clientAction(act.dataset.payAct, +act.dataset.job)) render(); });
    const rev = t.closest("[data-review]");
    if (rev && ext.reviews) ext.reviews.openReviewModal(+rev.dataset.review, render);
  };
  const hash = location.hash.match(/^#job-(\d+)$/);
  if (hash) {
    const j = jobs.find(x => x.id === +hash[1]);
    if (j) { await toggleQuotes(j.id, j); document.getElementById(`job-${j.id}`)?.scrollIntoView({ block: "start" }); }
  }
}

function jobHtml(j, pay) {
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
    ${ext.payments ? ext.payments.clientJobHtml(j, pay) : ""}
    ${ext.reviews && j.status === "completed" ? ext.reviews.reviewSlotHtml(j) : ""}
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
  body.innerHTML = `${ext.payments ? `<h2 class="h2">Cobros</h2><div class="panel" id="payoutSlot"></div>` : ""}
    <h2 class="h2">Mis presupuestos (${quotes.length})</h2>
    ${quotes.length ? quotes.map(q => `<div class="list-item">
      <div class="grow"><div class="row" style="gap:6px">${quoteTag(q.status)}<span class="tag tag-st-${q.job_status}">Obra: ${STATUS_LABEL[q.job_status]}</span></div>
        <div class="card-title" style="margin-top:6px">${esc(q.job_title)}</div>
        <div class="muted" style="font-size:12px">${fmtDate(q.created_at)}${q.days ? ` · ${count(q.days, "día", "días")}` : ""}</div></div>
      <div class="actions" style="flex-direction:column;align-items:flex-end">
        <div class="card-price">${money(q.price_cents, true)}</div>
        ${q.status === "pending" ? `<button class="btn btn-ghost btn-sm" data-withdraw="${q.id}">Retirar</button>` : ""}
      </div></div>`).join("")
    : `<div class="empty"><div class="empty-icon">💶</div><div class="empty-txt">Aún no has enviado presupuestos.</div>
       <a class="btn btn-primary" style="margin-top:14px" href="./">Buscar obras en el mapa</a></div>`}`;
  if (ext.payments) ext.payments.renderPayoutBox($("#payoutSlot"));
  body.onclick = async (e) => {
    const w = e.target.closest("[data-withdraw]");
    if (w && await withdrawQuote(+w.dataset.withdraw)) render();
  };
}
