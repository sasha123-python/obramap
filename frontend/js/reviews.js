// Reviews: star input + modal (dashboard), list on the contractor profile.
import { api } from "./api.js";
import { t, tp } from "./i18n.js";
import { $, busy, closeModal, esc, fmtDate, openModal, stars, toast, toastError } from "./ui.js";

let reviewed = new Map(); // job_id -> review (mine)

export async function loadMine() {
  const list = await api.get("/reviews/mine");
  reviewed = new Map(list.map(r => [r.job_id, r]));
}

export function reviewSlotHtml(job) {
  const r = reviewed.get(job.id);
  return `<div class="contact-box" style="margin-top:10px">${r
    ? `${esc(t("review.yours"))} ${stars(r.rating)} ${r.comment ? `<span class="muted">· ${esc(r.comment)}</span>` : ""}`
    : `<div class="row" style="justify-content:space-between"><span class="muted">${esc(t("review.how_was_it"))}</span>
       <button class="btn btn-primary btn-sm" data-review="${job.id}">⭐ ${esc(t("review.rate_pro"))}</button></div>`}</div>`;
}

let currentJob = null, rating = 0, onDone = null;

function drawStars() {
  $("#rStars").innerHTML = [1, 2, 3, 4, 5].map(n =>
    `<button type="button" role="radio" aria-checked="${n === rating}" aria-label="${esc(tp("count.star", n))}" data-n="${n}" class="${n <= rating ? "on" : ""}">★</button>`).join("");
}

export function openReviewModal(jobId, done) {
  currentJob = jobId; rating = 0; onDone = done;
  $("#rText").value = "";
  drawStars();
  openModal("reviewOverlay");
}

const form = document.getElementById("reviewForm");
if (form) {
  $("#rStars").addEventListener("click", (e) => {
    const b = e.target.closest("[data-n]");
    if (b) { rating = +b.dataset.n; drawStars(); }
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!rating) return toast(t("review.pick_stars"), "error");
    busy(e.submitter, async () => {
      try {
        await api.post(`/jobs/${currentJob}/review`, { rating, comment: $("#rText").value });
        closeModal("reviewOverlay");
        toast(t("review.thanks"), "success");
        onDone?.();
      } catch (err) { toastError(err); }
    });
  });
}

export async function renderReviews(el, contractorId) {
  try {
    const list = await api.get(`/contractors/${contractorId}/reviews`);
    el.innerHTML = `<h2 class="h2">${esc(t("review.title", { n: list.length }))}</h2>` + (list.length
      ? list.map(r => `<div class="list-item"><div class="grow">
          <div class="row">${stars(r.rating)} <b>${esc(r.client_name)}</b><span class="muted">· ${esc(r.job_title)} · ${fmtDate(r.created_at)}</span></div>
          ${r.comment ? `<p class="detail-desc" style="margin:6px 0 0">${esc(r.comment)}</p>` : ""}</div></div>`).join("")
      : `<p class="muted">${esc(t("review.none"))}</p>`);
  } catch (e) { toastError(e); }
}
