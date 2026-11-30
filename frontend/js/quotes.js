// Quotes: send (contractor, from the map), list + accept (client, dashboard), withdraw.
import { api } from "./api.js";
import { $, busy, closeModal, count, esc, fmtDate, money, openModal, stars, toCents, toast, toastError } from "./ui.js";

const QSTATUS = { pending: "Pendiente", accepted: "Aceptado", rejected: "No seleccionado", withdrawn: "Retirado" };
const QTAG = { pending: "tag-st-in_progress", accepted: "tag-st-open", rejected: "tag-st-expired", withdrawn: "tag-st-expired" };
export const quoteTag = (s) => `<span class="tag ${QTAG[s]}">${QSTATUS[s]}</span>`;

let currentJob = null;

export function openQuoteModal(job) {
  currentJob = job;
  $("#quoteJobTitle").textContent = `${job.title} · ${money(job.budget_cents)}`;
  $("#qPrice").value = job.budget_cents ? job.budget_cents / 100 : "";
  openModal("quoteOverlay");
}

// wired once per page that has the quote modal
const form = document.getElementById("quoteForm");
form?.addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    try {
      await api.post(`/jobs/${currentJob.id}/quotes`, {
        price_cents: toCents($("#qPrice").value),
        days: $("#qDays").value ? +$("#qDays").value : null,
        message: $("#qMsg").value,
      });
      closeModal("quoteOverlay");
      form.reset();
      toast("Presupuesto enviado. Te avisaremos por email.", "success");
    } catch (err) { toastError(err); }
  });
});

/** Client view: all quotes for one of my jobs, with accept buttons while the job is open. */
export function quotesHtml(job, quotes) {
  if (!quotes.length) return `<p class="muted" style="margin-top:8px">Aún no hay presupuestos.</p>`;
  return quotes.map(q => `<div class="list-item" style="background:var(--surface)">
    <div class="grow">
      <div class="row"><a href="contractor.html?id=${q.contractor_id}"><b>${esc(q.contractor_name)}</b></a>
        ${q.contractor_reviews ? `${stars(q.contractor_rating)} <span class="muted">(${q.contractor_reviews})</span>` : `<span class="muted">Nuevo</span>`}
        ${quoteTag(q.status)}</div>
      <p class="detail-desc" style="margin:6px 0 0">${esc(q.message)}</p>
      <div class="muted" style="font-size:12px">${q.days ? `Plazo: ${count(q.days, "día", "días")} · ` : ""}${fmtDate(q.created_at)}</div>
    </div>
    <div class="actions" style="flex-direction:column;align-items:flex-end">
      <div class="card-price" style="font-size:18px">${money(q.price_cents, true)}</div>
      ${job.status === "open" && q.status === "pending"
        ? `<button class="btn btn-primary btn-sm" data-accept="${q.id}" data-price="${q.price_cents}" data-name="${esc(q.contractor_name)}">Aceptar</button>` : ""}
    </div></div>`).join("");
}

export async function acceptQuote(btn) {
  const { accept: id, price, name } = btn.dataset;
  if (!confirm(`¿Aceptar el presupuesto de ${name} por ${money(+price, true)}? Los demás se rechazarán.`)) return false;
  return busy(btn, async () => {
    try {
      await api.post(`/quotes/${id}/accept`);
      toast("Presupuesto aceptado. Coordina los detalles y el pago en el chat.", "success");
      return true;
    } catch (err) { toastError(err); return false; }
  });
}

export async function withdrawQuote(id) {
  if (!confirm("¿Retirar este presupuesto?")) return false;
  try { await api.post(`/quotes/${id}/withdraw`); toast("Presupuesto retirado"); return true; }
  catch (err) { toastError(err); return false; }
}
