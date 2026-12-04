// verificar.html: the link from «Confirma tu email» / «Confirma tu nuevo email». The token is POSTed (never
// consumed by a GET, so mail scanners that prefetch links cannot burn it) and removed from the address bar.
import { api } from "./api.js";
import { loadMe } from "./auth.js";
import { t, tOk } from "./i18n.js";
import { $, busy, esc, toast, toastError } from "./ui.js";

// title / text are already escaped (dictionary text + esc() for the email)
function show(icon, title, text, actions = "") {
  $("#verifyBox").innerHTML = `<div class="empty-icon">${icon}</div><h1 class="h2">${title}</h1>
    <p class="muted">${text}</p><div class="row">${actions}</div>`;
}
const toMap = (cls = "btn-ghost") => `<a class="btn ${cls}" href="./">${esc(t("common.go_map"))}</a>`;

export async function initVerifyPage() {
  const token = new URLSearchParams(location.search).get("token") || "";
  history.replaceState(null, "", location.pathname); // no token in history, screenshots or the Referer
  if (!token) return invalid(esc(t("verify.no_token")));
  try {
    const r = await api.post("/auth/verify-email", { token });
    await loadMe(); // the banner disappears, chat/publish unlock in this tab
    const email = `<b>${esc(r.email)}</b>`;
    show("✅", esc(t("verify.ok_title")), r.purpose === "change"
      ? esc(t("verify.ok_change", { email: "%E%" })).replace("%E%", email)
      : esc(t("verify.ok_new", { email: "%E%" })).replace("%E%", email),
      toMap("btn-primary") + `<a class="btn btn-ghost" href="dashboard.html">${esc(t("nav.dashboard"))}</a>`);
  } catch (e) {
    if (e.status === 410) return expired(token);
    invalid(esc(e.status === 409 ? e.message : t("errors.link_invalid")));
  }
}

function expired(token) {
  show("⏰", esc(t("verify.expired_title")), esc(t("verify.expired_text")),
    `<button class="btn btn-primary" type="button" id="resendBtn">${esc(t("verify.send_new"))}</button>`);
  const btn = $("#resendBtn");
  btn.addEventListener("click", () => busy(btn, async () => {
    try {
      const r = await api.post("/auth/verify-email/resend", { token });
      toast(`${tOk(r) || t("verify.link_sent")} ${t("verify.check_spam")}`, "success");
      btn.textContent = t("verify.link_sent");
    } catch (err) { toastError(err); }
  }));
}

function invalid(msg) {
  show("⚠️", esc(t("verify.invalid_title")), `${msg} ${esc(t("verify.invalid_text"))}`, toMap());
}
