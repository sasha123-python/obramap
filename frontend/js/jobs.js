// Index page controller: loads data once, filters on the client (no request per click),
// renders the sidebar list, map markers and the detail panel. Modes: jobs / pros.
import { api } from "./api.js";
import { getUser, loadMe, onAuthChange, requireAuth } from "./auth.js";
import { favBtnHtml, loadFavoriteIds } from "./favorites.js";
import { t } from "./i18n.js";
import { createMap } from "./map.js";
import {
  $, $$, CATEGORIES, attachAddressAutocomplete, bindGallery, busy, catLabel, categoryOptions, closeModal,
  createPhotoPicker, debounce, errorState, esc, fmtDate, haversineKm, hideLoading, icon, initFilterScroll, initSheet,
  money, openModal, openReportModal, plural, renderGalleryHtml, revealPill, toCents, toast, toastError,
} from "./ui.js";

// ── Jobs mode ──
export const jobsMode = {
  key: "jobs", kind: "job",
  get label() { return t("index.active_jobs"); },
  get unit() { return [t("index.job_one"), t("index.job_many")]; },
  get extraOptions() {
    return `<option value="">${esc(t("index.any_budget"))}</option><option value="50000">≥ 500 €</option>
    <option value="200000">≥ 2.000 €</option><option value="1000000">≥ 10.000 €</option>`;
  },
  items: [],
  async load() { this.items = await api.get("/jobs", { limit: 1000 }); },
  match(j, f) {
    if (f.category && j.category !== f.category) return false;
    if (f.extra && (j.budget_cents ?? 0) < +f.extra) return false;
    if (f.text && !`${j.title} ${j.description} ${j.district ?? ""}`.toLowerCase().includes(f.text)) return false;
    return true;
  },
  card(j) {
    const thumb = j.photos?.[0]
      ? `<div class="card-thumb-wrap"><img src="${esc(j.photos[0].thumb_url)}" alt="" loading="lazy" decoding="async">${j.photos.length > 1 ? `<span class="card-thumb-cnt">📷 ${j.photos.length}</span>` : ""}</div>`
      : "";
    const inner = `<div class="card-top"><div class="card-title">${esc(j.title)}</div><div class="row" style="gap:6px;align-items:center">${favBtnHtml("job", j.id)}<div class="card-price">${money(j.budget_cents)}</div></div></div>
      <div class="card-tags"><span class="tag tag-cat">${catLabel(j.category)}</span>${j.district ? `<span class="tag tag-dist">📍 ${esc(j.district)}</span>` : ""}</div>
      <p class="card-desc">${esc(j.description)}</p>
      <div class="card-date">${esc(t("index.published_on", { date: fmtDate(j.created_at) }))}${j._km != null ? ` · ${esc(t("index.distance_km", { km: j._km.toFixed(1) }))}` : ""}</div>`;
    return thumb ? `<div class="card-with-thumb">${thumb}<div class="card-body">${inner}</div></div>` : inner;
  },
  detail(j) {
    const u = getUser();
    const owner = u && u.id === j.owner_id, pro = u?.role === "contractor";
    let actions = "";
    if (owner) {
      actions = `<div class="btn-pair"><a class="btn btn-ghost" href="dashboard.html#job-${j.id}">${icon("mi-panel")} ${esc(t("index.view_quotes_panel"))}</a>
        <a class="btn btn-ghost" href="messages.html?job=${j.id}">${icon("mensajes")} ${esc(t("nav.messages"))}</a></div>
        <button class="btn btn-danger" data-act="delete">${esc(t("index.delete_job"))}</button>`;
    } else if (pro) {
      actions = `<button class="btn btn-primary" data-act="quote">${esc(t("index.send_quote"))}</button>
        <button class="btn btn-ghost" data-chat-job="${j.id}">${icon("mensajes")} ${esc(t("nav.messages"))}</button>
        <button class="btn btn-ghost" data-act="contact">${esc(t("index.view_contact"))}</button>`;
    } else if (!u) {
      actions = `<button class="btn btn-primary" data-act="login-pro">${esc(t("index.login_pro_quote"))}</button>
        <button class="btn btn-ghost" data-chat-job="${j.id}" data-job-owner="${j.owner_id}">${icon("mensajes")} ${esc(t("nav.messages"))}</button>`;
    } else {
      actions = `<p class="muted">${esc(t("index.only_pros_quote"))}</p>`;
    }
    return `<div class="detail-cat">${catLabel(j.category, 20)}</div>
      <div class="row" style="justify-content:space-between;align-items:flex-start;gap:8px"><h2 class="detail-title" style="flex:1">${esc(j.title)}</h2>${favBtnHtml("job", j.id)}</div>
      <div class="detail-price">${money(j.budget_cents)} ${j.budget_cents != null ? `<small>${esc(t("index.budget_lbl"))}</small>` : ""}</div>
      ${renderGalleryHtml(j.photos)}
      <p class="detail-desc">${esc(j.description)}</p>
      <div class="detail-meta">
        ${j.district ? `<span class="tag tag-dist">📍 ${esc(j.district)}</span>` : ""}
        <span class="tag tag-meta">📅 ${fmtDate(j.created_at, { day: "numeric", month: "long" })}</span>
        <span class="tag tag-meta">👤 ${esc(j.owner_name)}</span>
      </div>
      <div id="contactSlot"></div>
      <div class="detail-actions">${actions}
        ${!owner && u ? `<button class="btn btn-ghost btn-sm" data-act="report">${esc(t("index.report_job"))}</button>` : ""}
        <button class="btn btn-ghost btn-sm" data-act="center">${esc(t("index.center_map"))}</button></div>`;
  },
  async action(act, j, ctx) {
    if (act === "login-pro") {
      const u = await requireAuth("register");
      if (u.role !== "contractor") toast("Tu cuenta es de cliente: no puedes enviar presupuestos", "error");
      ctx.refreshDetail();
    }
    if (act === "contact") {
      const c = await api.get(`/jobs/${j.id}/contact`);
      $("#contactSlot").innerHTML = `<div class="contact-box" style="margin-bottom:12px">
        👤 ${esc(c.name)}<br>✉️ <a href="mailto:${esc(c.email)}">${esc(c.email)}</a>
        ${c.phone ? `<br>📞 <a href="tel:${esc(c.phone)}">${esc(c.phone)}</a>` : ""}<br>📍 ${esc(c.address)}</div>`;
    }
    if (act === "quote") {
      const { openQuoteModal } = await import("./quotes.js");
      openQuoteModal(j);
    }
    if (act === "report") {
      openReportModal({ targetType: "job", targetId: j.id, title: j.title });
    }
    if (act === "delete") {
      if (!confirm("¿Eliminar esta obra? No se puede deshacer.")) return;
      await api.del(`/jobs/${j.id}`);
      toast("Obra eliminada", "success");
      await ctx.reload();
      ctx.closeDetail();
    }
  },
};

// ── Page controller ──
export async function initIndexPage({ modes = [jobsMode] } = {}) {
  const byKey = Object.fromEntries(modes.map(m => [m.key, m]));
  const f = { category: "", text: "", radius: 0, near: null, extra: "", onlyAvailable: false };
  let mode = byKey[new URLSearchParams(location.search).get("mode")] || modes[0];
  let selected = null, cardEls = new Map(), visibleItems = [];

  $("#filters").insertAdjacentHTML("beforeend", Object.entries(CATEGORIES).map(([k, c]) =>
    `<button class="filter-btn" data-cat="${k}">${catLabel(k)}</button>`).join(""));
  initFilterScroll($("#filters"));
  const mapCtl = createMap("map", { onSelect: (kind, id) => select(id, { fromMap: true }) });
  const sheet = initSheet($("#sidebar"));
  if (modes.length < 2) $("#modeSeg").hidden = true;

  const ctx = {
    reload: async () => { await mode.load(); syncMarkers(); applyFilters(); },
    closeDetail, refreshDetail: () => selected && renderDetail(),
  };

  function syncMarkers() {
    mapCtl.setItems(mode.kind, mode.items);
    for (const m of modes) if (m !== mode) mapCtl.hideKind(m.kind);
  }

  function center() {
    if (f.near) return f.near;
    const c = mapCtl.map.getCenter();
    return { lat: c.lat, lng: c.lng };
  }

  function applyFilters() {
    const here = f.radius ? center() : null;
    visibleItems = [];
    for (const it of mode.items) {
      if (!mode.match(it, f)) continue;
      it._km = here ? haversineKm(here, it) : null;
      if (here && it._km > f.radius) continue;
      visibleItems.push(it);
    }
    if (here) visibleItems.sort((a, b) => a._km - b._km);
    mapCtl.setRadius(here ? [here.lat, here.lng] : null, f.radius);
    mapCtl.show(mode.kind, visibleItems.map(i => i.id));
    renderList();
    if (selected && !visibleItems.some(i => i.id === selected)) closeDetail();
  }

  function renderList() {
    $("#countNum").textContent = visibleItems.length;
    $("#countUnit").textContent = ` ${plural(visibleItems.length, ...mode.unit)}`;
    const box = $("#list");
    if (!visibleItems.length) {
      box.innerHTML = `<div class="empty"><div class="empty-icon">🔍</div><div class="empty-txt">No hay resultados con estos filtros.</div></div>`;
      cardEls = new Map();
      return;
    }
    box.innerHTML = visibleItems.map(it =>
      `<div class="job-card${it.id === selected ? " active" : ""}" data-id="${it.id}" tabindex="0">${mode.card(it)}</div>`).join("");
    cardEls = new Map($$(".job-card", box).map(el => [+el.dataset.id, el]));
  }

  function select(id, { fromMap = false } = {}) {
    if (selected != null) cardEls.get(selected)?.classList.remove("active");
    selected = id;
    const el = cardEls.get(id);
    el?.classList.add("active");
    if (fromMap) el?.scrollIntoView({ block: "nearest" });
    mapCtl.highlight(mode.kind, id);
    if (!fromMap) mapCtl.focus(mode.kind, id);
    renderDetail();
  }

  function renderDetail() {
    const it = mode.items.find(i => i.id === selected);
    if (!it) return closeDetail();
    $("#detailBody").innerHTML = mode.detail(it);
    if (mode.kind === "job" && it.photos?.length) {
      const u = getUser();
      bindGallery($("#detailBody"), it.photos, {
        onAdminDelete: u?.is_admin ? async (pid) => {
          await api.del(`/admin/job-photos/${pid}`);
          it.photos = it.photos.filter(p => p.id !== pid);
          toast("Foto eliminada", "success");
          renderList();
          renderDetail();
        } : null,
      });
    }
    $("#detail").classList.add("open");
    sheet.set("peek");
  }

  function closeDetail() {
    $("#detail").classList.remove("open");
    if (selected != null) cardEls.get(selected)?.classList.remove("active");
    mapCtl.highlight(mode.kind, null);
    selected = null;
  }

  async function setMode(key, { push = true } = {}) {
    mode = byKey[key] || modes[0];
    closeDetail();
    $$("#modeSeg button").forEach(b => b.classList.toggle("active", b.dataset.mode === mode.key));
    $("#listLabel").textContent = mode.label;
    $("#fExtra").innerHTML = mode.extraOptions;
    f.extra = "";
    const availWrap = $("#fAvailWrap");
    if (availWrap) {
      availWrap.hidden = mode.key !== "pros";
      if (mode.key !== "pros") { f.onlyAvailable = false; if ($("#fAvail")) $("#fAvail").checked = false; }
    }
    if (push) history.replaceState(null, "", mode === modes[0] ? location.pathname : `?mode=${mode.key}`);
    if (!mode.loaded) {
      $("#list").innerHTML = `<div class="empty"><div class="spin" style="margin:0 auto 10px"></div></div>`;
      try { await mode.load(); mode.loaded = true; }
      catch (e) { return errorState($("#list"), e, () => setMode(mode.key, { push: false })); } // not an endless spinner
    }
    syncMarkers();
    applyFilters();
  }

  // ── events (delegated; no network on click) ──
  $("#filters").addEventListener("click", (e) => {
    const b = e.target.closest(".filter-btn");
    if (!b) return;
    $$("#filters .filter-btn").forEach(x => {
      x.classList.toggle("active", x === b);
      x.setAttribute("aria-pressed", String(x === b));
    });
    revealPill($("#filters"), b); // the chosen category is never half-hidden
    f.category = b.dataset.cat;
    applyFilters();
  });
  $("#modeSeg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-mode]");
    if (b && b.dataset.mode !== mode.key) setMode(b.dataset.mode);
  });
  $("#fText").addEventListener("input", debounce((e) => { f.text = e.target.value.trim().toLowerCase(); applyFilters(); }, 200));
  $("#fRadius").addEventListener("change", (e) => { f.radius = +e.target.value || 0; applyFilters(); });
  $("#fExtra").addEventListener("change", (e) => { f.extra = e.target.value; applyFilters(); });
  $("#fAvail")?.addEventListener("change", (e) => { f.onlyAvailable = e.target.checked; applyFilters(); });
  $("#fNear").addEventListener("click", (e) => {
    const btn = e.currentTarget;
    if (f.near) { f.near = null; btn.classList.remove("active"); return applyFilters(); }
    if (!navigator.geolocation) return toast("Tu navegador no permite geolocalización", "error");
    navigator.geolocation.getCurrentPosition((p) => {
      f.near = { lat: p.coords.latitude, lng: p.coords.longitude };
      btn.classList.add("active");
      if (!f.radius) { f.radius = 3; $("#fRadius").value = "3"; }
      mapCtl.setMe(f.near.lat, f.near.lng);
      mapCtl.map.flyTo([f.near.lat, f.near.lng], 14, { duration: 0.6 });
      applyFilters();
    }, () => toast("No se pudo obtener tu ubicación", "error"), { timeout: 8000 });
  });
  // radius around the map centre follows the map (pure client-side recompute)
  mapCtl.map.on("moveend", debounce(() => { if (f.radius && !f.near) applyFilters(); }, 150));

  $("#list").addEventListener("click", (e) => {
    const c = e.target.closest(".job-card");
    if (c) select(+c.dataset.id);
  });
  $("#list").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.classList.contains("job-card")) select(+e.target.dataset.id);
  });
  $("#detailClose").addEventListener("click", closeDetail);
  $("#detail").addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]");
    if (!b) return;
    const it = mode.items.find(i => i.id === selected);
    if (b.dataset.act === "center") return mapCtl.focus(mode.kind, it.id, 16);
    busy(b, () => mode.action(b.dataset.act, it, ctx).catch(toastError));
  });

  setupPostJob(mapCtl, async (job) => {
    if (mode !== jobsMode) await setMode("jobs");
    jobsMode.items = [job, ...jobsMode.items.filter(j => j.id !== job.id)];
    syncMarkers(); applyFilters(); select(job.id);
  });

  onAuthChange((u) => {
    renderList();
    ctx.refreshDetail();
    if (u) import("./tour.js").then(m => m.maybeAutoStartTour("index"));
  });
  await loadMe();
  await loadFavoriteIds();
  await setMode(mode.key, { push: false });
  hideLoading();
  if (new URLSearchParams(location.search).has("post")) {
    history.replaceState(null, "", location.pathname);
    document.dispatchEvent(new CustomEvent("obramap:post"));
  } else {
    import("./tour.js").then(m => m.maybeAutoStartTour("index"));
  }
}

// ── Post a job ──
function setupPostJob(mapCtl, onCreated) {
  $("#pCat").innerHTML = categoryOptions("renovation");
  const photoPicker = $("#postPhotos") ? createPhotoPicker($("#postPhotos"), { max: 5 }) : null;
  let loc = null, picking = false;
  const hint = $("#pAddrHint");
  const setLoc = (l, how) => {
    loc = l;
    hint.textContent = l ? `✓ Ubicación ${how}${l.district ? ` · ${l.district}` : ""}` : "Escribe y elige una sugerencia, o haz clic en el mapa.";
    hint.style.color = l ? "var(--green)" : "";
  };
  // typing invalidates a suggestion, but not a point the user marked on the map
  attachAddressAutocomplete($("#pAddr"), (r) => { if (r || loc?.how !== "map") setLoc(r && { ...r, how: "suggest" }, "encontrada"); });

  hint.addEventListener("click", () => {
    if (loc) return;
    picking = true; closeModal("postOverlay");
    toast("Haz clic en el mapa para marcar la ubicación (Esc para cancelar)");
  });
  hint.style.cursor = "pointer";
  mapCtl.map.on("click", (e) => {
    if (!picking) return;
    picking = false;
    setLoc({ lat: e.latlng.lat, lng: e.latlng.lng, district: null, how: "map" }, "marcada en el mapa");
    openModal("postOverlay");
  });

  document.addEventListener("keydown", (e) => { if (e.key === "Escape") picking = false; });

  document.addEventListener("obramap:post", async () => {
    picking = false;
    const u = await requireAuth("register");
    if (u.role !== "client") return toast("Solo los clientes pueden publicar obras", "error");
    openModal("postOverlay");
  });

  $("#postForm").addEventListener("submit", (e) => {
    e.preventDefault();
    busy(e.submitter, async () => {
      if (!loc) return toast("Elige la dirección de la lista o márcala en el mapa", "error");
      try {
        const job = await api.post("/jobs", {
          title: $("#pTitle").value, description: $("#pDesc").value, category: $("#pCat").value,
          budget_cents: toCents($("#pBudget").value), address: $("#pAddr").value,
          district: loc.district || null, lat: loc.lat, lng: loc.lng,
          contact_phone: $("#pPhone").value.trim() || null,
        });
        const files = photoPicker ? photoPicker.getFiles() : [];
        job.photos = [];
        for (const file of files) {
          const fd = new FormData();
          fd.append("file", file);
          try { job.photos.push(await api.upload(`/jobs/${job.id}/photos`, fd)); }
          catch (err) { toastError(err); }
        }
        closeModal("postOverlay");
        e.target.reset(); setLoc(null); photoPicker?.reset();
        toast("¡Obra publicada!", "success");
        onCreated(job);
      } catch (err) { toastError(err); }
    });
  });
}

