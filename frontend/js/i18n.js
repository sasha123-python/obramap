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

/** Plural: the key holds CLDR forms {one, few, many, other}; {n} is the formatted number.
 *  tp("count.job_word", 5) → "5 obras" / "5 заказов". Russian needs one/few/many/other. */
export function tp(key, n, vars = {}) {
  const forms = tRaw(key);
  if (!forms || typeof forms !== "object") return key;
  const form = forms[new Intl.PluralRules(getLocale()).select(n)] ?? forms.other;
  return form.replace(/\{(\w+)\}/g, (_, k) => (k === "n" ? fmtNum(n) : vars[k] !== undefined ? String(vars[k]) : `{${k}}`));
}

/** Number in the current language (1.234 / 1,234 / 1 234). */
export const fmtNum = (n, opts) => new Intl.NumberFormat(getLocale(), opts).format(n);

/** "hace 5 min" / "5 min ago" / "5 мин. назад" via Intl.RelativeTimeFormat; older than a week → date.
 *  style "long" → "hace 2 horas" / "2 hours ago" / "2 часа назад". */
export function timeAgo(iso, style = "short") {
  const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  const rtf = new Intl.RelativeTimeFormat(getLocale(), { numeric: "auto", style });
  if (s < 60) return t("time.now");
  if (s < 3600) return rtf.format(-Math.floor(s / 60), "minute");
  if (s < 86400) return rtf.format(-Math.floor(s / 3600), "hour");
  if (s < 7 * 86400) return rtf.format(-Math.floor(s / 86400), "day");
  return new Date(iso).toLocaleDateString(getLocale(), { day: "numeric", month: "short" });
}

/** Text for a backend error: errors.<code> (with params) in the current language, else the Spanish detail. */
export function tErr(msg, code = null, params = null) {
  // the backend names the Spanish confirmation word; show the one of the current language
  const word = { CONFIRMAR: t("word.confirm"), ELIMINAR: t("word.delete") }[params?.word];
  if (word) params = { ...params, word };
  if (code && lookup(fallback, `errors.${code}`) !== undefined) return t(`errors.${code}`, params);
  return msg;
}

/** Text for a backend success body {message, code}. */
export const tOk = (body) => (body?.code && lookup(fallback, `ok.${body.code}`) !== undefined ? t(`ok.${body.code}`) : body?.message || "");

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
  for (const el of root.querySelectorAll("[data-i18n-alt]")) {
    el.alt = t(el.dataset.i18nAlt);
  }
  for (const el of root.querySelectorAll("[data-i18n-content]")) { // <meta name="description">
    el.setAttribute("content", t(el.dataset.i18nContent));
  }
  // Legal pages: show discrepancy notice when non-Spanish language is active
  const legalArticle = document.querySelector("article.legal");
  if (legalArticle) {
    // translated body: <div data-legal="xx">; Spanish (the official text) when there is none for this language
    const bodies = [...legalArticle.querySelectorAll("[data-legal]")];
    const shown = bodies.find(b => b.dataset.legal === currentLang) || bodies.find(b => b.dataset.legal === "es");
    for (const b of bodies) b.hidden = b !== shown;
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
      // Legal/error pages never load the session (getUser() is null there): ask for it here.
      const u = getUser() || await api.get("/auth/session").catch(() => null);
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
  return `<select class="lang-sel" aria-label="${t("nav.language")}">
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
