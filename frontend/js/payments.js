// Payments UI. The browser never decides a payment status: it only shows what the server
// (updated by Stripe webhooks) reports, and redirects to Stripe Checkout / onboarding.
import { api } from "./api.js";
import { askText, esc, money, toast, toastError } from "./ui.js";

const PAY_LABEL = {
  pending: "Pendiente de pago", held: "Pagado · reservado por ObraMap", released: "Transferido al profesional",
  refunded: "Reembolsado", failed: "Pago fallido", cancelled: "Pago cancelado",
  disputed: "Disputa bancaria abierta",
};

/** Poll (max ~30 s) until the webhook moved the payment out of "pending". */
export async function waitForWebhook(jobId) {
  for (let i = 0; i < 15; i++) {
    const p = (await api.get("/payments/mine").catch(() => [])).find(x => x.job_id === jobId);
    if (p && p.status !== "pending") return p;
    await new Promise(r => setTimeout(r, 2000));
  }
  return null;
}

export async function loadPayments() {
  const list = await api.get("/payments/mine");
  return Object.fromEntries(list.map(p => [p.job_id, p]));
}

/** Payment box under a client's job in the dashboard. */
export function clientJobHtml(job, p) {
  if (job.status === "open" || job.status === "expired") return "";
  const st = p ? `<span class="tag ${p.status === "held" || p.status === "released" ? "tag-st-open" : "tag-st-in_progress"}">${PAY_LABEL[p.status]}</span>` : "";
  let body = "", btns = "";
  const pay = `<button class="btn btn-primary btn-sm" data-pay-act="checkout" data-job="${job.id}">💳 Pagar de forma segura</button>`;
  const cancel = (label) => `<button class="btn btn-danger btn-sm" data-pay-act="cancel" data-job="${job.id}">${label}</button>`;

  if (job.status === "in_progress") {
    if (!p || ["pending", "cancelled", "failed"].includes(p.status)) {
      body = "Paga ahora: el dinero queda reservado y el profesional no lo recibe hasta que confirmes que la obra está terminada.";
      btns = pay + cancel("Cancelar obra");
    } else if (p.status === "held" && p.releasing) {
      body = "⏳ Transfiriendo el pago al profesional…";
    } else if (p.status === "held" && p.refunding) {
      body = "⏳ Reembolso en curso…";
    } else if (p.status === "held" && p.dispute_open) {
      body = "⚖️ Disputa abierta: el pago está congelado hasta que ObraMap la resuelva.";
    } else if (p.status === "held") {
      body = `Tienes ${money(p.amount_cents, true)} reservados. Confirma cuando el trabajo esté terminado.`;
      if (p.auto_confirm_at) body += ` Si no respondes, se confirmará automáticamente el ${new Date(p.auto_confirm_at).toLocaleDateString("es-ES")}.`;
      if (p.transfer_error) body += ` ${p.transfer_error}`;
      btns = `<button class="btn btn-primary btn-sm" data-pay-act="confirm" data-job="${job.id}">✅ Confirmar obra terminada</button>` +
        // after "done" the client cannot refund himself: a dispute freezes the money and ObraMap decides
        (p.work_done ? `<button class="btn btn-danger btn-sm" data-pay-act="dispute" data-job="${job.id}">⚖️ Abrir disputa</button>`
                     : cancel("Cancelar y reembolsar"));
    } else if (p.status === "disputed") {
      body = "Tu banco ha abierto una disputa sobre este pago. El dinero queda congelado hasta que se resuelva.";
    }
  } else if (job.status === "cancelled" && p?.status === "held") {
    body = p.refunding ? "⏳ Reembolso en curso…" : "El reembolso falló. El dinero sigue reservado: vuelve a intentarlo.";
    if (!p.refunding) btns = cancel("Reintentar reembolso");
  } else if (p) {
    body = p.status === "released" ? (p.refunding ? "⏳ Reembolso en curso…" : `Pagado ${money(p.amount_cents, true)}.`) :
      p.status === "refunded" ? `Se devolvieron ${money(p.amount_cents, true)} a tu tarjeta.` :
      p.status === "disputed" ? "Tu banco ha abierto una disputa sobre este pago. Stripe la está resolviendo." : "";
  }
  if (!body && !st) return "";
  return `<div class="contact-box" style="margin-top:14px"><div class="row" style="justify-content:space-between">
    <div><div style="margin-bottom:4px">${st}</div><span class="muted">${esc(body)}</span></div>
    <div class="row" style="gap:6px">${btns}</div></div></div>`;
}

/** `conversationId` (optional): Stripe sends the client back to that chat instead of the dashboard. */
export async function clientAction(act, jobId, conversationId = null) {
  try {
    if (act === "checkout") {
      const q = conversationId ? `?conversation_id=${conversationId}` : "";
      const { url } = await api.post(`/payments/jobs/${jobId}/checkout${q}`);
      location.assign(url); // Stripe-hosted Checkout (same tab: no popup to be blocked)
      return false;
    }
    if (act === "confirm") {
      if (!confirm("¿Confirmas que la obra está terminada? Se transferirá el pago al profesional.")) return false;
      await api.post(`/payments/jobs/${jobId}/confirm`);
      toast("¡Gracias! Transfiriendo el pago al profesional.", "success");
      return true;
    }
    if (act === "dispute") {
      const reason = await askText({
        title: "⚖️ Abrir disputa",
        text: "El pago quedará congelado. ObraMap revisará el caso con los dos y decidirá si el dinero se devuelve " +
              "o se paga al profesional.",
        label: "¿Qué problema hay con la obra?",
        placeholder: "Por ejemplo: faltan los remates del baño y el profesional no responde.",
        min: 5, max: 2000, confirmLabel: "Abrir disputa", danger: true,
      });
      if (reason == null) return false;
      await api.post(`/payments/jobs/${jobId}/dispute`, { reason });
      toast("Disputa abierta. El pago queda congelado.", "success");
      return true;
    }
    if (act === "cancel") {
      if (!confirm("¿Cancelar la obra o reintentar el reembolso? Si ya pagaste, te devolveremos el dinero.")) return false;
      await api.post(`/payments/jobs/${jobId}/cancel`);
      toast("Obra cancelada", "success");
      return true;
    }
  } catch (e) { toastError(e); }
  return false;
}

/** Contractor: Stripe onboarding status + received payouts. */
export async function renderPayoutBox(el) {
  if (!el) return;
  try {
    const [st, pays] = await Promise.all([api.get("/payments/connect/status"), api.get("/payments/mine")]);
    const mine = pays.filter(p => ["released", "held", "disputed"].includes(p.status));
    const total = mine.filter(p => p.status === "released").reduce((s, p) => s + p.payout_cents, 0);
    el.innerHTML = st.ready
      ? `<div class="row" style="justify-content:space-between"><div><span class="tag tag-st-open">✓ Cobros activos</span>
           <p class="muted" style="margin-top:6px">Cobrado: <b style="color:var(--accent)">${money(total, true)}</b> (ya descontada la comisión de ObraMap)</p></div>
           <button class="btn btn-ghost btn-sm" data-onboard>Datos en Stripe</button></div>
         ${mine.length ? `<div style="margin-top:12px">${mine.map(p => `<div class="list-item"><div class="grow">${esc(p.job_title)}
           <div class="muted" style="font-size:12px">${PAY_LABEL[p.status]}</div></div>
           <div class="card-price">${money(p.payout_cents, true)}</div></div>`).join("")}</div>` : ""}`
      : `<p class="muted" style="margin-bottom:12px">${st.has_account ? "Completa tus datos en Stripe para poder cobrar."
           : "Activa los cobros para que los clientes puedan pagarte de forma segura. Usamos Stripe (modo test)."}</p>
         <button class="btn btn-primary" data-onboard>${st.has_account ? "Continuar en Stripe" : "Activar cobros con Stripe"}</button>`;
    el.querySelector("[data-onboard]")?.addEventListener("click", async (e) => {
      e.currentTarget.disabled = true;
      try { location.assign((await api.post("/payments/connect/onboard")).url); }
      catch (err) { toastError(err); e.currentTarget.disabled = false; }
    });
  } catch (e) {
    el.innerHTML = `<p class="muted">${esc(e.message)}</p>`;
  }
}
