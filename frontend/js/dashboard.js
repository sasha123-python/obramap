// dashboard.html controller: client → my jobs + quotes + reviews;
// contractor → my quotes + mark work done. Free platform: no payments.
import { api } from "./api.js";
import { accountHtml, bindAccount } from "./account.js";
import { getUser, loadMe, onAuthChange, openAuth } from "./auth.js";
import { favBtnHtml, loadFavoriteIds } from "./favorites.js";
import { t } from "./i18n.js";
import { acceptQuote, quoteTag, quotesHtml, withdrawQuote } from "./quotes.js";
import * as reviews from "./reviews.js";
import {
  $, busy, catLabel, categoryOptions, closeModal, count, createPhotoPicker, errorState, esc, fmtDate,
  hideLoading, icon, money, openLightbox, openModal, statusLabel, toCents, toast, toastError,
} from "./ui.js";

export async function initDashboard() {
  await loadMe();
  onAuthChange(render);
  await render();
  hideLoading();
}

async function render() {
  const u = getUser();
  const box = $("#content");
  if (!u) {
    box.innerHTML = `<div class="empty"><div class="empty-icon">🔒</div><div class="empty-txt">${esc(t("dash.login_needed"))}</div>
      <button class="btn btn-primary" style="margin-top:14px" id="dashLogin">${esc(t("nav.login"))}</button></div>`;
    $("#dashLogin").onclick = () => openAuth("login");
    return;
  }
  box.innerHTML = `<h1 class="h1">${esc(t("dash.hello", { name: u.name.split(" ")[0] }))}</h1>
    <p class="muted">${esc(u.role === "client" ? t("dash.sub_client") : t("dash.sub_pro"))}</p>
    <div id="dashBody"><div class="spin" style="margin:30px auto"></div></div>
    <section id="favoritos" style="margin-top:28px"><h2 class="h2">★ ${esc(t("fav.title"))}</h2><div id="favSlot"><div class="spin" style="margin:18px auto"></div></div></section>
    <div id="accountSlot">${accountHtml(u)}</div>`;
  bindAccount($("#accountSlot"));
  try {
    await loadFavoriteIds();
    await Promise.all([u.role === "client" ? renderClient() : renderPro(), renderFavorites(u)]);
  } catch (e) { errorState($("#dashBody"), e, render); }
  if (location.hash === "#cuenta") $("#cuenta")?.scrollIntoView({ block: "start" });
  if (location.hash === "#favoritos") $("#favoritos")?.scrollIntoView({ block: "start" });
}

async function renderFavorites(u) {
  const slot = $("#favSlot");
  if (!slot) return;
  try {
    const data = await api.get("/favorites");
    if (u.role === "client") {
      const list = data.contractors || [];
      if (!list.length) {
        slot.innerHTML = `<div class="panel"><p class="muted">${esc(t("fav.empty"))}</p></div>`;
        return;
      }
      slot.innerHTML = list.map(p => `<div class="list-item">
        <div class="grow">
          <div class="row" style="gap:8px;align-items:center">
            <span class="avail-dot${p.is_available ? " on" : ""}"></span>
            <a class="card-title" href="contractor.html?id=${p.id}" style="font-size:15px">${esc(p.name)}</a>
          </div>
          ${p.headline ? `<div class="muted" style="font-size:12px;margin-top:3px">${esc(p.headline)}</div>` : ""}
          <div class="row" style="gap:6px;margin-top:6px">${p.district ? `<span class="tag tag-dist">📍 ${esc(p.district)}</span>` : ""}
            <span class="avail-badge${p.is_available ? " on" : ""}">${esc(p.is_available ? t("availability.available") : t("availability.busy"))}</span></div>
        </div>
        <div class="actions">${favBtnHtml("contractor", p.id)}<a class="btn btn-ghost btn-sm" href="contractor.html?id=${p.id}">${esc(t("index.view_profile"))}</a></div>
      </div>`).join("");
    } else {
      const list = data.jobs || [];
      if (!list.length) {
        slot.innerHTML = `<div class="panel"><p class="muted">${esc(t("fav.empty"))}</p></div>`;
        return;
      }
      slot.innerHTML = list.map(j => `<div class="list-item">
        ${j.photos?.[0] ? `<img src="${esc(j.photos[0].thumb_url)}" alt="" loading="lazy" style="width:52px;height:52px;object-fit:cover;border-radius:8px;border:1px solid var(--border)">` : ""}
        <div class="grow">
          <div class="row" style="gap:6px"><span class="tag tag-cat">${catLabel(j.category)}</span>${j.district ? `<span class="tag tag-dist">📍 ${esc(j.district)}</span>` : ""}</div>
          <div class="card-title" style="margin-top:4px">${esc(j.title)}</div>
          <div class="muted" style="font-size:12px">${fmtDate(j.created_at)}</div>
        </div>
        <div class="actions"><div class="card-price">${money(j.budget_cents)}</div>${favBtnHtml("job", j.id)}<a class="btn btn-ghost btn-sm" href="./">🗺</a></div>
      </div>`).join("");
    }
  } catch (e) { errorState(slot, e, () => renderFavorites(u)); }
}

document.addEventListener("obramap:fav-change", () => {
  const u = getUser();
  if (u && $("#favSlot")) renderFavorites(u);
});

// ── client ──
async function renderClient() {
  const [jobs] = await Promise.all([api.get("/jobs/mine"), reviews.loadMine()]);
  const body = $("#dashBody");
  if (!jobs.length) {
    body.innerHTML = `<div class="empty"><div class="empty-icon">${icon("obras", 64)}</div><div class="empty-txt">${esc(t("dash.no_jobs"))}</div>
      <a class="btn btn-primary" style="margin-top:14px" href="./">${esc(t("dash.post_on_map"))}</a></div>`;
    return;
  }
  body.innerHTML = `<h2 class="h2">${esc(t("dash.my_jobs", { n: jobs.length }))}</h2>` + jobs.map(jobHtml).join("");
  body.onclick = async (e) => {
    const t = e.target;
    const tog = t.closest("[data-toggle]");
    if (tog) return toggleQuotes(+tog.dataset.toggle, jobs.find(j => j.id === +tog.dataset.toggle));
    if (t.closest("[data-accept]")) { if (await acceptQuote(t.closest("[data-accept]"))) render(); return; }
    const act = t.closest("[data-job-act]");
    if (act) busy(act, async () => { if (await clientJobAction(act.dataset.jobAct, +act.dataset.job)) render(); });
    const ed = t.closest("[data-edit-job]");
    if (ed) {
      const j = jobs.find(x => x.id === +ed.dataset.editJob);
      if (j) openEditJobModal(j, render);
      return;
    }
    const thumb = t.closest("[data-thumb-job]");
    if (thumb) {
      const j = jobs.find(x => x.id === +thumb.dataset.thumbJob);
      if (j?.photos?.length) openLightbox(j.photos, +thumb.dataset.thumbIdx || 0);
      return;
    }
    const rev = t.closest("[data-review]");
    if (rev) reviews.openReviewModal(+rev.dataset.review, render);
  };
  const hash = location.hash.match(/^#job-(\d+)$/);
  if (hash) {
    const j = jobs.find(x => x.id === +hash[1]);
    if (j) { await toggleQuotes(j.id, j); document.getElementById(`job-${j.id}`)?.scrollIntoView({ block: "start" }); }
  }
}

async function clientJobAction(act, jobId) {
  try {
    if (act === "confirm") {
      if (!confirm(t("dash.confirm_done_q"))) return false;
      await api.post(`/jobs/${jobId}/confirm`);
      toast(t("dash.confirmed"), "success");
      return true;
    }
    if (act === "cancel") {
      if (!confirm(t("dash.cancel_q"))) return false;
      await api.post(`/jobs/${jobId}/cancel`);
      toast(t("dash.cancelled"));
      return true;
    }
  } catch (e) { toastError(e); }
  return false;
}

function progressHtml(j) {
  if (j.status !== "in_progress") return "";
  return `<div class="contact-box" style="margin-top:10px"><div class="row" style="justify-content:space-between">
    <span class="muted">${esc(j.work_done_at ? `🔨 ${t("dash.pro_marked_done")}` : t("dash.in_progress_hint"))}</span>
    <div class="row" style="gap:6px">
      <a class="btn btn-ghost btn-sm" href="messages.html?job=${j.id}">💬 ${esc(t("dash.chat"))}</a>
      <button class="btn btn-primary btn-sm" data-job-act="confirm" data-job="${j.id}">${esc(t("dash.confirm_done"))}</button>
      ${!j.work_done_at ? `<button class="btn btn-ghost btn-sm" data-job-act="cancel" data-job="${j.id}">${esc(t("common.cancel"))}</button>` : ""}
    </div></div></div>`;
}

function jobHtml(j) {
  const thumbs = j.photos?.length
    ? `<div class="dash-thumbs">${j.photos.map((p, i) =>
        `<img src="${esc(p.thumb_url)}" alt="" loading="lazy" data-thumb-job="${j.id}" data-thumb-idx="${i}">`).join("")}</div>`
    : "";
  return `<div class="panel" id="job-${j.id}" style="margin-bottom:12px">
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <div style="flex:1;min-width:220px">
        <div class="row" style="gap:6px;margin-bottom:6px"><span class="tag tag-st-${j.status}">${esc(statusLabel(j.status))}</span>
          <span class="tag tag-cat">${catLabel(j.category)}</span>${j.district ? `<span class="tag tag-dist">📍 ${esc(j.district)}</span>` : ""}</div>
        <div class="card-title" style="font-size:16px">${esc(j.title)}</div>
        <div class="muted" style="font-size:12px;margin-top:4px">${esc(j.address)} · ${esc(t("index.published_on", { date: fmtDate(j.created_at) }))}</div>
        ${thumbs}
      </div>
      <div class="job-side"><div class="card-price" style="font-size:16px">${money(j.budget_cents)}</div>
        <div class="row" style="gap:6px;justify-content:flex-end">
          ${j.status === "open" ? `<button class="btn btn-ghost btn-sm" data-edit-job="${j.id}">${esc(t("dash.edit"))}</button>` : ""}
          <button class="btn btn-ghost btn-sm" data-toggle="${j.id}">${esc(t("dash.quotes"))}${j.quotes_count ? ` (${j.quotes_count})` : ""}</button>
        </div></div>
    </div>
    ${progressHtml(j)}
    ${j.status === "completed" ? reviews.reviewSlotHtml(j) : ""}
    <div id="quotes-${j.id}" hidden></div>
  </div>`;
}

function openEditJobModal(job, onSaved) {
  let ov = $("#editJobOverlay");
  if (!ov) {
    document.body.insertAdjacentHTML("beforeend", `
    <div class="overlay" id="editJobOverlay" role="dialog" aria-modal="true" aria-label="${esc(t("post.edit_modal"))}">
      <form class="modal modal-wide" id="editJobForm" novalidate>
        <div class="modal-title">${t("post.edit_html")}</div>
        <div class="fg"><label class="fl" for="eTitle">${esc(t("post.title"))}</label><input class="fi" id="eTitle" maxlength="120" required></div>
        <div class="fg"><label class="fl" for="eDesc">${esc(t("post.desc"))}</label><textarea class="fi" id="eDesc" rows="3" data-limit="job_description" required></textarea></div>
        <div class="form-row">
          <div class="fg"><label class="fl" for="eCat">${esc(t("post.category"))}</label><select class="fi" id="eCat"></select></div>
          <div class="fg"><label class="fl" for="eBudget">${esc(t("post.budget"))}</label><input class="fi" type="number" id="eBudget" min="0" step="1"><div class="hint">${esc(t("post.budget_hint"))}</div></div>
        </div>
        <div class="fg"><label class="fl" for="ePhone">${esc(t("post.phone"))}</label><input class="fi" id="ePhone" type="tel" maxlength="30"></div>
        <div class="fg"><label class="fl">${esc(t("post.photos"))}</label><div id="editJobPhotos"></div></div>
        <div class="mf">
          <button class="btn btn-ghost" type="button" data-close>${esc(t("common.close"))}</button>
          <button class="btn btn-primary" type="submit">${esc(t("post.save"))}</button>
        </div>
      </form>
    </div>`);
    ov = $("#editJobOverlay");
  }
  $("#eTitle").value = job.title;
  $("#eDesc").value = job.description;
  $("#eCat").innerHTML = categoryOptions(job.category);
  $("#eBudget").value = job.budget_cents != null ? Math.round(job.budget_cents / 100) : "";
  $("#ePhone").value = job.contact_phone || "";

  let photosChanged = false;
  createPhotoPicker($("#editJobPhotos"), {
    max: 5,
    initial: job.photos || [],
    onUpload: async (file) => {
      const fd = new FormData();
      fd.append("file", file);
      const ph = await api.upload(`/jobs/${job.id}/photos`, fd);
      photosChanged = true;
      toast(t("photos.added"), "success");
      return ph;
    },
    onDelete: async (pid) => {
      await api.del(`/jobs/${job.id}/photos/${pid}`);
      photosChanged = true;
      toast(t("photos.deleted"));
    },
    onReorder: async (ids) => {
      await api.put(`/jobs/${job.id}/photos/order`, { photo_ids: ids });
      photosChanged = true;
    },
  });

  const form = $("#editJobForm");
  form.onsubmit = (e) => {
    e.preventDefault();
    busy(e.submitter, async () => {
      try {
        await api.patch(`/jobs/${job.id}`, {
          title: $("#eTitle").value,
          description: $("#eDesc").value,
          category: $("#eCat").value,
          budget_cents: toCents($("#eBudget").value),
          contact_phone: $("#ePhone").value.trim() || null,
        });
        closeModal("editJobOverlay");
        toast(t("post.updated"), "success");
        onSaved();
      } catch (err) { toastError(err); }
    });
  };

  // Refresh dashboard if user modified photos and closed modal without submitting text changes
  const obs = new MutationObserver(() => {
    if (!ov.classList.contains("open")) {
      obs.disconnect();
      if (photosChanged) onSaved();
    }
  });
  obs.observe(ov, { attributes: true, attributeFilter: ["class"] });
  openModal("editJobOverlay");
}

async function toggleQuotes(jobId, job) {
  const slot = document.getElementById(`quotes-${jobId}`);
  if (!slot.hidden) { slot.hidden = true; return; }
  slot.hidden = false;
  slot.innerHTML = `<div class="spin" style="margin:14px auto"></div>`;
  try { slot.innerHTML = `<div style="margin-top:14px">${quotesHtml(job, await api.get(`/jobs/${jobId}/quotes`))}</div>`; }
  catch (e) { slot.innerHTML = ""; toastError(e); }
}

// ── contractor ──
async function renderPro() {
  const quotes = await api.get("/quotes/mine");
  const body = $("#dashBody");
  body.innerHTML = `<h2 class="h2">${esc(t("dash.my_quotes", { n: quotes.length }))}</h2>
    ${quotes.length ? quotes.map(q => `<div class="list-item">
      <div class="grow"><div class="row" style="gap:6px">${quoteTag(q.status)}<span class="tag tag-st-${q.job_status}">${esc(t("dash.job_status", { status: statusLabel(q.job_status) }))}</span></div>
        <div class="card-title" style="margin-top:6px">${esc(q.job_title)}</div>
        <div class="muted" style="font-size:12px">${fmtDate(q.created_at)}${q.days ? ` · ${esc(count("count.day", q.days))}` : ""}</div></div>
      <div class="actions" style="flex-direction:column;align-items:flex-end">
        <div class="card-price">${money(q.price_cents, true)}</div>
        ${q.status === "pending" ? `<button class="btn btn-ghost btn-sm" data-withdraw="${q.id}">${esc(t("dash.withdraw"))}</button>` : ""}
        ${q.status === "accepted" && q.job_status === "in_progress"
          ? `<button class="btn btn-primary btn-sm" data-done="${q.job_id}">${esc(t("dash.mark_done"))}</button>` : ""}
      </div></div>`).join("")
    : `<div class="empty"><div class="empty-icon">💶</div><div class="empty-txt">${esc(t("dash.no_quotes"))}</div>
       <a class="btn btn-primary" style="margin-top:14px" href="./">${esc(t("dash.find_jobs"))}</a></div>`}`;
  body.onclick = async (e) => {
    const w = e.target.closest("[data-withdraw]");
    if (w && await withdrawQuote(+w.dataset.withdraw)) return render();
    const d = e.target.closest("[data-done]");
    if (d) busy(d, async () => {
      if (!confirm(t("dash.mark_done_q"))) return;
      try {
        await api.post(`/jobs/${+d.dataset.done}/done`);
        toast(t("dash.marked_done"), "success");
        render();
      } catch (err) { toastError(err); }
    });
  };
}
