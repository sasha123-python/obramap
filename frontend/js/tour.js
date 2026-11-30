// Game-like interactive spotlight tour (ES / EN / RU / CA). Zero dependencies, CSP-safe.
import { getUser } from "./auth.js";
import { t, tRaw } from "./i18n.js";
import { esc } from "./ui.js";

const STORAGE_PREFIX = "obramap_tour_done:";
let activeState = null;

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;

function storageKey(userId, tourKey) {
  return `${STORAGE_PREFIX}${userId}:${tourKey}`;
}

export function isTourDone(userId, tourKey) {
  try { return localStorage.getItem(storageKey(userId, tourKey)) === "1"; }
  catch { return false; }
}

export function markTourDone(userId, tourKey) {
  try { localStorage.setItem(storageKey(userId, tourKey), "1"); }
  catch { /* ignore */ }
}

function findTarget(selector) {
  if (!selector) return null;
  for (const part of selector.split(",")) {
    const el = document.querySelector(part.trim());
    if (el) {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) return el;
    }
  }
  return null;
}

function ensureVisible(el) {
  if (!el) return;
  // On mobile index page, expand bottom sheet if target is inside sidebar
  const sidebar = el.closest?.("#sidebar");
  if (sidebar && window.matchMedia("(max-width: 768px)").matches && sidebar.dataset.state === "peek") {
    sidebar.dataset.state = "half";
  }
  el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
}

function createDom() {
  let root = document.getElementById("tourRoot");
  if (root) return root;
  document.body.insertAdjacentHTML("beforeend", `
    <div class="tour-root" id="tourRoot" hidden>
      <div class="tour-backdrop" id="tourBackdrop"></div>
      <div class="tour-spot" id="tourSpot"></div>
      <div class="tour-tip" id="tourTip" role="dialog" aria-modal="true" aria-labelledby="tourTitle">
        <div class="tour-head">
          <span class="tour-step" id="tourStep"></span>
          <button type="button" class="tour-skip" id="tourSkip"></button>
        </div>
        <h3 class="tour-title" id="tourTitle"></h3>
        <p class="tour-body" id="tourBody"></p>
        <div class="tour-foot">
          <button type="button" class="btn btn-ghost btn-sm" id="tourBack"></button>
          <button type="button" class="btn btn-primary btn-sm" id="tourNext"></button>
        </div>
      </div>
    </div>`);
  return document.getElementById("tourRoot");
}

function positionCurrent() {
  if (!activeState) return;
  const { steps, idx, spot, tip } = activeState;
  const step = steps[idx];
  const el = findTarget(step.target);
  const vw = window.innerWidth, vh = window.innerHeight;
  const pad = 6;

  let rect;
  if (el) {
    const r = el.getBoundingClientRect();
    rect = {
      left: Math.max(4, r.left - pad),
      top: Math.max(4, r.top - pad),
      width: Math.min(vw - 8, r.width + pad * 2),
      height: Math.min(vh - 8, r.height + pad * 2),
    };
    spot.style.display = "block";
    spot.style.left = `${rect.left}px`;
    spot.style.top = `${rect.top}px`;
    spot.style.width = `${rect.width}px`;
    spot.style.height = `${rect.height}px`;
  } else {
    spot.style.display = "none";
    rect = { left: vw / 2 - 10, top: vh / 2 - 10, width: 20, height: 20 };
  }

  // Measure tooltip and clamp inside viewport (works on 375px & 1366px)
  const tipRect = tip.getBoundingClientRect();
  const tw = tipRect.width || Math.min(320, vw - 24);
  const th = tipRect.height || 160;
  const margin = 12;

  let top = rect.top + rect.height + margin;
  if (top + th > vh - margin) {
    top = rect.top - th - margin;
  }
  top = Math.max(margin, Math.min(vh - th - margin, top));

  let left = rect.left + rect.width / 2 - tw / 2;
  left = Math.max(margin, Math.min(vw - tw - margin, left));

  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

export function stopTour({ save = true } = {}) {
  if (!activeState) return;
  const { root, userId, tourKey, onKey, onRelayout } = activeState;
  if (save && userId) markTourDone(userId, tourKey);
  document.removeEventListener("keydown", onKey);
  window.removeEventListener("resize", onRelayout);
  window.removeEventListener("scroll", onRelayout, true);
  root.classList.remove("open");
  root.hidden = true;
  activeState = null;
}

export function startTour(tourKey = null) {
  const u = getUser();
  const page = document.body.dataset.page;
  const key = tourKey || (page === "admin" ? "admin" : u?.role === "contractor" ? "contractor" : "client");
  const rawSteps = tRaw(`tour.${key}`);
  if (!Array.isArray(rawSteps) || !rawSteps.length) return;

  // Keep only steps whose target exists in DOM (or fallback to all if none found yet)
  const available = rawSteps.filter((s) => findTarget(s.target) || !s.target);
  const steps = available.length ? available : rawSteps;

  if (activeState) stopTour({ save: false });
  const root = createDom();
  const spot = document.getElementById("tourSpot");
  const tip = document.getElementById("tourTip");
  const stepEl = document.getElementById("tourStep");
  const titleEl = document.getElementById("tourTitle");
  const bodyEl = document.getElementById("tourBody");
  const skipBtn = document.getElementById("tourSkip");
  const backBtn = document.getElementById("tourBack");
  const nextBtn = document.getElementById("tourNext");

  const renderStep = (i) => {
    activeState.idx = i;
    const s = steps[i];
    const target = findTarget(s.target);
    if (target) ensureVisible(target);

    stepEl.textContent = t("tour.step_of", { cur: i + 1, total: steps.length });
    titleEl.textContent = s.title;
    bodyEl.textContent = s.body;
    skipBtn.textContent = t("tour.skip");
    backBtn.textContent = t("tour.back");
    backBtn.hidden = i === 0;
    nextBtn.textContent = i === steps.length - 1 ? t("tour.finish") : t("tour.next");

    requestAnimationFrame(() => {
      positionCurrent();
      setTimeout(positionCurrent, 180);
    });
  };

  const onKey = (e) => {
    if (!activeState) return;
    if (e.key === "Escape") { e.preventDefault(); stopTour({ save: true }); }
    else if (e.key === "ArrowRight") {
      e.preventDefault();
      if (activeState.idx < steps.length - 1) renderStep(activeState.idx + 1);
      else stopTour({ save: true });
    } else if (e.key === "ArrowLeft" && activeState.idx > 0) {
      e.preventDefault();
      renderStep(activeState.idx - 1);
    }
  };
  const onRelayout = () => positionCurrent();

  activeState = { root, spot, tip, steps, idx: 0, userId: u?.id || null, tourKey: key, onKey, onRelayout };

  skipBtn.onclick = () => stopTour({ save: true });
  backBtn.onclick = () => { if (activeState.idx > 0) renderStep(activeState.idx - 1); };
  nextBtn.onclick = () => {
    if (activeState.idx < steps.length - 1) renderStep(activeState.idx + 1);
    else stopTour({ save: true });
  };
  document.getElementById("tourBackdrop").onclick = () => stopTour({ save: true });

  document.addEventListener("keydown", onKey);
  window.addEventListener("resize", onRelayout);
  window.addEventListener("scroll", onRelayout, true);

  root.hidden = false;
  requestAnimationFrame(() => root.classList.add("open"));
  renderStep(0);
}

export function maybeAutoStartTour(page = document.body.dataset.page) {
  const u = getUser();
  if (!u) return;
  const force = new URLSearchParams(location.search).has("tour");
  if (force) {
    const url = new URL(location.href);
    url.searchParams.delete("tour");
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }
  const key = page === "admin" ? "admin" : u.role === "contractor" ? "contractor" : "client";
  if (!force && isTourDone(u.id, key)) return;
  setTimeout(() => {
    if (!document.querySelector(".overlay.open")) startTour(key);
  }, 450);
}
