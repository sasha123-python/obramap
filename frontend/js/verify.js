// verificar.html: the link from «Confirma tu email» / «Confirma tu nuevo email». The token is POSTed (never
// consumed by a GET, so mail scanners that prefetch links cannot burn it) and removed from the address bar.
import { api } from "./api.js";
import { loadMe } from "./auth.js";
import { $, busy, esc, toast, toastError } from "./ui.js";

function show(icon, title, text, actions = "") {
  $("#verifyBox").innerHTML = `<div class="empty-icon">${icon}</div><h1 class="h2">${title}</h1>
    <p class="muted">${text}</p><div class="row">${actions}</div>`;
}

export async function initVerifyPage() {
  const token = new URLSearchParams(location.search).get("token") || "";
  history.replaceState(null, "", location.pathname); // no token in history, screenshots or the Referer
  if (!token) return invalid("Falta el enlace de confirmación.");
  try {
    const r = await api.post("/auth/verify-email", { token });
    await loadMe(); // the banner disappears, chat/publish unlock in this tab
    show("✅", "¡Email confirmado!", r.purpose === "change"
      ? `Tu cuenta usa ahora <b>${esc(r.email)}</b>.`
      : `Ya puedes publicar obras, escribir en el chat, enviar presupuestos y pagar con <b>${esc(r.email)}</b>.`,
      `<a class="btn btn-primary" href="./">Ir al mapa</a><a class="btn btn-ghost" href="dashboard.html">Mi panel</a>`);
  } catch (e) {
    if (e.status === 410) return expired(token);
    invalid(e.status === 409 ? esc(e.message) : "El enlace no es válido o ya se ha usado.");
  }
}

function expired(token) {
  show("⏰", "El enlace ha caducado", "Los enlaces funcionan 24 horas. Te enviamos uno nuevo al mismo correo.",
    `<button class="btn btn-primary" type="button" id="resendBtn">Enviar un enlace nuevo</button>`);
  const btn = $("#resendBtn");
  btn.addEventListener("click", () => busy(btn, async () => {
    try {
      const r = await api.post("/auth/verify-email/resend", { token });
      toast(`${r.message || "Enlace enviado."} Revisa también el spam.`, "success");
      btn.textContent = "Enlace enviado";
    } catch (err) { toastError(err); }
  }));
}

function invalid(msg) {
  show("⚠️", "Enlace no válido", `${msg} Si ya confirmaste tu email, no tienes que hacer nada más. Si no, entra en ` +
    "ObraMap y pulsa «Reenviar» en el aviso de arriba.", `<a class="btn btn-ghost" href="./">Ir al mapa</a>`);
}
