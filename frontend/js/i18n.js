// Lightweight JSON-based i18n (ES / EN / RU / CA). No frameworks, CSP-safe.
export const SUPPORTED_LANGS = ["es", "en", "ru", "ca"];
export const LANG_LOCALE = { es: "es-ES", en: "en-GB", ru: "ru-RU", ca: "ca-ES" };
const STORAGE_KEY = "obramap_lang";

const cache = new Map();
let currentLang = "es";
let dict = {};
let fallback = {};
const listeners = new Set();

export const getLang = () => currentLang;
export const getLocale = () => LANG_LOCALE[currentLang] || "es-ES";
export const onLangChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };

function detectInitialLang() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (SUPPORTED_LANGS.includes(saved)) return saved;
  } catch { /* private mode */ }
  const nav = (navigator.language || "es").slice(0, 2).toLowerCase();
  return SUPPORTED_LANGS.includes(nav) ? nav : "es";
}

async function fetchDict(lang) {
  if (cache.has(lang)) return cache.get(lang);
  const res = await fetch(`/i18n/${lang}.json`, { cache: "no-cache" });
  if (!res.ok) return {};
  const data = await res.json();
  cache.set(lang, data);
  return data;
}

function lookup(obj, path) {
  return path.split(".").reduce((acc, k) => (acc && typeof acc === "object" ? acc[k] : undefined), obj);
}

/** Translate a dot-separated key with optional {var} interpolation. */
export function t(key, vars = null) {
  let val = lookup(dict, key);
  if (val === undefined) val = lookup(fallback, key);
  if (typeof val !== "string") return val ?? key;
  if (!vars) return val;
  return val.replace(/\{(\w+)\}/g, (_, k) => (vars[k] !== undefined ? String(vars[k]) : `{${k}}`));
}

/** Return raw object/array from current dictionary (e.g. tour steps). */
export function tRaw(key) {
  const v = lookup(dict, key);
  return v !== undefined ? v : lookup(fallback, key);
}

/** Translate a backend Spanish error string when a translation exists. */
export function tErr(msg) {
  if (!msg || currentLang === "es") return msg;
  const hit = dict?.errors?.[msg];
  return hit || msg;
}

/** Apply data-i18n attributes inside root. */
export function applyTranslations(root = document) {
  for (const el of root.querySelectorAll("[data-i18n]")) {
    el.textContent = t(el.dataset.i18n);
  }
  for (const el of root.querySelectorAll("[data-i18n-html]")) {
    el.innerHTML = t(el.dataset.i18nHtml);
  }
  for (const el of root.querySelectorAll("[data-i18n-ph]")) {
    el.placeholder = t(el.dataset.i18nPh);
  }
  for (const el of root.querySelectorAll("[data-i18n-title]")) {
    el.title = t(el.dataset.i18nTitle);
  }
  for (const el of root.querySelectorAll("[data-i18n-aria]")) {
    el.setAttribute("aria-label", t(el.dataset.i18nAria));
  }
  // Legal pages: show discrepancy notice when non-Spanish language is active
  const legalArticle = document.querySelector("article.legal");
  if (legalArticle) {
    let note = document.getElementById("legalLangNote");
    if (currentLang === "es") {
      note?.remove();
    } else {
      if (!note) {
        note = document.createElement("div");
        note.id = "legalLangNote";
        note.className = "legal-lang-note";
        legalArticle.prepend(note);
      }
      note.textContent = t("legal_note.banner");
    }
  }
}

export async function initI18n(lang = null) {
  const target = SUPPORTED_LANGS.includes(lang) ? lang : detectInitialLang();
  fallback = await fetchDict("es");
  dict = target === "es" ? fallback : await fetchDict(target);
  currentLang = target;
  document.documentElement.lang = currentLang;
  applyTranslations(document);
  return currentLang;
}

export async function setLang(lang, { persistProfile = true, reload = false } = {}) {
  if (!SUPPORTED_LANGS.includes(lang)) return;
  try { localStorage.setItem(STORAGE_KEY, lang); } catch { /* ignore */ }
  fallback = await fetchDict("es");
  dict = lang === "es" ? fallback : await fetchDict(lang);
  currentLang = lang;
  document.documentElement.lang = currentLang;
  applyTranslations(document);
  for (const sel of document.querySelectorAll(".lang-sel")) sel.value = lang;
  if (persistProfile) {
    try {
      const { api } = await import("./api.js");
      const { getUser } = await import("./auth.js");
      const u = getUser();
      if (u && u.lang !== lang) {
        await api.patch("/auth/me", { lang });
        u.lang = lang;
      }
    } catch { /* anonymous or offline */ }
  }
  listeners.forEach((fn) => fn(lang));
  if (reload) location.reload();
}

export function langSwitcherHtml() {
  const cur = getLang();
  return `<select class="lang-sel" aria-label="Idioma / Language">
    ${SUPPORTED_LANGS.map((l) => `<option value="${l}"${l === cur ? " selected" : ""}>${l.toUpperCase()}</option>`).join("")}
  </select>`;
}

export function bindLangSwitcher(root = document) {
  for (const sel of root.querySelectorAll(".lang-sel")) {
    if (sel.dataset.bound) continue;
    sel.dataset.bound = "1";
    sel.value = getLang();
    sel.addEventListener("change", () => setLang(sel.value, { persistProfile: true, reload: true }));
  }
}
