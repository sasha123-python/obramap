// The only HTTP client. API_BASE comes from the page location — no hard-coded hosts.
import { getLang, tErr } from "./i18n.js";

export const API_BASE = `${location.origin}/api`;

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

function errorMessage(body, status) {
  const d = body && body.detail;
  if (typeof d === "string") return tErr(d);
  if (Array.isArray(d) && d.length) {
    // pydantic validation error: our own Spanish rule ("Value error, …") as is, otherwise "field: message"
    return d.map(e => e.msg?.startsWith("Value error, ") ? tErr(e.msg.slice(13))
      : `${(e.loc || []).slice(-1)[0] ?? ""}: ${e.msg}`.replace(/^: /, "")).join(" · ");
  }
  return status >= 500 ? tErr("Error del servidor. Inténtalo de nuevo.") : `Error ${status}`;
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
    throw new ApiError(0, tErr("Sin conexión con el servidor"));
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, errorMessage(data, res.status));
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
