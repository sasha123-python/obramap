// Shared UI helpers: toast, modals, formatting, categories, escaping, debounce.
import { api } from "./api.js";
import { initConsent } from "./consent.js";
import { bindLangSwitcher, fmtNum, getLocale, initI18n, langSwitcherHtml, t, tp } from "./i18n.js";
// The one category table: label + icon file in /assets/icons (64 px WebP, shown at 18–32 px)
export const CATEGORIES = {
  renovation: { label: "Reformas",     icon: "reformas" },
  electrical: { label: "Electricidad", icon: "electricidad" },
  plumbing:   { label: "Fontanería",   icon: "fontaneria" },
  painting:   { label: "Pintura",      icon: "pintura" },
  carpentry:  { label: "Carpintería",  icon: "carpinteria" },
  tiling:     { label: "Suelos",       icon: "suelos" },
  roofing:    { label: "Cubiertas",    icon: "cubiertas" },
  demolition: { label: "Demolición",   icon: "demolicion" },
  other:      { label: "Otros",        icon: "otros" },
};
export const cat = (k) => CATEGORIES[k] || CATEGORIES.other;

// ── Icons: decorative (alt="", the text is next to them), fixed size so nothing jumps while loading ──
const ICON_DIR = "/assets/icons/";
export const ICON_SRC = (name) => `${ICON_DIR}${name}.webp`;
export function icon(name, size = 18, cls = "") {
  return `<img class="ic${cls ? ` ${cls}` : ""}" src="${ICON_SRC(name)}" alt="" width="${size}" height="${size}" decoding="async">`;
}
/** Same as icon() as a DOM node (for pages that build elements, e.g. messages.js). */
export function iconNode(name, size = 18, cls = "") {
  const img = Object.assign(document.createElement("img"),
    { className: `ic${cls ? ` ${cls}` : ""}`, src: ICON_SRC(name), alt: "", width: size, height: size, decoding: "async" });
  return img;
}
export const catIcon = (k, size = 18) => icon(cat(k).icon, size);
export const catName = (k) => { const tr = t(`cat.${k}`); return tr && tr !== `cat.${k}` ? tr : cat(k).label; };
/** Icon + label, e.g. inside a tag or a filter pill. */
export const catLabel = (k, size = 18) => `${catIcon(k, size)}<span>${catName(k)}</span>`;

/** Horizontal pill strip (category filters): hidden scrollbar, fades + ‹ › only on the sides that have more,
 * mouse wheel scrolls sideways, ← → / Home / End move the focus between pills. No network, no re-render. */
export function initFilterScroll(strip) {
  const wrap = document.createElement("div");
  wrap.className = "filters-wrap";
  strip.before(wrap);
  const arrow = (dir) => {
    const b = Object.assign(document.createElement("button"), {
      type: "button", className: `filters-arrow ${dir}`, textContent: dir === "prev" ? "‹" : "›", tabIndex: -1 });
    b.setAttribute("aria-label", t(dir === "prev" ? "index.cats_prev" : "index.cats_next"));
    return b;
  };
  const prev = arrow("prev"), next = arrow("next");
  wrap.append(prev, strip, next);

  const sync = () => {
    const max = strip.scrollWidth - strip.clientWidth;
    wrap.classList.toggle("can-prev", strip.scrollLeft > 2);
    wrap.classList.toggle("can-next", strip.scrollLeft < max - 2);
  };
  const page = (sign) => strip.scrollBy({ left: sign * strip.clientWidth * 0.7, behavior: "smooth" });
  prev.addEventListener("click", () => page(-1));
  next.addEventListener("click", () => page(1));
  strip.addEventListener("scroll", sync, { passive: true });
  strip.addEventListener("wheel", (e) => {
    if (Math.abs(e.deltaY) <= Math.abs(e.deltaX) || strip.scrollWidth <= strip.clientWidth) return;
    e.preventDefault();
    strip.scrollLeft += e.deltaY;
  }, { passive: false });
  strip.addEventListener("keydown", (e) => {
    const pills = [...strip.querySelectorAll(".filter-btn")];
    const i = pills.indexOf(document.activeElement);
    if (i < 0) return;
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: pills.length - 1 }[e.key];
    if (to == null || !pills[to]) return;
    e.preventDefault();
    pills[to].focus({ preventScroll: true });
    revealPill(strip, pills[to], "auto");
  });
  strip.addEventListener("focusin", (e) => e.target.closest?.(".filter-btn") && revealPill(strip, e.target, "auto"));
  new ResizeObserver(sync).observe(strip);
  sync();
}

/** Scroll the strip just enough that `pill` is fully visible outside the fades (the active category). */
export function revealPill(strip, pill, behavior = "smooth") {
  const pad = 44; // fade + arrow
  const left = pill.offsetLeft - strip.offsetLeft, right = left + pill.offsetWidth;
  let to = null;
  if (left - pad < strip.scrollLeft) to = left - pad;
  else if (right + pad > strip.scrollLeft + strip.clientWidth) to = right + pad - strip.clientWidth;
  if (to != null) strip.scrollTo({ left: Math.max(0, to), behavior });
}

/** Counters in the current language: count("count.job_word", 5) → "5 obras" / "5 заказов" (CLDR plural forms). */
export const count = (key, n) => tp(key, n);

/** Job status label (status.<key>). */
export const statusLabel = (s) => t(`status.${s}`);

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => (s == null ? "" : String(s).replace(/[&<>"']/g, (c) => ESC[c]));

export const money = (cents, exact = false) => cents == null ? t("index.to_agree")
  : fmtNum(cents / 100, { style: "currency", currency: "EUR", ...(exact ? {} : { maximumFractionDigits: 0 }) });
export const toCents = (euros) => (euros === "" || euros == null ? null : Math.round(Number(euros) * 100));

export const fmtDate = (iso, opts = { day: "numeric", month: "short" }) =>
  new Date(iso).toLocaleDateString(getLocale(), opts);

export const stars = (r) => {
  const n = Math.round(r || 0);
  return `<span class="stars" aria-label="${esc(t("common.stars_of_5", { r: fmtNum(r || 0, { minimumFractionDigits: 1, maximumFractionDigits: 1 }) }))}">${"★".repeat(n)}${"☆".repeat(5 - n)}</span>`;
};

export const initials = (name) => (name || "?").trim().split(/\s+/).map(w => w[0]).slice(0, 2).join("").toUpperCase();

export function debounce(fn, ms = 300) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

/** Great-circle distance in km (client-side filtering, no network). */
export function haversineKm(a, b) {
  const R = 6371, rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad, dLng = (b.lng - a.lng) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

// ── Toast ──
let toastTimer;
export function toast(msg, type = "") {
  let el = $("#toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "toast";
    el.setAttribute("role", "status");
    document.body.append(el);
  }
  el.className = `toast ${type}`;
  el.textContent = msg;
  requestAnimationFrame(() => el.classList.add("show"));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
}
export const toastError = (e) => toast(e?.message || String(e), "error");

// ── Modals: any .overlay; closes on backdrop click, Esc, or [data-close] ──
export function openModal(id) {
  const el = document.getElementById(id);
  el.classList.add("open");
  el.querySelector("input:not([type=hidden]), textarea, select")?.focus();
}
export function closeModal(id) {
  document.getElementById(id)?.classList.remove("open");
}
/** A form the user has typed into (value ≠ the HTML default, or a picked photo). */
function formDirty(root) {
  if (root.querySelector(".photo-item")) return true;
  return $$("input, textarea, select", root).some((el) => {
    if (el.type === "file" || el.type === "hidden") return false;
    if (el.type === "checkbox" || el.type === "radio") return el.checked !== el.defaultChecked;
    if (el.tagName === "SELECT") return [...el.options].some(o => o.selected !== o.defaultSelected);
    return el.value !== el.defaultValue;
  });
}
const guardedDirty = () => $$(".overlay.open[data-dirty-guard]").some(formDirty);
/** User-initiated close (Cancelar, Esc, backdrop): overlays marked data-dirty-guard ask before losing input.
 *  closeModal() (after a successful submit) never asks. */
function userClose(ov) {
  if (ov.hasAttribute("data-dirty-guard") && formDirty(ov) && !confirm(t("common.discard_changes"))) return;
  ov.classList.remove("open");
}
document.addEventListener("click", (e) => {
  if (e.target.classList?.contains("overlay")) userClose(e.target);
  const c = e.target.closest?.("[data-close]");
  const ov = c?.closest(".overlay");
  if (ov) userClose(ov);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $$(".overlay.open").forEach(userClose);
});
window.addEventListener("beforeunload", (e) => { if (guardedDirty()) e.preventDefault(); });

/** Share a link: the system share sheet on phones, otherwise copy to the clipboard + toast. */
export async function shareLink({ title, url }) {
  if (navigator.share && matchMedia("(pointer: coarse)").matches) {
    try { return await navigator.share({ title, url }); }
    catch (e) { if (e?.name === "AbortError") return; } // closed by the user; other errors → copy
  }
  try {
    await navigator.clipboard.writeText(url);
    toast(t("share.copied"), "success");
  } catch {
    toast(url); // no clipboard permission: show the link so it can be copied by hand
  }
}

// ── Character counters under textareas: <textarea data-limit="job_description">; the limit comes from the
// backend (/api/config → limits, read from the pydantic schemas), so the two never drift apart.
let limitsP;
const limits = () => (limitsP ??= api.get("/config").then(c => c.limits || {}).catch(() => { limitsP = null; return {}; }));
function paintCounter(el) {
  const c = el.nextElementSibling;
  if (c?.classList.contains("char-count") && el.maxLength > 0) {
    c.textContent = `${fmtNum(el.value.length)}/${fmtNum(el.maxLength)}`;
    c.classList.toggle("full", el.value.length >= el.maxLength);
  }
}
export async function charCounters(root = document) {
  const els = $$("textarea[data-limit]", root);
  if (!els.length) return;
  const lim = await limits();
  for (const el of els) {
    if (lim[el.dataset.limit]) el.maxLength = lim[el.dataset.limit];
    if (!el.nextElementSibling?.classList.contains("char-count")) {
      el.insertAdjacentHTML("afterend", `<div class="char-count" aria-live="polite"></div>`);
    }
    paintCounter(el);
  }
}
document.addEventListener("input", (e) => { if (e.target.matches?.("textarea[data-limit]")) paintCounter(e.target); });
// forms built later (profile editor, edit job) or filled from code: the counter appears / refreshes on focus
document.addEventListener("focusin", (e) => { if (e.target.matches?.("textarea[data-limit]")) charCounters(e.target.parentElement); });
document.addEventListener("reset", (e) => setTimeout(() => $$("textarea[data-limit]", e.target).forEach(paintCounter)));

/** "↑" button for a long scrolling list / page; shows after one screen of scrolling. */
function initBackToTop(scroller) {
  const b = Object.assign(document.createElement("button"), { type: "button", className: "to-top", hidden: true, textContent: "↑" });
  b.setAttribute("aria-label", t("common.back_to_top"));
  b.title = t("common.back_to_top");
  scroller.after(b);
  scroller.addEventListener("scroll", () => { b.hidden = scroller.scrollTop < scroller.clientHeight; }, { passive: true });
  b.addEventListener("click", () => scroller.scrollTo({ top: 0, behavior: "smooth" }));
}

/** Run an async action while disabling the button (prevents double submits). */
export async function busy(btn, fn) {
  if (btn.disabled) return;
  btn.disabled = true;
  try { return await fn(); } finally { btn.disabled = false; }
}

/** Site-styled replacement for prompt(): resolves with the trimmed text, or null if cancelled (Cancelar, Esc,
 *  backdrop). One shared overlay, no inline handlers (CSP). `min`/`max` mirror the server-side validation. */
export function askText({ title, text = "", label = "", placeholder = "", min = 1, max = 2000,
                          confirmLabel = t("common.accept"), danger = false }) {
  let ov = $("#askOverlay");
  if (!ov) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="askOverlay" role="dialog" aria-modal="true" aria-labelledby="askTitle">
      <form class="modal modal-wide" id="askForm" novalidate>
        <div class="modal-title" id="askTitle"></div>
        <p class="muted" id="askText"></p>
        <div class="fg"><label class="fl" for="askInput" id="askLabel"></label>
          <textarea class="fi" id="askInput" rows="4"></textarea>
          <div class="hint" id="askHint" aria-live="polite"></div></div>
        <div class="mf"><button type="button" class="btn btn-ghost" data-close>${esc(t("common.cancel"))}</button>
          <button type="submit" class="btn" id="askOk"></button></div>
      </form>
    </div>`);
    ov = $("#askOverlay");
  }
  $("#askTitle").textContent = title;
  $("#askText").textContent = text;
  $("#askText").hidden = !text;
  $("#askLabel").textContent = label;
  const input = $("#askInput"), hint = $("#askHint"), ok = $("#askOk");
  input.value = "";
  input.placeholder = placeholder;
  input.maxLength = max;
  ok.textContent = confirmLabel;
  ok.className = `btn ${danger ? "btn-danger" : "btn-primary"}`;
  const left = () => {
    const n = input.value.trim().length;
    hint.textContent = n < min ? t("common.min_chars", { min, left: min - n }) : `${n} / ${max}`;
    return n >= min;
  };
  left();
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => {
      if (done) return;
      done = true;
      watch.disconnect();
      input.removeEventListener("input", left);
      $("#askForm").removeEventListener("submit", submit);
      closeModal("askOverlay");
      resolve(v);
    };
    const submit = (e) => {
      e.preventDefault();
      if (!left()) { input.focus(); return; }
      finish(input.value.trim());
    };
    // Cancelar / Esc / backdrop only remove .open (generic handlers above) → treat as cancel
    const watch = new MutationObserver(() => { if (!ov.classList.contains("open")) finish(null); });
    watch.observe(ov, { attributes: true, attributeFilter: ["class"] });
    input.addEventListener("input", left);
    $("#askForm").addEventListener("submit", submit);
    openModal("askOverlay");
  });
}

/** Report reason keys (backend REPORT_REASONS); the label is report.reason.<key>. */
export const REPORT_REASONS = ["no_payment", "no_show", "bad_work", "abusive", "spam_scam", "other"];
export const reasonLabel = (k) => (REPORT_REASONS.includes(k) ? t(`report.reason.${k}`) : k);

/** Shared report modal (profile / job / chat): posts to POST /api/reports. */
export function openReportModal({ targetType, targetId, title = "", onSuccess = null }) {
  let ov = $("#sharedReportOverlay");
  if (!ov) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="sharedReportOverlay" role="dialog" aria-modal="true" aria-labelledby="sRepTitle">
      <form class="modal" id="sharedReportForm" novalidate>
        <div class="modal-title" id="sRepTitle">${esc(t("report.title"))}</div>
        <p class="muted" id="sRepSub" style="margin-bottom:14px"></p>
        <div class="fg"><label class="fl" for="sRepReason">${esc(t("report.reason_lbl"))}</label>
          <select class="fi" id="sRepReason">${REPORT_REASONS.map((k) => `<option value="${k}">${esc(reasonLabel(k))}</option>`).join("")}</select></div>
        <div class="fg"><label class="fl" for="sRepComment">${esc(t("report.details"))}</label>
          <textarea class="fi" id="sRepComment" rows="4" minlength="5" maxlength="1000" placeholder="${esc(t("report.details_ph"))}" required></textarea></div>
        <div class="mf"><button type="button" class="btn btn-ghost" data-close>${esc(t("common.cancel"))}</button>
          <button type="submit" class="btn btn-danger">${esc(t("report.submit"))}</button></div>
      </form>
    </div>`);
    ov = $("#sharedReportOverlay");
  }
  const form = $("#sharedReportForm");
  $("#sRepSub").textContent = title ? t("report.about", { title }) : "";
  $("#sRepSub").hidden = !title;
  $("#sRepReason").value = "other";
  $("#sRepComment").value = "";
  form.onsubmit = (e) => {
    e.preventDefault();
    const comment = $("#sRepComment").value.trim();
    if (comment.length < 5) { $("#sRepComment").focus(); return toast(t("errors.report_reason_short"), "error"); }
    busy(e.submitter, async () => {
      try {
        await api.post("/reports", {
          target_type: targetType, target_id: targetId,
          reason: $("#sRepReason").value, comment,
        });
        closeModal("sharedReportOverlay");
        toast(t("report.sent"), "success");
        onSuccess?.();
      } catch (err) { toastError(err); }
    });
  };
  openModal("sharedReportOverlay");
}

export function categoryOptions(selected = "") {
  return Object.entries(CATEGORIES)
    .map(([k]) => `<option value="${k}"${k === selected ? " selected" : ""}>${catName(k)}</option>`).join(""); // no images in <option>
}

// ── Site footer: legal links, one list for every page. Pages mark the slot with
// <footer class="site-foot" data-site-footer></footer>; root paths because 404.html is served at any depth.
export const LEGAL_LINKS = [
  ["/aviso-legal.html", "footer.legal"],
  ["/privacidad.html", "footer.privacy"],
  ["/cookies.html", "footer.cookies"],
  ["/terminos.html", "footer.terms"],
];
function renderFooters() {
  for (const el of $$("[data-site-footer]")) {
    el.innerHTML = `<span>© ${new Date().getFullYear()} ObraMap</span>` +
      LEGAL_LINKS.map(([href, key]) => `<a href="${href}">${esc(t(key))}</a>`).join("") +
      `<button type="button" class="link-btn" data-consent="settings">${esc(t("footer.cookie_settings"))}</button>`;
  }
}
async function initChrome() {
  await initI18n();
  renderFooters();
  initConsent();
  for (const el of $$("#list, main.page")) initBackToTop(el);
  charCounters();
  // On legal/static pages without #topbarActions, add language switcher into topbar
  const tb = $(".topbar");
  if (tb && !$("#topbarActions") && !$(".lang-sel", tb)) {
    tb.insertAdjacentHTML("beforeend", `<div class="topbar-actions">${langSwitcherHtml()}</div>`);
    bindLangSwitcher(tb);
  }
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initChrome);
else initChrome();

/** Broken state inside a block: what failed + a retry button (instead of an endless spinner or a blank list). */
export function errorState(el, err, retry) {
  el.innerHTML = `<div class="empty"><div class="empty-icon">⚠️</div>
    <div class="empty-txt">${esc(t("common.load_failed"))} ${esc(err?.message || "")}</div>
    <button class="btn btn-ghost btn-sm" type="button" style="margin-top:12px">↻ ${esc(t("common.retry"))}</button></div>`;
  el.querySelector("button").addEventListener("click", (e) => busy(e.currentTarget, retry));
}

export function hideLoading() {
  const el = $("#loading");
  if (!el) return;
  el.classList.add("out");
  setTimeout(() => el.remove(), 450);
}

// ── Address autocomplete: debounce 300 ms + in-memory cache (server also caches) ──
const geoCache = new Map();

export function attachAddressAutocomplete(input, onPick) {
  const box = document.createElement("div");
  box.className = "suggest";
  box.hidden = true;
  input.parentElement.append(box);
  input.setAttribute("autocomplete", "off");
  let results = [], hl = -1, seq = 0;

  const render = () => {
    box.innerHTML = results.map((r, i) =>
      `<button type="button" data-i="${i}" class="${i === hl ? "hl" : ""}">${esc(r.label)}</button>`).join("");
    box.hidden = !results.length;
  };
  const pick = (i) => {
    const r = results[i];
    if (!r) return;
    input.value = r.label.split(",").slice(0, 3).join(",");
    results = []; render();
    onPick(r);
  };
  const search = debounce(async () => {
    const q = input.value.trim().toLowerCase();
    if (q.length < 3) { results = []; return render(); }
    const my = ++seq;
    try {
      if (!geoCache.has(q)) geoCache.set(q, await api.get("/geo/search", { q }));
      if (my !== seq) return; // a newer query was typed meanwhile
      results = geoCache.get(q); hl = -1; render();
      if (!results.length) { box.innerHTML = `<button type="button" disabled>${esc(t("post.no_address"))}</button>`; box.hidden = false; }
    } catch (e) { if (my === seq) toastError(e); }
  }, 300);

  input.addEventListener("input", () => { onPick(null); search(); });
  input.addEventListener("keydown", (e) => {
    if (box.hidden) return;
    if (e.key === "ArrowDown") { hl = Math.min(hl + 1, results.length - 1); render(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { hl = Math.max(hl - 1, 0); render(); e.preventDefault(); }
    else if (e.key === "Enter" && hl >= 0) { pick(hl); e.preventDefault(); }
  });
  box.addEventListener("mousedown", (e) => {
    const b = e.target.closest("[data-i]");
    if (b) { e.preventDefault(); pick(+b.dataset.i); }
  });
  input.addEventListener("blur", () => setTimeout(() => { box.hidden = true; }, 150));
}

// ── Mobile bottom sheet: tap the handle to cycle, drag to move (peek / half / full) ──
export function initSheet(sheet) {
  const handle = sheet.querySelector(".sheet-handle");
  const head = sheet.querySelector(".sidebar-head");
  const order = ["peek", "half", "full"];
  const mq = matchMedia("(max-width: 768px)");
  sheet.dataset.state ||= "peek";
  let justDragged = false;
  handle?.addEventListener("click", () => {
    if (justDragged) return;
    const i = order.indexOf(sheet.dataset.state);
    sheet.dataset.state = order[(i + 1) % order.length];
  });

  let startY = 0, base = 0, dragging = false, moved = false;
  const offset = () => sheet.getBoundingClientRect().top - (sheet.parentElement.getBoundingClientRect().bottom - sheet.offsetHeight);
  const onDown = (e) => {
    if (!mq.matches || e.target.closest("input, select, button:not(.sheet-handle), a")) return;
    dragging = true; moved = false; startY = e.clientY; base = offset();
    sheet.setPointerCapture(e.pointerId);
  };
  const onMove = (e) => {
    if (!dragging) return;
    const dy = e.clientY - startY;
    if (!moved && Math.abs(dy) < 6) return;
    moved = true;
    sheet.classList.add("dragging");
    sheet.style.transform = `translateY(${Math.max(0, base + dy)}px)`;
  };
  const onUp = () => {
    if (!dragging) return;
    dragging = false;
    if (!moved) return;
    justDragged = true; setTimeout(() => { justDragged = false; }, 0);
    const visibleFrac = 1 - offset() / sheet.offsetHeight;
    sheet.classList.remove("dragging");
    sheet.style.transform = "";
    sheet.dataset.state = visibleFrac > 0.75 ? "full" : visibleFrac > 0.3 ? "half" : "peek";
  };
  for (const el of [handle, head].filter(Boolean)) el.addEventListener("pointerdown", onDown);
  sheet.addEventListener("pointermove", onMove);
  sheet.addEventListener("pointerup", onUp);
  sheet.addEventListener("pointercancel", onUp);
  return { set: (s) => { if (mq.matches) sheet.dataset.state = s; } };
}

// ── Fullscreen photo lightbox (swipe + arrows + keyboard + optional admin delete) ──
export function openLightbox(photos, startIndex = 0, { onAdminDelete = null } = {}) {
  if (!photos?.length) return;
  let items = [...photos];
  let idx = Math.max(0, Math.min(startIndex, items.length - 1));
  let lb = $("#sharedLightbox");
  if (!lb) {
    document.body.insertAdjacentHTML("beforeend", `
      <div class="lightbox" id="sharedLightbox" role="dialog" aria-modal="true" aria-label="${esc(t("photos.gallery"))}">
        <button class="lightbox-close" type="button" id="lbClose" aria-label="${esc(t("common.close"))}">✕</button>
        <button class="lightbox-nav prev" type="button" id="lbPrev" aria-label="${esc(t("common.prev"))}">‹</button>
        <img class="lightbox-img" id="lbImg" alt="">
        <button class="lightbox-nav next" type="button" id="lbNext" aria-label="${esc(t("common.next"))}">›</button>
        <div class="lightbox-bar">
          <span id="lbCount"></span>
          <button class="btn btn-danger btn-sm" type="button" id="lbDel" hidden>🗑 ${esc(t("photos.delete"))}</button>
        </div>
      </div>`);
    lb = $("#sharedLightbox");
  }
  const img = $("#lbImg", lb), prev = $("#lbPrev", lb), next = $("#lbNext", lb);
  const cnt = $("#lbCount", lb), delBtn = $("#lbDel", lb), closeBtn = $("#lbClose", lb);

  const render = () => {
    if (!items.length) return close();
    idx = (idx + items.length) % items.length;
    const p = items[idx];
    img.src = p.url || p.thumb_url || p;
    cnt.textContent = `${idx + 1} / ${items.length}`;
    prev.hidden = next.hidden = items.length < 2;
    delBtn.hidden = !(onAdminDelete && p.id);
  };
  const step = (d) => { idx += d; render(); };
  const close = () => {
    lb.classList.remove("open");
    document.removeEventListener("keydown", onKey);
  };
  const onKey = (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowLeft" && items.length > 1) step(-1);
    else if (e.key === "ArrowRight" && items.length > 1) step(1);
  };

  prev.onclick = () => step(-1);
  next.onclick = () => step(1);
  closeBtn.onclick = close;
  lb.onclick = (e) => { if (e.target === lb) close(); };
  delBtn.onclick = async () => {
    const cur = items[idx];
    if (!cur?.id || !onAdminDelete) return;
    if (!confirm(t("photos.delete_confirm"))) return;
    await busy(delBtn, async () => {
      await onAdminDelete(cur.id);
      items = items.filter(x => x.id !== cur.id);
      render();
    });
  };
  let sx = 0;
  img.onpointerdown = (e) => { sx = e.clientX; };
  img.onpointerup = (e) => {
    const dx = e.clientX - sx;
    if (Math.abs(dx) > 40 && items.length > 1) step(dx < 0 ? 1 : -1);
  };
  document.addEventListener("keydown", onKey);
  lb.classList.add("open");
  render();
}

// ── Detail gallery carousel (swipe + arrows + counter + lightbox) ──
export function renderGalleryHtml(photos) {
  if (!photos?.length) return "";
  return `<div class="detail-gallery" data-gallery>
    <div class="detail-gallery-track">${photos.map((p, i) =>
      `<div class="detail-gallery-slide" data-slide="${i}"><img src="${esc(p.thumb_url || p.url)}" alt="" loading="lazy" decoding="async"></div>`
    ).join("")}</div>
    ${photos.length > 1 ? `<button class="detail-gallery-nav prev" type="button" data-gnav="-1" aria-label="${esc(t("common.prev"))}">‹</button>
      <button class="detail-gallery-nav next" type="button" data-gnav="1" aria-label="${esc(t("common.next"))}">›</button>` : ""}
    <div class="detail-gallery-count" data-gcount>1 / ${photos.length}</div>
  </div>`;
}

export function bindGallery(root, photos, { onAdminDelete = null } = {}) {
  const box = root?.querySelector("[data-gallery]");
  if (!box || !photos?.length) return;
  const track = box.querySelector(".detail-gallery-track");
  const counter = box.querySelector("[data-gcount]");
  const curIdx = () => Math.max(0, Math.min(photos.length - 1, Math.round(track.scrollLeft / Math.max(1, track.clientWidth))));
  track.addEventListener("scroll", () => {
    if (counter) counter.textContent = `${curIdx() + 1} / ${photos.length}`;
  }, { passive: true });
  box.addEventListener("click", (e) => {
    const nav = e.target.closest("[data-gnav]");
    if (nav) {
      const next = (curIdx() + Number(nav.dataset.gnav) + photos.length) % photos.length;
      track.scrollTo({ left: next * track.clientWidth, behavior: "smooth" });
      return;
    }
    const slide = e.target.closest("[data-slide]");
    if (slide) openLightbox(photos, Number(slide.dataset.slide), { onAdminDelete });
  });
}

// ── Photo picker (drag & drop + mobile picker + preview + delete + reorder) ──
export function createPhotoPicker(container, { max = 5, initial = [], onUpload = null, onDelete = null, onReorder = null } = {}) {
  // Each entry: { id?: number, file?: File, url: string, local?: boolean }
  let items = (initial || []).map(p => ({ id: p.id, url: p.thumb_url || p.url }));
  let dragFrom = -1;

  container.innerHTML = `
    <div class="photo-drop" data-drop tabindex="0" role="button">
      <div class="photo-drop-txt">${t("post.photos_drop", { max })}</div>
      <input type="file" accept="image/jpeg,image/png,image/webp" multiple>
    </div>
    <div class="photo-grid" data-grid></div>`;
  const drop = container.querySelector("[data-drop]");
  const input = drop.querySelector("input");
  const grid = container.querySelector("[data-grid]");

  const render = () => {
    drop.hidden = items.length >= max;
    grid.innerHTML = items.map((it, i) => `
      <div class="photo-item" draggable="true" data-idx="${i}">
        <img src="${esc(it.url)}" alt="" loading="lazy">
        <button class="photo-item-del" type="button" data-del="${i}" aria-label="${esc(t("common.delete"))}">✕</button>
        ${items.length > 1 ? `<div class="photo-item-ord">
          <button type="button" data-mv="-1" data-idx="${i}" ${i === 0 ? "disabled" : ""} aria-label="${esc(t("photos.move_left"))}">‹</button>
          <button type="button" data-mv="1" data-idx="${i}" ${i === items.length - 1 ? "disabled" : ""} aria-label="${esc(t("photos.move_right"))}">›</button>
        </div>` : ""}
      </div>`).join("");
  };

  async function addFiles(fileList) {
    const files = [...fileList];
    for (const file of files) {
      if (items.length >= max) { toast(t("errors.pro_photos_max", { n: max }), "error"); break; }
      if (!/^image\/(jpeg|png|webp)$/i.test(file.type)) { toast(t("errors.photo_type"), "error"); continue; }
      if (file.size > 5 * 1024 * 1024) { toast(t("errors.photo_too_big"), "error"); continue; }
      if (onUpload) {
        try {
          const uploaded = await onUpload(file);
          items.push({ id: uploaded.id, url: uploaded.thumb_url || uploaded.url });
          render();
        } catch (err) { toastError(err); }
      } else {
        items.push({ file, url: URL.createObjectURL(file), local: true });
        render();
      }
    }
    input.value = "";
  }

  async function move(from, to) {
    if (to < 0 || to >= items.length || from === to) return;
    const [moved] = items.splice(from, 1);
    items.splice(to, 0, moved);
    render();
    if (onReorder && items.every(x => x.id)) {
      try { await onReorder(items.map(x => x.id)); } catch (err) { toastError(err); }
    }
  }

  drop.addEventListener("click", () => input.click());
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("dragover"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault(); drop.classList.remove("dragover");
    if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files);
  });
  input.addEventListener("change", () => { if (input.files?.length) addFiles(input.files); });

  grid.addEventListener("click", async (e) => {
    const del = e.target.closest("[data-del]");
    if (del) {
      const i = Number(del.dataset.del), it = items[i];
      if (!it) return;
      if (onDelete && it.id) {
        try { await onDelete(it.id); } catch (err) { return toastError(err); }
      }
      if (it.local) URL.revokeObjectURL(it.url);
      items.splice(i, 1);
      render();
      return;
    }
    const mv = e.target.closest("[data-mv]");
    if (mv) move(Number(mv.dataset.idx), Number(mv.dataset.idx) + Number(mv.dataset.mv));
  });

  grid.addEventListener("dragstart", (e) => {
    const el = e.target.closest(".photo-item");
    if (!el) return;
    dragFrom = Number(el.dataset.idx);
    el.classList.add("dragging");
  });
  grid.addEventListener("dragend", (e) => {
    e.target.closest(".photo-item")?.classList.remove("dragging");
    $$(".photo-item.dragover", grid).forEach(x => x.classList.remove("dragover"));
    dragFrom = -1;
  });
  grid.addEventListener("dragover", (e) => {
    if (dragFrom < 0) return;
    const el = e.target.closest(".photo-item");
    if (!el) return;
    e.preventDefault();
    $$(".photo-item.dragover", grid).forEach(x => x.classList.remove("dragover"));
    el.classList.add("dragover");
  });
  grid.addEventListener("drop", (e) => {
    if (dragFrom < 0) return;
    const el = e.target.closest(".photo-item");
    if (!el) return;
    e.preventDefault();
    move(dragFrom, Number(el.dataset.idx));
  });

  render();
  return {
    getFiles: () => items.filter(x => x.file).map(x => x.file),
    getItems: () => items,
    reset: () => {
      items.forEach(x => { if (x.local) URL.revokeObjectURL(x.url); });
      items = [];
      render();
    },
  };
}
