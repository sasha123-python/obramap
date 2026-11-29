// «Mi cuenta» box in dashboard.html: email notifications, download my data (JSON), close all sessions,
// delete the account. One module for the RGPD self-service controls.
import { API_BASE, api } from "./api.js";
import { getUser, loadMe } from "./auth.js";
import { $, busy, closeModal, esc, openModal, toast, toastError } from "./ui.js";

export function accountHtml(u) {
  return `<h2 class="h2" id="cuenta">Mi cuenta</h2>
  <div class="panel account-box">
    <div class="muted">${esc(u.email)} · ${u.has_password ? "email y contraseña" : ""}${u.has_password && u.has_google ? " · " : ""}${u.has_google ? "Google" : ""}</div>
    <h3 class="h3">Avisos por correo</h3>
    <label class="ck-row"><input type="checkbox" data-notify="notify_messages"${u.notify_messages ? " checked" : ""}>
      <span><b>Mensajes y presupuestos nuevos</b><br><span class="hint">Como máximo un correo cada 15 minutos por conversación.</span></span></label>
    <label class="ck-row"><input type="checkbox" data-notify="notify_reminders"${u.notify_reminders ? " checked" : ""}>
      <span><b>Recordatorios</b><br><span class="hint">Presupuestos sin respuesta y obras pendientes de confirmar.</span></span></label>
    <p class="hint">Los avisos de pagos y disputas se envían siempre: forman parte del pago protegido.</p>
    <h3 class="h3">Privacidad y seguridad</h3>
    <div class="row account-actions">
      <button class="btn btn-ghost" type="button" data-acc="export">⬇ Descargar mis datos</button>
      <button class="btn btn-ghost" type="button" data-acc="logout-all">⎋ Cerrar todas las sesiones</button>
      <button class="btn btn-danger" type="button" data-acc="delete">Eliminar mi cuenta</button>
    </div>
  </div>`;
}

export function bindAccount(box) {
  box.addEventListener("change", async (e) => {
    const cb = e.target.closest("[data-notify]");
    if (!cb) return;
    try {
      await api.patch("/auth/me", { [cb.dataset.notify]: cb.checked });
      toast(cb.checked ? "Avisos activados" : "Avisos desactivados", "success");
    } catch (err) { cb.checked = !cb.checked; toastError(err); }
  });
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-acc]");
    if (!b) return;
    if (b.dataset.acc === "export") busy(b, downloadData);
    if (b.dataset.acc === "logout-all") busy(b, logoutAll);
    if (b.dataset.acc === "delete") openDelete();
  });
}

async function downloadData() {
  // plain fetch: the answer is a file, not JSON for api.js
  const res = await fetch(`${API_BASE}/account/export`, { credentials: "same-origin" }).catch(() => null);
  if (!res || !res.ok) {
    const msg = (await res?.json().catch(() => null))?.detail;
    return toast(typeof msg === "string" ? msg : "No se pudo descargar. Inténtalo más tarde.", "error");
  }
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: `obramap-mis-datos-${new Date().toISOString().slice(0, 10)}.json` });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("Datos descargados", "success");
}

async function logoutAll() {
  if (!confirm("Se cerrará la sesión en todos tus dispositivos, también en este. ¿Continuar?")) return;
  try {
    await api.post("/auth/logout-all");
    await loadMe();
    toast("Has cerrado todas las sesiones", "success");
  } catch (e) { toastError(e); }
}

function openDelete() {
  const u = getUser();
  if (!$("#deleteOverlay")) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="deleteOverlay" role="dialog" aria-modal="true" aria-labelledby="delTitle">
      <form class="modal" id="deleteForm" novalidate>
        <div class="modal-title" id="delTitle">Eliminar <span>cuenta</span></div>
        <p class="muted">Se borrarán tu perfil, tus fotos, tus anuncios abiertos y el texto de tus mensajes. Los registros de
          pagos se conservan sin tus datos de contacto por obligación legal. No se puede deshacer.</p>
        <div class="fg" data-del="password"><label class="fl" for="delPass">Tu contraseña</label>
          <input class="fi" type="password" id="delPass" autocomplete="current-password"></div>
        <div class="fg" data-del="word"><label class="fl" for="delWord">Escribe ELIMINAR para confirmar</label>
          <input class="fi" id="delWord" autocomplete="off" placeholder="ELIMINAR"></div>
        <div class="mf"><button class="btn btn-ghost" type="button" data-close>Cancelar</button>
          <button class="btn btn-danger" type="submit">Eliminar definitivamente</button></div>
      </form>
    </div>`);
    $("#deleteForm").addEventListener("submit", (e) => {
      e.preventDefault();
      busy(e.submitter, async () => {
        try {
          await api.post("/account/delete", getUser()?.has_password
            ? { password: $("#delPass").value } : { confirm: $("#delWord").value.trim() });
          closeModal("deleteOverlay");
          toast("Tu cuenta se ha eliminado", "success");
          setTimeout(() => location.replace("/"), 1200);
        } catch (err) { toastError(err); }
      });
    });
  }
  $("#deleteOverlay [data-del=password]").hidden = !u?.has_password;
  $("#deleteOverlay [data-del=word]").hidden = !!u?.has_password;
  $("#delPass").value = $("#delWord").value = "";
  openModal("deleteOverlay");
}
