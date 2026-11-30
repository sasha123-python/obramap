// Shared UI helpers: toast, modals, formatting, categories, escaping, debounce.
import { api } from "./api.js";
import { initConsent } from "./consent.js";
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
/** Icon + label, e.g. inside a tag or a filter pill. */
export const catLabel = (k, size = 18) => `${catIcon(k, size)}<span>${cat(k).label}</span>`;

/** Horizontal pill strip (category filters): hidden scrollbar, fades + ‹ › only on the sides that have more,
 * mouse wheel scrolls sideways, ← → / Home / End move the focus between pills. No network, no re-render. */
export function initFilterScroll(strip) {
  const wrap = document.createElement("div");
  wrap.className = "filters-wrap";
  strip.before(wrap);
  const arrow = (dir) => {
    const b = Object.assign(document.createElement("button"), {
      type: "button", className: `filters-arrow ${dir}`, textContent: dir === "prev" ? "‹" : "›", tabIndex: -1 });
    b.setAttribute("aria-label", dir === "prev" ? "Categorías anteriores" : "Más categorías");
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

/** Spanish counters: 1 → singular, 0 and 2+ → plural. count(2, "trabajo", "trabajos") → "2 trabajos". */
export const plural = (n, one, many) => (Math.abs(n) === 1 ? one : many);
export const count = (n, one, many) => `${n} ${plural(n, one, many)}`;

export const STATUS_LABEL = {
  open: "Abierta", in_progress: "En curso", completed: "Completada",
  expired: "Caducada", cancelled: "Cancelada",
};

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => (s == null ? "" : String(s).replace(/[&<>"']/g, (c) => ESC[c]));

const eur = new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
const eur2 = new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR" });
export const money = (cents, exact = false) =>
  cents == null ? "A convenir" : (exact ? eur2 : eur).format(cents / 100);
export const toCents = (euros) => (euros === "" || euros == null ? null : Math.round(Number(euros) * 100));

export const fmtDate = (iso, opts = { day: "numeric", month: "short" }) =>
  new Date(iso).toLocaleDateString("es-ES", opts);

export const stars = (r) => {
  const n = Math.round(r || 0);
  return `<span class="stars" aria-label="${(r || 0).toFixed(1)} de 5">${"★".repeat(n)}${"☆".repeat(5 - n)}</span>`;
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
document.addEventListener("click", (e) => {
  if (e.target.classList?.contains("overlay")) e.target.classList.remove("open");
  const c = e.target.closest?.("[data-close]");
  if (c) c.closest(".overlay")?.classList.remove("open");
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $$(".overlay.open").forEach(o => o.classList.remove("open"));
});

/** Run an async action while disabling the button (prevents double submits). */
export async function busy(btn, fn) {
  if (btn.disabled) return;
  btn.disabled = true;
  try { return await fn(); } finally { btn.disabled = false; }
}

/** Site-styled replacement for prompt(): resolves with the trimmed text, or null if cancelled (Cancelar, Esc,
 *  backdrop). One shared overlay, no inline handlers (CSP). `min`/`max` mirror the server-side validation. */
export function askText({ title, text = "", label = "", placeholder = "", min = 1, max = 2000,
                          confirmLabel = "Aceptar", danger = false }) {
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
        <div class="mf"><button type="button" class="btn btn-ghost" data-close>Cancelar</button>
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
    hint.textContent = n < min ? `Mínimo ${min} caracteres (faltan ${min - n}).` : `${n} / ${max}`;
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

export const REPORT_REASONS = [
  ["no_payment", "No pagó"],
  ["no_show", "No se presentó"],
  ["bad_work", "Trabajo mal hecho"],
  ["abusive", "Trato abusivo"],
  ["spam_scam", "Spam o estafa"],
  ["other", "Otro"],
];

/** Shared report modal (profile / job / chat): posts to POST /api/reports. */
export function openReportModal({ targetType, targetId, title = "", onSuccess = null }) {
  let ov = $("#sharedReportOverlay");
  if (!ov) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="sharedReportOverlay" role="dialog" aria-modal="true" aria-labelledby="sRepTitle">
      <form class="modal" id="sharedReportForm" novalidate>
        <div class="modal-title" id="sRepTitle">Denunciar</div>
        <p class="muted" id="sRepSub" style="margin-bottom:14px"></p>
        <div class="fg"><label class="fl" for="sRepReason">Motivo</label>
          <select class="fi" id="sRepReason">${REPORT_REASONS.map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select></div>
        <div class="fg"><label class="fl" for="sRepComment">Detalles</label>
          <textarea class="fi" id="sRepComment" rows="4" minlength="5" maxlength="1000" placeholder="Describe qué ocurrió (mín. 5 caracteres)…" required></textarea></div>
        <div class="mf"><button type="button" class="btn btn-ghost" data-close>Cancelar</button>
          <button type="submit" class="btn btn-danger">Enviar denuncia</button></div>
      </form>
    </div>`);
    ov = $("#sharedReportOverlay");
  }
  const form = $("#sharedReportForm");
  $("#sRepSub").textContent = title ? `Sobre: ${title}` : "";
  $("#sRepSub").hidden = !title;
  $("#sRepReason").value = "other";
  $("#sRepComment").value = "";
  form.onsubmit = (e) => {
    e.preventDefault();
    const comment = $("#sRepComment").value.trim();
    if (comment.length < 5) { $("#sRepComment").focus(); return toast("Explica el motivo (mínimo 5 caracteres)", "error"); }
    busy(e.submitter, async () => {
      try {
        await api.post("/reports", {
          target_type: targetType, target_id: targetId,
          reason: $("#sRepReason").value, comment,
        });
        closeModal("sharedReportOverlay");
        toast("Denuncia enviada. El equipo de ObraMap la revisará.", "success");
        onSuccess?.();
      } catch (err) { toastError(err); }
    });
  };
  openModal("sharedReportOverlay");
}

export function categoryOptions(selected = "") {
  return Object.entries(CATEGORIES)
    .map(([k, c]) => `<option value="${k}"${k === selected ? " selected" : ""}>${c.label}</option>`).join(""); // no images in <option>
}

// ── Site footer: legal links, one list for every page. Pages mark the slot with
// <footer class="site-foot" data-site-footer></footer>; root paths because 404.html is served at any depth.
export const LEGAL_LINKS = [
  ["/aviso-legal.html", "Aviso legal"],
  ["/privacidad.html", "Privacidad"],
  ["/cookies.html", "Cookies"],
  ["/terminos.html", "Términos"],
];
function renderFooters() {
  for (const el of $$("[data-site-footer]")) {
    el.innerHTML = `<span>© ${new Date().getFullYear()} ObraMap</span>` +
      LEGAL_LINKS.map(([href, label]) => `<a href="${href}">${label}</a>`).join("") +
      `<button type="button" class="link-btn" data-consent="settings">Configurar cookies</button>`;
  }
}
function initChrome() { renderFooters(); initConsent(); }
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initChrome);
else initChrome();

/** Broken state inside a block: what failed + a retry button (instead of an endless spinner or a blank list). */
export function errorState(el, err, retry) {
  el.innerHTML = `<div class="empty"><div class="empty-icon">⚠️</div>
    <div class="empty-txt">No se pudo cargar. ${esc(err?.message || "")}</div>
    <button class="btn btn-ghost btn-sm" type="button" style="margin-top:12px">↻ Reintentar</button></div>`;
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
      if (!results.length) { box.innerHTML = `<button type="button" disabled>Sin resultados en Barcelona</button>`; box.hidden = false; }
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
