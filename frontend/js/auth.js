// Session state, auth modal (injected once on every page), Google popup, topbar actions.
import { API_BASE, api } from "./api.js";
import { bindLangSwitcher, getLang, langSwitcherHtml, setLang, t, tOk } from "./i18n.js";
import { $, $$, busy, closeModal, esc, icon, initials, openModal, reasonLabel, toast, toastError } from "./ui.js";

let user = null;
let pollTimer = null;
let pollStopAt = 0;
let pollState = null;
const listeners = new Set();

export const getUser = () => user;
export const onAuthChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };

function stopVerifyPoll() {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  pollState = null;
}

async function runVerifyPoll() {
  if (!pollState || user || Date.now() > pollStopAt) return stopVerifyPoll();
  const { pendingToken, remember } = pollState;
  try {
    const r = await api.post("/auth/register/poll", { pending_token: pendingToken, remember });
    if (r?.status === "authenticated" && r.user) {
      stopVerifyPoll();
      finish(r.user, t("auth.welcome", { name: r.user.name }));
      return;
    }
  } catch { /* ignore transient network errors and keep polling */ }
  if (pollState && !user && Date.now() <= pollStopAt) {
    pollTimer = setTimeout(runVerifyPoll, 2500);
  } else {
    stopVerifyPoll();
  }
}

function startVerifyPoll(pendingToken, remember) {
  stopVerifyPoll();
  if (!pendingToken) return;
  pollState = { pendingToken, remember };
  pollStopAt = Date.now() + 10 * 60 * 1000;
  pollTimer = setTimeout(runVerifyPoll, 2500);
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && pollState && !user) {
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
    runVerifyPoll();
  }
});

function setUser(u) {
  user = u;
  if (u) stopVerifyPoll();
  renderTopbar();
  renderVerifyBanner();
  renderWarningBanner();
  listeners.forEach(fn => fn(user));
}

// ── «Advertencia X de 3»: shown on every page while the user has active warnings ──
function renderWarningBanner() {
  let el = $("#warningBanner");
  const w = user?.warnings_count > 0 && user.active_warnings?.[0];
  if (!w) { el?.remove(); return; }
  if (!el) {
    el = document.createElement("div");
    el.id = "warningBanner";
    el.className = "warn-banner";
    el.setAttribute("role", "alert");
    ($("#verifyBanner") || $(".topbar") || document.body.firstElementChild)?.after(el);
  }
  el.innerHTML = `<span>⚠️ <b>${esc(t("auth.warning_title", { n: user.warnings_count, reason: reasonLabel(w.reason) }))}</b> ${esc(w.comment)}
    <small class="muted">${esc(t("auth.warning_hint"))}</small></span>`;
}

// ── «Confirma tu email»: shown on every page until the address is confirmed (the server enforces it anyway) ──
function renderVerifyBanner() {
  let el = $("#verifyBanner");
  const pending = user && (!user.email_verified || user.pending_email);
  if (!pending) { el?.remove(); return; }
  if (!el) {
    el = document.createElement("div");
    el.id = "verifyBanner";
    el.className = "verify-banner";
    el.setAttribute("role", "status");
    ($(".topbar") || document.body.firstElementChild)?.after(el);
    el.addEventListener("click", (e) => {
      const b = e.target.closest("[data-resend]");
      if (b) busy(b, resendVerification);
    });
  }
  const to = user.pending_email || user.email;
  const mail = (key) => esc(t(key, { email: "%E%" })).replace("%E%", `<b>${esc(to)}</b>`);
  el.innerHTML = `<span>✉️ <b>${esc(t("auth.verify_title"))}</b> ${mail(user.email_verified ? "auth.verify_change" : "auth.verify_new")}</span>
    <button class="btn btn-ghost btn-sm" type="button" data-resend>${esc(t("auth.resend"))}</button>`;
}

export async function resendVerification() {
  try {
    const r = await api.post("/auth/verify-email/resend");
    toast(`${tOk(r) || t("verify.link_sent")} ${t("verify.check_spam")}`, "success");
  } catch (e) { toastError(e); }
}

export async function loadMe() {
  try {
    const u = await api.get("/auth/session");
    let hasLocal = false;
    try { hasLocal = !!localStorage.getItem("obramap_lang"); } catch { /* ignore */ }
    if (!hasLocal && u?.lang && u.lang !== getLang()) {
      await setLang(u.lang, { persistProfile: false, reload: false });
    }
    setUser(u);
  } catch { setUser(null); }
  return user;
}

export async function logout() {
  await api.post("/auth/logout").catch(() => {});
  setUser(null);
  toast(t("auth.logged_out"));
}

/** Resolves with the user once logged in (opens the modal if needed). */
const waiters = [];
export function requireAuth(tab = "login") {
  if (user) return Promise.resolve(user);
  openAuth(tab);
  return new Promise(res => waiters.push(res));
}

export function openAuth(tab = "login") {
  ensureModal();
  switchTab(tab);
  openModal("authOverlay");
  syncGoogleButtons();
}

// Google needs an OAuth client (and a real domain): ask the server once; if it is off, say so instead of a dead popup
let googleOn;
function syncGoogleButtons() {
  googleOn ??= api.get("/config").then(c => c.google_login !== false).catch(() => true);
  googleOn.then(on => {
    for (const b of $$("#authOverlay [data-google]")) b.disabled = !on;
    for (const n of $$("#authOverlay .google-off")) n.hidden = on;
  });
}

function finish(u, msg) {
  closeModal("authOverlay");
  setUser(u);
  toast(msg, "success");
  waiters.splice(0).forEach(res => res(u));
}

// ── Google (popup + postMessage from our own origin only) ──
function loginWithGoogle(btn) {
  // sign-up tab: a new account needs the terms checkbox; login tab: only «Recordarme» (no new accounts)
  const reg = !!btn.closest("#tReg");
  if (reg && !$("#rTerms").checked) {
    $("#rTerms").focus();
    return toast(t("auth.need_terms"), "error");
  }
  const qs = new URLSearchParams({
    role: $("#rRole")?.value || "client",
    terms: reg ? "1" : "0",
    newsletter: reg && $("#rNews").checked ? "1" : "0",
    remember: $(reg ? "#rRemember" : "#lRemember").checked ? "1" : "0",
  });
  const w = 480, h = 600;
  const popup = window.open(`${API_BASE}/auth/google/login?${qs}`, "google",
    `width=${w},height=${h},left=${(screen.width - w) / 2},top=${(screen.height - h) / 2}`);
  if (!popup) toast(t("auth.allow_popups"), "error");
}
window.addEventListener("message", async (e) => {
  if (e.origin !== location.origin || e.data?.type !== "obramap:google") return;
  if (!e.data.ok) return toast(e.data.code ? t(`errors.${e.data.code}`) : t("auth.google_error"), "error");
  const u = await api.get("/auth/me").catch(() => null);
  if (u) finish(u, t(e.data.isNew ? "auth.welcome" : "auth.welcome_back", { name: u.name }));
});

// ── Modal markup (single source) ──
const GOOGLE_SVG = `<svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>`;

function ensureModal() {
  if ($("#authOverlay")) return;
  document.body.insertAdjacentHTML("beforeend", `
  <div class="overlay" id="authOverlay" role="dialog" aria-modal="true" aria-label="${esc(t("auth.dialog"))}">
    <div class="modal">
      <div class="tabs" role="tablist">
        <button class="tab active" data-tab="login" role="tab">${esc(t("auth.login_tab"))}</button>
        <button class="tab" data-tab="register" role="tab">${esc(t("auth.reg_tab"))}</button>
      </div>
      <form class="tab-pane active" id="tLogin" novalidate>
        <div class="fg"><label class="fl" for="lEmail">${esc(t("auth.email"))}</label><input class="fi" type="email" id="lEmail" autocomplete="email" placeholder="${esc(t("auth.email_ph"))}" required></div>
        <div class="fg"><label class="fl" for="lPass">${esc(t("auth.password"))}</label><input class="fi" type="password" id="lPass" autocomplete="current-password" placeholder="••••••••" required></div>
        <div class="auth-meta">
          <label class="consent-row"><input type="checkbox" id="lRemember"><span>${esc(t("auth.remember"))}</span></label>
          <button type="button" class="link-btn" data-tab="forgot">${esc(t("auth.forgot"))}</button>
        </div>
        <div class="mf"><button type="button" class="btn btn-ghost" data-close>${esc(t("common.cancel"))}</button><button class="btn btn-primary" type="submit">${esc(t("auth.submit_login"))}</button></div>
        <div class="auth-divider"><hr><span>${esc(t("auth.or_continue"))}</span><hr></div>
        <button type="button" class="google-btn" data-google>${GOOGLE_SVG} ${esc(t("auth.google_login"))}</button>
        <p class="hint google-off" hidden>${esc(t("auth.google_off_login"))}</p>
      </form>
      <form class="tab-pane" id="tForgot" novalidate>
        <p class="muted">${esc(t("auth.forgot_text"))}</p>
        <div class="fg"><label class="fl" for="fEmail">${esc(t("auth.email"))}</label><input class="fi" type="email" id="fEmail" autocomplete="email" placeholder="${esc(t("auth.email_ph"))}" required></div>
        <div class="mf"><button type="button" class="btn btn-ghost" data-tab="login">${esc(t("common.back"))}</button><button class="btn btn-primary" type="submit">${esc(t("auth.send_link"))}</button></div>
      </form>
      <form class="tab-pane" id="tReg" novalidate>
        <div class="fg"><label class="fl" for="rName">${esc(t("auth.name"))}</label><input class="fi" id="rName" autocomplete="name" placeholder="${esc(t("auth.name_ph"))}" required></div>
        <div class="fg"><label class="fl" for="rEmail">${esc(t("auth.email"))}</label><input class="fi" type="email" id="rEmail" autocomplete="email" placeholder="${esc(t("auth.email_ph"))}" required></div>
        <div class="fg"><label class="fl" for="rPass">${esc(t("auth.password"))}</label><input class="fi" type="password" id="rPass" autocomplete="new-password" placeholder="${esc(t("auth.password_ph"))}" minlength="8" required></div>
        <div class="fg"><label class="fl" for="rRole">${esc(t("auth.role"))}</label>
          <select class="fi" id="rRole">
            <option value="client">${esc(t("auth.role_client"))}</option>
            <option value="contractor">${esc(t("auth.role_contractor"))}</option>
          </select></div>
        <label class="consent-row"><input type="checkbox" id="rTerms" required><span>${t("auth.accept_terms_html")}</span></label>
        <label class="consent-row"><input type="checkbox" id="rNews"><span>${esc(t("auth.newsletter"))}</span></label>
        <label class="consent-row"><input type="checkbox" id="rRemember"><span>${esc(t("auth.remember"))}</span></label>
        <div class="mf"><button type="button" class="btn btn-ghost" data-close>${esc(t("common.cancel"))}</button><button class="btn btn-primary" type="submit">${esc(t("auth.submit_reg"))}</button></div>
        <div class="auth-divider"><hr><span>${esc(t("auth.or_continue"))}</span><hr></div>
        <button type="button" class="google-btn" data-google>${GOOGLE_SVG} ${esc(t("auth.google_reg"))}</button>
        <p class="hint google-off" hidden>${esc(t("auth.google_off_reg"))}</p>
      </form>
      <div class="tab-pane" id="tVerifyWait" aria-live="polite">
        <div class="verify-box">
          <div class="spin"></div>
          <h3 class="h3">${esc(t("auth.verify_wait_title"))}</h3>
          <p class="muted" id="verifyWaitText"></p>
          <p class="hint">${esc(t("verify.check_spam"))}</p>
        </div>
        <div class="mf">
          <button type="button" class="btn btn-ghost" data-close>${esc(t("common.close"))}</button>
          <button type="button" class="btn btn-primary" data-tab="login">${esc(t("auth.submit_login"))}</button>
        </div>
      </div>
    </div>
  </div>`);

  const ov = $("#authOverlay");
  ov.addEventListener("click", (e) => {
    const t = e.target.closest("[data-tab]");
    if (t) switchTab(t.dataset.tab);
    const g = e.target.closest("[data-google]");
    if (g) loginWithGoogle(g);
  });
  $("#tLogin").addEventListener("submit", (e) => {
    e.preventDefault();
    busy(e.submitter, async () => {
      try {
        const u = await api.post("/auth/login", { email: $("#lEmail").value, password: $("#lPass").value,
                                                  remember: $("#lRemember").checked });
        $("#lPass").value = "";
        finish(u, t("auth.hello", { name: u.name }));
      } catch (err) { toastError(err); }
    });
  });
  $("#tForgot").addEventListener("submit", (e) => {
    e.preventDefault();
    const email = $("#fEmail").value.trim();
    if (!email) { $("#fEmail").focus(); return toast(t("auth.need_email"), "error"); }
    busy(e.submitter, async () => {
      try {
        const r = await api.post("/auth/password-reset/request", { email });
        toast(tOk(r) || t("auth.check_mail"), "success");
        switchTab("login");
      } catch (err) { toastError(err); }
    });
  });
  $("#tReg").addEventListener("submit", (e) => {
    e.preventDefault();
    if (!$("#rTerms").checked) {
      $("#rTerms").focus();
      return toast(t("auth.need_terms"), "error");
    }
    busy(e.submitter, async () => {
      try {
        const email = $("#rEmail").value.trim();
        const remember = $("#rRemember").checked;
        const r = await api.post("/auth/register", {
          name: $("#rName").value, email,
          password: $("#rPass").value, role: $("#rRole").value,
          accept_terms: $("#rTerms").checked, newsletter: $("#rNews").checked, remember,
          lang: getLang(),
        });
        $("#rPass").value = "";
        $("#verifyWaitText").innerHTML = esc(t("auth.verify_wait_text", { email: "%E%" }))
          .replace("%E%", `<b>${esc(email)}</b>`);
        switchTab("verifyWait");
        startVerifyPoll(r?.pending_token, remember);
      } catch (err) { toastError(err); }
    });
  });
}

function switchTab(tab) {
  const ov = $("#authOverlay");
  ov.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.tab === tab));
  $("#tLogin").classList.toggle("active", tab === "login");
  $("#tReg").classList.toggle("active", tab === "register");
  $("#tForgot").classList.toggle("active", tab === "forgot");
  $("#tVerifyWait").classList.toggle("active", tab === "verifyWait");
  if (tab === "forgot" && !$("#fEmail").value && $("#lEmail").value) $("#fEmail").value = $("#lEmail").value;
  if (tab === "login") $("#lEmail").focus();
  else if (tab === "forgot") $("#fEmail").focus();
  else if (tab === "register") $("#rName").focus();
}

// ── Topbar ──
function renderTopbar() {
  const box = $("#topbarActions");
  if (!box) return;
  if (!user) {
    box.innerHTML = `${langSwitcherHtml()}
      <button class="btn btn-primary" data-act="login">${esc(t("nav.login"))}</button>
      <button class="btn btn-ghost" data-act="post" data-post-btn title="${esc(t("nav.post_job"))}">+<span class="lbl"> ${esc(t("nav.post_job").replace(/^\+\s*/, ""))}</span></button>`;
    bindLangSwitcher(box);
    return;
  }
  const isPro = user.role === "contractor";
  box.innerHTML = `
    ${isPro ? `<a class="btn btn-ghost" href="contractor.html?id=${user.id}" data-nav-profile title="${esc(t("nav.profile"))}">${icon("profesionales", 20)}<span class="lbl"> ${esc(t("nav.profile"))}</span></a>`
            : `<button class="btn btn-ghost" data-act="post" data-post-btn title="${esc(t("nav.post_job"))}">+<span class="lbl"> ${esc(t("nav.post_job").replace(/^\+\s*/, ""))}</span></button>`}
    <a class="btn btn-ghost" href="dashboard.html" data-nav-dashboard title="${esc(t("nav.dashboard"))}">${icon("mi-panel", 20)}<span class="lbl"> ${esc(t("nav.dashboard"))}</span></a>
    <a class="btn btn-ghost" href="dashboard.html#favoritos" data-nav-favorites title="${esc(t("nav.favorites"))}">★<span class="lbl"> ${esc(t("nav.favorites"))}</span></a>
    ${user.is_admin ? `<a class="btn btn-ghost msg-btn" href="admin.html" data-nav-admin title="${esc(t("nav.admin"))}">${icon("admin", 20)}<span class="lbl"> ${esc(t("nav.admin"))}</span><span class="count-badge" id="adminBadge" hidden></span></a>` : ""}
    <a class="btn btn-ghost msg-btn" href="messages.html" data-nav-messages title="${esc(t("nav.messages"))}" aria-label="${esc(t("nav.messages"))}">${icon("mensajes", 20)}<span class="lbl"> ${esc(t("nav.messages"))}</span><span class="count-badge" id="msgBadge" hidden></span></a>
    ${langSwitcherHtml()}
    <button class="btn btn-ghost btn-sm" data-act="tour" title="${esc(t("nav.tour_help"))}" aria-label="${esc(t("nav.tour_help"))}">?</button>
    <span class="user-badge" title="${esc(user.email)}"><span class="avatar">${esc(initials(user.name))}</span><span class="uname">${esc(user.name)}</span></span>
    <button class="btn btn-ghost btn-sm" data-act="logout" title="${esc(t("nav.logout"))}" aria-label="${esc(t("nav.logout"))}">⎋</button>`;
  bindLangSwitcher(box);
  if (user.is_admin) refreshAdminBadge();
}

/** Open disputes next to «Admin»: one request per page load / login (admin.js calls it after a decision). */
export function refreshAdminBadge() {
  api.get("/admin/summary").then(({ open }) => {
    const b = $("#adminBadge");
    if (b) { b.textContent = open > 99 ? "99+" : String(open); b.hidden = !open; }
  }).catch(() => {});
}

document.addEventListener("click", (e) => {
  const a = e.target.closest("#topbarActions [data-act]");
  if (!a) return;
  if (a.dataset.act === "login") openAuth("login");
  if (a.dataset.act === "logout") logout();
  if (a.dataset.act === "tour") {
    const p = document.body.dataset.page;
    if (p === "index" || p === "admin") {
      import("./tour.js").then(m => m.startTour());
    } else {
      location.assign("./?tour=1");
    }
  }
  if (a.dataset.act === "post") {
    if (!$("#postOverlay")) return void location.assign("./?post=1");
    document.dispatchEvent(new CustomEvent("obramap:post"));
  }
});

// Messenger (WebSocket, unread badge, "Escribir al…" buttons) on every page that uses auth.
import("./inbox.js");
