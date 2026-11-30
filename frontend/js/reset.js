// restablecer.html: «¿Olvidaste tu contraseña?» link target. Removes the token from the URL immediately
// (no Referer / history leak), asks for the new password, and POSTs to /api/auth/password-reset/confirm.
import { api } from "./api.js";
import { loadMe, openAuth } from "./auth.js";
import { $, busy, toast, toastError } from "./ui.js";

function show(icon, title, text, actions = "") {
  $("#resetBox").innerHTML = `<div class="empty-icon">${icon}</div><h1 class="h2">${title}</h1>
    <p class="muted">${text}</p><div class="row">${actions}</div>`;
}

export async function initResetPage() {
  const token = new URLSearchParams(location.search).get("token") || "";
  history.replaceState(null, "", location.pathname);
  await loadMe();
  if (!token) {
    return show("⚠️", "Enlace no válido",
      "Falta el enlace de recuperación. Puedes pedir uno nuevo desde «Iniciar sesión».",
      `<button class="btn btn-primary" type="button" id="askNewBtn">Pedir un enlace nuevo</button>
       <a class="btn btn-ghost" href="./">Ir al mapa</a>`);
  }
  $("#resetBox").innerHTML = `
    <h1 class="h2">Elige una nueva contraseña</h1>
    <p class="muted">Al guardarla se cerrarán todas tus sesiones abiertas en otros dispositivos.</p>
    <form id="resetForm" novalidate>
      <div class="fg"><label class="fl" for="rpNew">Nueva contraseña</label>
        <input class="fi" type="password" id="rpNew" autocomplete="new-password" placeholder="Mínimo 8 caracteres" minlength="8" required></div>
      <div class="fg"><label class="fl" for="rpConf">Repite la contraseña</label>
        <input class="fi" type="password" id="rpConf" autocomplete="new-password" placeholder="Repite la contraseña" minlength="8" required></div>
      <div class="mf"><a class="btn btn-ghost" href="./">Cancelar</a>
        <button class="btn btn-primary" type="submit">Guardar contraseña</button></div>
    </form>`;
  $("#rpNew").focus();
  $("#resetForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const p1 = $("#rpNew").value, p2 = $("#rpConf").value;
    if (p1.length < 8) { $("#rpNew").focus(); return toast("La contraseña debe tener al menos 8 caracteres", "error"); }
    if (p1 !== p2) { $("#rpConf").focus(); return toast("Las contraseñas no coinciden", "error"); }
    busy(e.submitter, async () => {
      try {
        await api.post("/auth/password-reset/confirm", { token, new_password: p1 });
        await loadMe();
        show("✅", "Contraseña actualizada",
          "Ya puedes iniciar sesión con tu nueva contraseña.",
          `<button class="btn btn-primary" type="button" id="loginNowBtn">Iniciar sesión</button>
           <a class="btn btn-ghost" href="./">Ir al mapa</a>`);
        $("#loginNowBtn")?.addEventListener("click", () => openAuth("login"));
      } catch (err) {
        if (err.status === 410 || err.status === 400) {
          show(err.status === 410 ? "⏰" : "⚠️",
            err.status === 410 ? "El enlace ha caducado" : "Enlace no válido",
            err.status === 410
              ? "Los enlaces para restablecer la contraseña caducan en 1 hora. Puedes pedir otro ahora."
              : "Este enlace no es válido o ya se ha usado.",
            `<button class="btn btn-primary" type="button" id="askNewBtn">Pedir un enlace nuevo</button>
             <a class="btn btn-ghost" href="./">Ir al mapa</a>`);
          $("#askNewBtn")?.addEventListener("click", () => openAuth("forgot"));
        } else {
          toastError(err);
        }
      }
    });
  });
  $("#resetBox").addEventListener("click", (e) => {
    if (e.target.closest("#askNewBtn")) openAuth("forgot");
  });
}
