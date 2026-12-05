// Contractors: "Profesionales" mode on the map page + public/own profile page (contractor.html).
/* global L */
import { api, ApiError } from "./api.js";
import { getUser, loadMe, onAuthChange } from "./auth.js";
import { favBtnHtml, loadFavoriteIds } from "./favorites.js";
import { fmtNum, t, tp } from "./i18n.js";
import { addTiles } from "./map.js";
import {
  $, CATEGORIES, attachAddressAutocomplete, busy, catLabel, count, errorState, esc, hideLoading, icon, initials, money,
  openReportModal, stars, toCents, toast, toastError,
} from "./ui.js";

const catTags = (list) => list.map(k => `<span class="tag tag-cat">${catLabel(k)}</span>`).join("");
const km = (n) => fmtNum(n, { maximumFractionDigits: 1, minimumFractionDigits: 1 });
// "Escribir al profesional": handled by inbox.js (login first if needed). Hidden for contractors.
const writeBtn = (p, cls = "btn-ghost btn-sm") => getUser()?.role === "contractor" ? ""
  : `<button class="btn ${cls}" data-chat-pro="${p.id}">${icon("mensajes")} ${esc(t("pro.write"))}</button>`;
const fast = (p) => p.response_hours != null && p.response_hours <= 4 ? `<span class="tag tag-fast">⚡ ${esc(t("pro.fast"))}</span>` : "";
const replyTags = (p) => [
  p.response_hours != null && `<span class="tag tag-meta">⏱ ${esc(p.response_hours < 1 ? t("pro.replies_under_1h")
    : tp("pro.replies_in_h", Math.round(p.response_hours)))}</span>`,
  p.response_rate != null && `<span class="tag tag-meta">💬 ${esc(t("pro.reply_rate", { pct: fmtNum(p.response_rate) }))}</span>`,
].filter(Boolean).join("");
const rating = (p) => p.rating_count
  ? `${stars(p.rating_avg)} <span class="muted">${fmtNum(p.rating_avg, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} (${fmtNum(p.rating_count)})</span>`
  : `<span class="muted">${esc(t("pro.no_reviews"))}</span>`;
const availBadge = (p) => `<span class="avail-badge${p.is_available ? " on" : ""}"><span class="avail-dot${p.is_available ? " on" : ""}"></span>${esc(p.is_available ? t("availability.available") : t("availability.busy"))}</span>`;

// ── Map page mode ──
export const prosMode = {
  key: "pros", kind: "pro",
  get label() { return t("index.active_pros"); },
  unit: (n) => tp("count.pro_word", n),
  get extraOptions() {
    return `<option value="">${esc(t("index.any_rating"))}</option>` + [3, 4, 4.5].map(r =>
      `<option value="${r}">★ ${esc(t("index.rating_or_more", { r: fmtNum(r) }))}</option>`).join("");
  },
  items: [],
  async load() {
    const list = await api.get("/contractors", { limit: 1000 });
    this.items = list.map(p => ({ ...p, category: p.categories[0] || "other" }));
  },
  match(p, f) {
    if (f.category && !p.categories.includes(f.category)) return false;
    if (f.extra && p.rating_avg < +f.extra) return false;
    if (f.onlyAvailable && !p.is_available) return false;
    if (f.text && !`${p.name} ${p.headline} ${p.bio} ${p.district ?? ""}`.toLowerCase().includes(f.text)) return false;
    return true;
  },
  card(p) {
    return `<div class="pro-card"><span class="avatar">${esc(initials(p.name))}</span><div class="body">
      <div class="card-top"><div class="card-title"><span class="avail-dot${p.is_available ? " on" : ""}" title="${esc(p.is_available ? t("availability.available") : t("availability.busy"))}" style="margin-right:6px"></span>${esc(p.name)}</div>
        <div class="row" style="gap:6px;align-items:center">${favBtnHtml("contractor", p.id)}<div class="card-price">${p.hourly_rate_cents != null ? `${money(p.hourly_rate_cents)}/h` : ""}</div></div></div>
      <div style="font-size:12px;margin-bottom:6px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">${rating(p)}${availBadge(p)}</div>
      <div class="card-tags">${fast(p)}${catTags(p.categories.slice(0, 3))}${p.district ? `<span class="tag tag-dist">📍 ${esc(p.district)}</span>` : ""}</div>
      ${p.headline ? `<p class="card-desc">${esc(p.headline)}</p>` : ""}
      ${p._km != null ? `<div class="card-date">${esc(t("index.distance_km", { km: km(p._km) }))}</div>` : ""}
      <div class="card-actions">${writeBtn(p)}</div></div></div>`;
  },
  detail(p) {
    return `<div class="detail-cat">${icon("profesionales", 20)}<span>${esc(t("pro.label"))}</span></div>
      <div class="row" style="justify-content:space-between;align-items:flex-start;gap:8px"><h2 class="detail-title" style="flex:1">${esc(p.name)}</h2>${favBtnHtml("contractor", p.id)}</div>
      <div style="margin-bottom:10px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">${rating(p)}${availBadge(p)}</div>
      ${p.headline ? `<p class="detail-desc" style="margin-bottom:10px;color:var(--text)">${esc(p.headline)}</p>` : ""}
      ${p.bio ? `<p class="detail-desc">${esc(p.bio.slice(0, 280))}${p.bio.length > 280 ? "…" : ""}</p>` : ""}
      <div class="detail-meta">${catTags(p.categories)}
        ${p.district ? `<span class="tag tag-dist">📍 ${esc(p.district)}</span>` : ""}
        <span class="tag tag-meta">🎯 ${p.service_radius_km} km</span>
        ${p.jobs_completed ? `<span class="tag tag-meta">✅ ${esc(count("count.job_done", p.jobs_completed))}</span>` : ""}${replyTags(p)}</div>
      <div class="detail-actions">${writeBtn(p, "btn-primary")}<a class="btn btn-ghost" href="contractor.html?id=${p.id}">${esc(t("index.view_profile"))}</a>
        <button class="btn btn-ghost btn-sm" data-act="center">${esc(t("index.center_map"))}</button></div>`;
  },
  async action() {},
};

// ── Profile page ──
export async function initContractorPage() {
  const id = +new URLSearchParams(location.search).get("id");
  await loadMe();
  await loadFavoriteIds();
  onAuthChange(() => render());
  await render();
  hideLoading();

  async function render() {
    const me = getUser();
    const own = me && me.role === "contractor" && (!id || me.id === id);
    let profile = null;
    try {
      profile = own ? await api.get("/contractors/me") : id ? await api.get(`/contractors/${id}`) : null;
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) return errorState($("#content"), e, render);
    }
    if (!profile && !own) {
      $("#content").innerHTML = `<div class="empty"><div class="empty-icon">${icon("profesionales", 64)}</div><div class="empty-txt">${esc(t("pro.not_found"))}</div></div>`;
      return;
    }
    document.title = `${profile?.name || me.name} — ObraMap`;
    miniMap?.remove(); miniMap = null;
    $("#content").innerHTML = (profile ? viewHtml(profile, own) : "") + (own ? editHtml(profile) : "")
      + `<div id="reviewsSlot"></div>`;
    if (profile) drawMap(profile);
    if (own) wireEdit(profile);
    if (profile) {
      import("./reviews.js").then(m => m.renderReviews($("#reviewsSlot"), profile.id));
      $("#reportProBtn")?.addEventListener("click", () =>
        openReportModal({ targetType: "profile", targetId: profile.id, title: profile.name }));
      for (const b of document.querySelectorAll("[data-set-avail]")) {
        b.addEventListener("click", () => busy(b, async () => {
          try {
            await api.patch("/contractors/me/availability", { available: b.dataset.setAvail === "1" });
            toast(b.dataset.setAvail === "1" ? t("availability.available") : t("availability.busy"), "success");
            await render();
          } catch (err) { toastError(err); }
        }));
      }
    }
  }
}

function viewHtml(p, own) {
  const me = getUser();
  return `<div class="panel">
    <div class="row" style="align-items:flex-start;gap:16px">
      <span class="avatar" style="width:64px;height:64px;font-size:24px">${esc(initials(p.name))}</span>
      <div style="flex:1;min-width:200px">
        <h1 class="h1">${esc(p.name)}</h1>
        ${p.headline ? `<p style="margin-bottom:6px">${esc(p.headline)}</p>` : ""}
        <div style="margin-bottom:10px;display:flex;align-items:center;gap:10px;flex-wrap:wrap">${rating(p)}${availBadge(p)}</div>
        <div class="chips">${catTags(p.categories)}</div>
        ${own ? `<div class="avail-toggle" id="availToggle">
          <button type="button" class="btn btn-sm ${p.is_available ? "btn-primary" : "btn-ghost"}" data-set-avail="1">🟢 ${esc(t("availability.available"))}</button>
          <button type="button" class="btn btn-sm ${!p.is_available ? "btn-primary" : "btn-ghost"}" data-set-avail="0">⚪ ${esc(t("availability.busy"))}</button>
          <span class="hint" style="width:100%">${esc(t("availability.hint"))}</span>
        </div>` : ""}
      </div>
      <div class="row" style="gap:6px;align-items:center">
        ${!own ? favBtnHtml("contractor", p.id) : ""}
        ${own ? `<span class="tag tag-meta">${esc(t("pro.public_profile"))}</span>` : writeBtn(p, "btn-primary")}
        ${!own && me && me.id !== p.id ? `<button class="btn btn-ghost btn-sm" type="button" id="reportProBtn">⚑ ${esc(t("report.title"))}</button>` : ""}
      </div>
    </div>
    <div class="grid2" style="margin-top:18px">
      <div>
        ${p.bio ? `<p class="detail-desc">${esc(p.bio)}</p>` : `<p class="muted">${esc(t("pro.no_bio"))}</p>`}
        <div class="detail-meta">
          ${p.district ? `<span class="tag tag-dist">📍 ${esc(p.district)}</span>` : ""}
          <span class="tag tag-meta">🎯 ${esc(t("pro.works_up_to", { km: fmtNum(p.service_radius_km) }))}</span>
          ${p.hourly_rate_cents != null ? `<span class="tag tag-meta">💶 ${money(p.hourly_rate_cents)}/h</span>` : ""}
          ${p.years_experience != null ? `<span class="tag tag-meta">🛠 ${esc(count("count.year", p.years_experience))}</span>` : ""}
          <span class="tag tag-meta">✅ ${esc(count("count.job_completed", p.jobs_completed))}</span>
          ${replyTags(p)}
        </div>
      </div>
      <div id="miniMap" class="mini-map"></div>
    </div>
    ${p.photos.length ? `<h2 class="h2">${esc(t("pro.works_done"))}</h2><div class="photos">${p.photos.map(src =>
      `<a href="${esc(src)}" target="_blank" rel="noopener"><img src="${esc(src)}" alt="${esc(t("pro.work_of", { name: p.name }))}" loading="lazy"></a>`).join("")}</div>` : ""}
  </div>`;
}

let miniMap = null;
function drawMap(p) {
  miniMap?.remove();
  const m = miniMap = L.map("miniMap", { zoomControl: false, scrollWheelZoom: false }).setView([p.lat, p.lng], 12);
  addTiles(m);
  const c = L.circle([p.lat, p.lng], { radius: p.service_radius_km * 1000, color: "#f5a623", weight: 1, fillOpacity: .08 }).addTo(m);
  m.fitBounds(c.getBounds(), { padding: [10, 10] });
}

function editHtml(p) {
  const sel = new Set(p?.categories || []);
  return `<h2 class="h2">${esc(p ? t("pro.edit_profile") : t("pro.create_profile"))}</h2>
  <form class="panel" id="profileForm" novalidate>
    <div class="fg"><label class="fl" for="eHead">${esc(t("pro.headline"))}</label><input class="fi" id="eHead" maxlength="120" value="${esc(p?.headline || "")}" placeholder="${esc(t("pro.headline_ph"))}"></div>
    <div class="fg"><label class="fl" for="eBio">${esc(t("pro.bio"))}</label><textarea class="fi" id="eBio" rows="4" data-limit="pro_bio">${esc(p?.bio || "")}</textarea></div>
    <div class="fg"><span class="fl">${esc(t("pro.categories"))}</span><div class="chips">${Object.keys(CATEGORIES).map(k =>
      `<label class="chip-check"><input type="checkbox" name="cat" value="${k}"${sel.has(k) ? " checked" : ""}>${catLabel(k)}</label>`).join("")}</div></div>
    <div class="fg"><label class="fl" for="eAddr">${esc(t("pro.base_address"))}</label><input class="fi" id="eAddr" value="${esc(p?.base_address || "")}" placeholder="${esc(t("post.address_ph"))}"><div class="hint" id="eAddrHint">${esc(p ? `✓ ${t("pro.loc_saved")}` : t("pro.address_hint"))}</div></div>
    <div class="form-row">
      <div class="fg"><label class="fl" for="eRadius">${esc(t("pro.radius"))}</label><input class="fi" id="eRadius" type="number" min="1" max="50" value="${p?.service_radius_km ?? 10}"></div>
      <div class="fg"><label class="fl" for="eRate">${esc(t("pro.hourly"))}</label><input class="fi" id="eRate" type="number" min="0" step="1" value="${p?.hourly_rate_cents != null ? p.hourly_rate_cents / 100 : ""}"></div>
    </div>
    <div class="fg"><label class="fl" for="eYears">${esc(t("pro.years"))}</label><input class="fi" id="eYears" type="number" min="0" max="70" value="${p?.years_experience ?? ""}"></div>
    <div class="mf" style="margin-top:6px"><button class="btn btn-primary" type="submit">${esc(t("pro.save_profile"))}</button></div>
  </form>
  ${p ? `<h2 class="h2">${esc(t("pro.work_photos", { n: p.photos.length, max: 8 }))}</h2>
  <div class="panel"><div class="photos" id="photoGrid">${p.photos.map(src => `<div style="position:relative"><img src="${esc(src)}" alt="">
      <button class="btn btn-danger btn-sm" style="position:absolute;top:6px;right:6px;background:#000a" data-del="${esc(src.split("/").pop())}" aria-label="${esc(t("photos.delete"))}">✕</button></div>`).join("")}</div>
    <label class="btn btn-ghost" style="margin-top:12px">📷 ${esc(t("photos.add"))}<input type="file" id="photoInput" accept="image/jpeg,image/png,image/webp" hidden></label>
    <span class="hint">${esc(t("photos.formats"))}</span></div>` : ""}`;
}

function wireEdit(p) {
  let loc = p ? { lat: p.lat, lng: p.lng, district: p.district } : null;
  const hint = $("#eAddrHint");
  attachAddressAutocomplete($("#eAddr"), (r) => {
    loc = r;
    hint.textContent = r ? `✓ ${t("post.loc_found")}${r.district ? ` · ${r.district}` : ""}` : t("pro.address_hint");
  });
  $("#profileForm").addEventListener("submit", (e) => {
    e.preventDefault();
    busy(e.submitter, async () => {
      const cats = [...document.querySelectorAll("input[name=cat]:checked")].map(i => i.value);
      if (!cats.length) return toast(t("pro.need_category"), "error");
      if (!loc) return toast(t("pro.need_address"), "error");
      try {
        await api.put("/contractors/me", {
          headline: $("#eHead").value.trim(), bio: $("#eBio").value.trim(), categories: cats,
          base_address: $("#eAddr").value.trim(), district: loc.district || null, lat: loc.lat, lng: loc.lng,
          service_radius_km: +$("#eRadius").value || 10, hourly_rate_cents: toCents($("#eRate").value),
          years_experience: $("#eYears").value === "" ? null : +$("#eYears").value,
        });
        toast(t("pro.saved"), "success");
        location.reload();
      } catch (err) { toastError(err); }
    });
  });
  $("#photoInput")?.addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) return toast(t("errors.photo_too_big"), "error");
    const fd = new FormData();
    fd.append("file", file);
    try {
      await api.upload("/contractors/me/photos", fd);
      toast(t("photos.added"), "success");
      location.reload();
    } catch (err) { toastError(err); }
  });
  $("#photoGrid")?.addEventListener("click", (e) => {
    const b = e.target.closest("[data-del]");
    if (!b || !confirm(t("photos.delete_confirm"))) return;
    busy(b, async () => {
      try { await api.del(`/contractors/me/photos/${encodeURIComponent(b.dataset.del)}`); location.reload(); }
      catch (err) { toastError(err); }
    });
  });
}

