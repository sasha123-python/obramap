// Cookie consent (RGPD + LSSI-CE + AEPD guide): categories, the consent cookie, the banner and the settings
// modal. The single place that knows which cookies / storage keys exist. Optional categories are empty
// today: before adding code that sets one, list its cookie here and gate the code with hasConsent(category).
import { api } from "./api.js";

export const POLICY_VERSION = "2026-11-29"; // bump → everybody sees the banner again (keep = COOKIE_POLICY_VERSION)
const COOKIE = "obramap_consent";
const MAX_AGE = 365 * 24 * 3600; // 12 months, then we ask again

export const CATEGORIES = {
  necessary: {
    label: "Necesarias", locked: true,
    desc: "Mantienen tu sesión, protegen el inicio de sesión con Google y recuerdan esta elección. Sin ellas el sitio no funciona.",
    cookies: ["obramap_session", "obramap_oauth", COOKIE], storage: [],
  },
  preferences: {
    label: "Preferencias",
    desc: "Recordarían ajustes como el idioma o la vista del mapa. Ahora mismo ObraMap no usa ninguna.",
    cookies: [], storage: [],
  },
  analytics: {
    label: "Analíticas",
    desc: "Medirían cómo se usa el sitio para mejorarlo. Ahora mismo ObraMap no usa ninguna.",
    cookies: [], storage: [],
  },
  marketing: {
    label: "Marketing",
    desc: "Mostrarían publicidad personalizada. ObraMap no usa ninguna.",
    cookies: [], storage: [],
  },
};
const OPTIONAL = Object.keys(CATEGORIES).filter(k => !CATEGORIES[k].locked);
const LEGACY_STORAGE = ["obramap_cookies_ok"]; // old informational notice (before the consent banner)

/** {version, ts, categories} for the current policy, or null (no choice yet / old policy version). */
export function readConsent() {
  const raw = document.cookie.split("; ").find(c => c.startsWith(COOKIE + "="));
  if (!raw) return null;
  const p = new URLSearchParams(decodeURIComponent(raw.slice(COOKIE.length + 1)));
  if (p.get("v") !== POLICY_VERSION) return null;
  const categories = (p.get("c") || "").split(".").filter(c => OPTIONAL.includes(c));
  return { version: POLICY_VERSION, ts: Number(p.get("t")) || 0, categories };
}

export const hasConsent = (category) => category === "necessary" || !!readConsent()?.categories.includes(category);

export function saveConsent(categories) {
  const chosen = OPTIONAL.filter(c => categories.includes(c));
  const ts = Math.floor(Date.now() / 1000);
  const value = new URLSearchParams({ v: POLICY_VERSION, t: String(ts), c: chosen.join(".") }).toString();
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `${COOKIE}=${encodeURIComponent(value)}; Max-Age=${MAX_AGE}; Path=/; SameSite=Lax${secure}`;
  purge(chosen);
  // proof of consent for logged-in users (the server ignores anonymous visitors); never blocks the page
  api.post("/consent", { version: POLICY_VERSION, categories: chosen, ts }).catch(() => {});
  document.dispatchEvent(new CustomEvent("obramap:consent", { detail: { categories: chosen } }));
  hideBanner();
}

/** Delete every cookie / storage key the visitor has not (or no longer) consented to. */
function purge(allowed) {
  const keep = new Set(["necessary", ...allowed].flatMap(c => CATEGORIES[c].cookies));
  const host = location.hostname;
  const domains = ["", host, "." + host, "." + host.split(".").slice(-2).join(".")];
  for (const c of document.cookie.split("; ")) {
    const name = c.split("=")[0];
    if (!name || keep.has(name)) continue;
    for (const d of domains) {
      document.cookie = `${name}=; Max-Age=0; Path=/${d ? `; Domain=${d}` : ""}`;
    }
  }
  const dropKeys = [...LEGACY_STORAGE, ...OPTIONAL.filter(c => !allowed.includes(c)).flatMap(c => CATEGORIES[c].storage)];
  try { dropKeys.forEach(k => { localStorage.removeItem(k); sessionStorage.removeItem(k); }); } catch { /* storage blocked */ }
}

// ── Banner (first visit, or a new policy version) ──
function showBanner() {
  if (document.getElementById("cookieBanner")) return;
  const el = document.createElement("div");
  el.id = "cookieBanner";
  el.className = "cookie-banner";
  el.setAttribute("role", "region");
  el.setAttribute("aria-label", "Cookies");
  el.innerHTML = `<p><b>Cookies en ObraMap.</b> Usamos solo cookies necesarias para que el sitio funcione. Con tu permiso
    podríamos usar otras (preferencias, analíticas, marketing); hoy no usamos ninguna.
    <a href="/cookies.html">Política de cookies</a></p>
    <div class="cookie-actions">
      <button class="btn btn-primary" type="button" data-consent="reject">Rechazar todo</button>
      <button class="btn btn-ghost" type="button" data-consent="settings">Configurar</button>
      <button class="btn btn-primary" type="button" data-consent="accept">Aceptar todo</button>
    </div>`;
  document.body.append(el);
  // --cookie-h: room the page keeps free under the banner (detail card, footers), so nothing hides behind it
  const setH = () => document.documentElement.style.setProperty("--cookie-h", `${el.offsetHeight + 24}px`);
  setH(); // at once (layout is forced), then on every resize / text wrap
  bannerRO = new ResizeObserver(setH);
  bannerRO.observe(el);
}
let bannerRO = null;
function hideBanner() {
  document.getElementById("cookieBanner")?.remove();
  bannerRO?.disconnect(); bannerRO = null;
  document.documentElement.style.removeProperty("--cookie-h");
}

// ── Settings modal («Configurar» and «Configurar cookies» in the footer) ──
export function openCookieSettings() {
  let ov = document.getElementById("cookieOverlay");
  if (!ov) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="cookieOverlay" role="dialog" aria-modal="true" aria-labelledby="ckTitle">
      <form class="modal" id="cookieForm">
        <div class="modal-title" id="ckTitle">Configurar <span>cookies</span></div>
        ${Object.entries(CATEGORIES).map(([k, c]) => `
          <label class="ck-row">
            <input type="checkbox" name="${k}"${c.locked ? " checked disabled" : ""}>
            <span><b>${c.label}</b>${c.locked ? ' <span class="tag">Siempre activas</span>' : ""}<br>
            <span class="hint">${c.desc}</span></span>
          </label>`).join("")}
        <p class="hint">Puedes cambiar tu elección cuando quieras desde «Configurar cookies» al pie de cada página.
          <a href="/cookies.html">Más información</a></p>
        <div class="mf">
          <button class="btn btn-primary" type="button" data-consent="reject">Rechazar todo</button>
          <button class="btn btn-ghost" type="submit">Guardar selección</button>
          <button class="btn btn-primary" type="button" data-consent="accept">Aceptar todo</button>
        </div>
      </form>
    </div>`);
    ov = document.getElementById("cookieOverlay");
    ov.querySelector("form").addEventListener("submit", (e) => {
      e.preventDefault();
      saveConsent(OPTIONAL.filter(k => e.currentTarget.elements[k].checked));
      ov.classList.remove("open");
    });
  }
  const current = readConsent()?.categories || [];
  for (const k of OPTIONAL) ov.querySelector(`[name="${k}"]`).checked = current.includes(k);
  ov.classList.add("open");
  ov.querySelector(`[name="${OPTIONAL[0]}"]`).focus();
}

document.addEventListener("click", (e) => {
  const b = e.target.closest?.("[data-consent]");
  if (!b) return;
  const act = b.dataset.consent;
  if (act === "settings") return openCookieSettings();
  saveConsent(act === "accept" ? OPTIONAL : []);
  document.getElementById("cookieOverlay")?.classList.remove("open");
});

export function initConsent() {
  const c = readConsent();
  purge(c ? c.categories : []); // e.g. a category withdrawn on another tab; before a choice: nothing optional
  if (!c) showBanner();
}
