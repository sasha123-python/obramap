// «Mi cuenta» box in dashboard.html: email notifications, download my data (JSON), close all sessions,
// delete the account. One module for the RGPD self-service controls.
import { API_BASE, api } from "./api.js";
import { getUser, loadMe } from "./auth.js";
import { t } from "./i18n.js";
import { $, busy, closeModal, esc, openModal, toast, toastError } from "./ui.js";

export function accountHtml(u) {
  const how = [u.has_password && t("account.via_password"), u.has_google && "Google"].filter(Boolean).join(" · ");
  return `<h2 class="h2" id="cuenta">${esc(t("account.title"))}</h2>
  <div class="panel account-box">
    <div class="muted">${esc(u.email)} ${u.email_verified ? "✅" : `· <b>${esc(t("account.unconfirmed"))}</b>`} · ${esc(how)}</div>
    <h3 class="h3">${esc(t("auth.email"))}</h3>
    ${u.pending_email ? `<p class="hint">${esc(t("account.pending", { email: "%E%", current: u.email })).replace("%E%", `<b>${esc(u.pending_email)}</b>`)}</p>` : ""}
    <div class="row account-actions">
      <button class="btn btn-ghost" type="button" data-acc="email">✉️ ${esc(t("account.change_email"))}</button>
      ${u.pending_email ? `<button class="btn btn-ghost" type="button" data-acc="email-cancel">${esc(t("account.cancel_change"))}</button>` : ""}
    </div>
    <h3 class="h3">${esc(t("account.notifications"))}</h3>
    <label class="ck-row"><input type="checkbox" data-notify="notify_messages"${u.notify_messages ? " checked" : ""}>
      <span><b>${esc(t("account.notify_messages"))}</b><br><span class="hint">${esc(t("account.notify_messages_hint"))}</span></span></label>
    <label class="ck-row"><input type="checkbox" data-notify="notify_reminders"${u.notify_reminders ? " checked" : ""}>
      <span><b>${esc(t("account.notify_reminders"))}</b><br><span class="hint">${esc(t("account.notify_reminders_hint"))}</span></span></label>
    <p class="hint">${esc(t("account.security_always"))}</p>
    <h3 class="h3">${esc(t("account.privacy"))}</h3>
    <div class="row account-actions">
      <button class="btn btn-ghost" type="button" data-acc="export">⬇ ${esc(t("account.export"))}</button>
      <button class="btn btn-ghost" type="button" data-acc="logout-all">⎋ ${esc(t("account.logout_all"))}</button>
      <button class="btn btn-danger" type="button" data-acc="delete">${esc(t("account.delete"))}</button>
    </div>
  </div>`;
}

export function bindAccount(box) {
  box.addEventListener("change", async (e) => {
    const cb = e.target.closest("[data-notify]");
    if (!cb) return;
    try {
      await api.patch("/auth/me", { [cb.dataset.notify]: cb.checked });
      toast(t(cb.checked ? "account.notify_on" : "account.notify_off"), "success");
    } catch (err) { cb.checked = !cb.checked; toastError(err); }
  });
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-acc]");
    if (!b) return;
    if (b.dataset.acc === "export") busy(b, downloadData);
    if (b.dataset.acc === "logout-all") busy(b, logoutAll);
    if (b.dataset.acc === "delete") openDelete();
    if (b.dataset.acc === "email") openEmailChange();
    if (b.dataset.acc === "email-cancel") busy(b, cancelEmailChange);
  });
}

// re-render the box after a change (the dashboard owns the surrounding page)
async function rerender() {
  const u = await loadMe();
  const slot = $("#accountSlot");  // dashboard.js mounts the box here (listeners stay on the slot)
  if (u && slot) slot.innerHTML = accountHtml(u);
}

async function cancelEmailChange() {
  try {
    await api.del("/account/email");
    toast(t("account.change_cancelled"), "success");
    await rerender();
  } catch (e) { toastError(e); }
}

function openEmailChange() {
  const u = getUser();
  if (!$("#emailOverlay")) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="emailOverlay" role="dialog" aria-modal="true" aria-labelledby="emTitle">
      <form class="modal" id="emailForm" novalidate>
        <div class="modal-title" id="emTitle">${t("account.change_email_html")}</div>
        <p class="muted">${esc(t("account.change_email_text"))}</p>
        <div class="fg"><label class="fl" for="emNew">${esc(t("account.new_email"))}</label>
          <input class="fi" type="email" id="emNew" autocomplete="email" required></div>
        <div class="fg" data-em="password"><label class="fl" for="emPass">${esc(t("account.your_password"))}</label>
          <input class="fi" type="password" id="emPass" autocomplete="current-password"></div>
        <div class="fg" data-em="word"><label class="fl" for="emWord">${esc(t("errors.confirm_word", { word: t("word.confirm") }))}</label>
          <input class="fi" id="emWord" autocomplete="off" placeholder="${esc(t("word.confirm"))}"></div>
        <div class="mf"><button class="btn btn-ghost" type="button" data-close>${esc(t("common.cancel"))}</button>
          <button class="btn btn-primary" type="submit">${esc(t("auth.send_link"))}</button></div>
      </form>
    </div>`);
    $("#emailForm").addEventListener("submit", (e) => {
      e.preventDefault();
      busy(e.submitter, async () => {
        try {
          const body = { email: $("#emNew").value.trim() };
          if (getUser()?.has_password) body.password = $("#emPass").value; else body.confirm = $("#emWord").value.trim();
          const r = await api.post("/account/email", body);
          closeModal("emailOverlay");
          toast(t("account.link_sent_to", { email: r.pending_email }), "success");
          await rerender();
        } catch (err) { toastError(err); }
      });
    });
  }
  $("#emailOverlay [data-em=password]").hidden = !u?.has_password;
  $("#emailOverlay [data-em=word]").hidden = !!u?.has_password;
  $("#emNew").value = $("#emPass").value = $("#emWord").value = "";
  openModal("emailOverlay");
}

async function downloadData() {
  // plain fetch: the answer is a file, not JSON for api.js
  const res = await fetch(`${API_BASE}/account/export`, { credentials: "same-origin" }).catch(() => null);
  if (!res || !res.ok) {
    const body = await res?.json().catch(() => null);
    return toast(body?.code ? t(`errors.${body.code}`, body.params) : t("account.export_failed"), "error");
  }
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: `obramap-mis-datos-${new Date().toISOString().slice(0, 10)}.json` });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast(t("account.exported"), "success");
}

async function logoutAll() {
  if (!confirm(t("account.logout_all_confirm"))) return;
  try {
    await api.post("/auth/logout-all");
    await loadMe();
    toast(t("account.logged_out_all"), "success");
  } catch (e) { toastError(e); }
}

function openDelete() {
  const u = getUser();
  if (!$("#deleteOverlay")) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="deleteOverlay" role="dialog" aria-modal="true" aria-labelledby="delTitle">
      <form class="modal" id="deleteForm" novalidate>
        <div class="modal-title" id="delTitle">${t("account.delete_html")}</div>
        <p class="muted">${esc(t("account.delete_text"))}</p>
        <div class="fg" data-del="password"><label class="fl" for="delPass">${esc(t("account.your_password"))}</label>
          <input class="fi" type="password" id="delPass" autocomplete="current-password"></div>
        <div class="fg" data-del="word"><label class="fl" for="delWord">${esc(t("errors.confirm_word", { word: t("word.delete") }))}</label>
          <input class="fi" id="delWord" autocomplete="off" placeholder="${esc(t("word.delete"))}"></div>
        <div class="mf"><button class="btn btn-ghost" type="button" data-close>${esc(t("common.cancel"))}</button>
          <button class="btn btn-danger" type="submit">${esc(t("account.delete_forever"))}</button></div>
      </form>
    </div>`);
    $("#deleteForm").addEventListener("submit", (e) => {
      e.preventDefault();
      busy(e.submitter, async () => {
        try {
          await api.post("/account/delete", getUser()?.has_password
            ? { password: $("#delPass").value } : { confirm: $("#delWord").value.trim() });
          closeModal("deleteOverlay");
          toast(t("account.deleted"), "success");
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
