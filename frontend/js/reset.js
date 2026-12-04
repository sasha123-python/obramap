// restablecer.html: «¿Olvidaste tu contraseña?» link target. Removes the token from the URL immediately
// (no Referer / history leak), asks for the new password, and POSTs to /api/auth/password-reset/confirm.
import { api } from "./api.js";
import { loadMe, openAuth } from "./auth.js";
import { t } from "./i18n.js";
import { $, busy, esc, toast, toastError } from "./ui.js";

function show(icon, title, text, actions = "") {
  $("#resetBox").innerHTML = `<div class="empty-icon">${icon}</div><h1 class="h2">${esc(title)}</h1>
    <p class="muted">${esc(text)}</p><div class="row">${actions}</div>`;
}
const askNew = () => `<button class="btn btn-primary" type="button" id="askNewBtn">${esc(t("reset.ask_new"))}</button>
  <a class="btn btn-ghost" href="./">${esc(t("common.go_map"))}</a>`;

export async function initResetPage() {
  const token = new URLSearchParams(location.search).get("token") || "";
  history.replaceState(null, "", location.pathname);
  await loadMe();
  if (!token) return show("⚠️", t("verify.invalid_title"), t("reset.no_token"), askNew());
  $("#resetBox").innerHTML = `
    <h1 class="h2">${esc(t("reset.title"))}</h1>
    <p class="muted">${esc(t("reset.sub"))}</p>
    <form id="resetForm" novalidate>
      <div class="fg"><label class="fl" for="rpNew">${esc(t("reset.new"))}</label>
        <input class="fi" type="password" id="rpNew" autocomplete="new-password" placeholder="${esc(t("auth.password_ph"))}" minlength="8" required></div>
      <div class="fg"><label class="fl" for="rpConf">${esc(t("reset.repeat"))}</label>
        <input class="fi" type="password" id="rpConf" autocomplete="new-password" placeholder="${esc(t("reset.repeat"))}" minlength="8" required></div>
      <div class="mf"><a class="btn btn-ghost" href="./">${esc(t("common.cancel"))}</a>
        <button class="btn btn-primary" type="submit">${esc(t("reset.save"))}</button></div>
    </form>`;
  $("#rpNew").focus();
  $("#resetForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const p1 = $("#rpNew").value, p2 = $("#rpConf").value;
    if (p1.length < 8) { $("#rpNew").focus(); return toast(t("auth.password_short"), "error"); }
    if (p1 !== p2) { $("#rpConf").focus(); return toast(t("reset.mismatch"), "error"); }
    busy(e.submitter, async () => {
      try {
        await api.post("/auth/password-reset/confirm", { token, new_password: p1 });
        await loadMe();
        show("✅", t("reset.done_title"), t("ok.password_updated"),
          `<button class="btn btn-primary" type="button" id="loginNowBtn">${esc(t("nav.login"))}</button>
           <a class="btn btn-ghost" href="./">${esc(t("common.go_map"))}</a>`);
        $("#loginNowBtn")?.addEventListener("click", () => openAuth("login"));
      } catch (err) {
        if (err.status === 410 || err.status === 400) {
          show(err.status === 410 ? "⏰" : "⚠️",
            t(err.status === 410 ? "verify.expired_title" : "verify.invalid_title"),
            t(err.status === 410 ? "reset.expired_text" : "errors.link_invalid"), askNew());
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
