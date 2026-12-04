// The only HTTP client. API_BASE comes from the page location — no hard-coded hosts.
import { getLang, t, tErr } from "./i18n.js";

export const API_BASE = `${location.origin}/api`;

export class ApiError extends Error {
  constructor(status, message, code = null) { super(message); this.status = status; this.code = code; }
}

/** One validation item → text in the current language. Our own rules carry a code (errors.<code>);
 *  pydantic's built-in ones are named by type, with the field label from fields.<name>. */
function validationText(e) {
  if (e.code) return tErr(e.msg, e.code, e.params);
  const name = (e.loc || []).slice(-1)[0] ?? "";
  const field = t(`fields.${name}`) === `fields.${name}` ? String(name) : t(`fields.${name}`);
  const ctx = e.ctx || {};
  const kinds = {
    missing: "v_missing", string_too_short: "v_too_short", string_too_long: "v_too_long",
    greater_than_equal: "v_min", greater_than: "v_min", less_than_equal: "v_max", less_than: "v_max",
  };
  const key = kinds[e.type] || "v_invalid";
  return t(`errors.${key}`, { field, min: ctx.min_length ?? ctx.ge ?? ctx.gt ?? "", max: ctx.max_length ?? ctx.le ?? ctx.lt ?? "" });
}

function errorMessage(body, status) {
  const d = body && body.detail;
  if (typeof d === "string") return tErr(d, body.code, body.params);
  if (Array.isArray(d) && d.length) return d.map(validationText).join(" · ");
  return status >= 500 ? t("errors.server_error") : t("errors.http", { status });
}

async function request(method, path, body) {
  const opts = { method, credentials: "same-origin", headers: { "X-Lang": getLang() } };
  if (body instanceof FormData) {
    opts.body = body; // browser sets multipart boundary
  } else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(API_BASE + path, opts);
  } catch {
    throw new ApiError(0, t("errors.offline"));
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, errorMessage(data, res.status), data?.code ?? null);
  return data;
}

export const api = {
  get: (p, params) => request("GET", params ? `${p}?${new URLSearchParams(clean(params))}` : p),
  post: (p, b) => request("POST", p, b ?? {}),
  patch: (p, b) => request("PATCH", p, b),
  put: (p, b) => request("PUT", p, b),
  del: (p) => request("DELETE", p),
  upload: (p, formData) => request("POST", p, formData),
};

function clean(params) {
  return Object.fromEntries(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== ""));
}
