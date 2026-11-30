// Favorites (☆/★): one-click toggle with smooth animation, synced across list, detail & profile.
import { api } from "./api.js";
import { getUser, onAuthChange } from "./auth.js";
import { t } from "./i18n.js";
import { esc, toast, toastError } from "./ui.js";

const favSets = { contractor: new Set(), job: new Set() };
let loaded = false;

export async function loadFavoriteIds() {
  const u = getUser();
  favSets.contractor.clear();
  favSets.job.clear();
  if (!u) { loaded = false; return; }
  try {
    const res = await api.get("/favorites/ids");
    for (const id of res.contractor || []) favSets.contractor.add(id);
    for (const id of res.job || []) favSets.job.add(id);
    loaded = true;
    syncAllButtons();
  } catch { /* ignore */ }
}

export function isFav(type, id) {
  return favSets[type]?.has(Number(id)) || false;
}

/** Render ☆/★ button if the current user's role can star this target type. */
export function favBtnHtml(type, id) {
  const u = getUser();
  if (!u) return "";
  if (type === "contractor" && u.role !== "client") return "";
  if (type === "job" && u.role !== "contractor") return "";
  const active = isFav(type, id);
  const label = active ? t("fav.remove") : t("fav.add");
  return `<button type="button" class="fav-btn${active ? " active" : ""}" data-fav-type="${type}" data-fav-id="${id}" aria-pressed="${active}" title="${esc(label)}" aria-label="${esc(label)}">${active ? "★" : "☆"}</button>`;
}

function syncAllButtons() {
  for (const btn of document.querySelectorAll("[data-fav-type][data-fav-id]")) {
    const active = isFav(btn.dataset.favType, btn.dataset.favId);
    const label = active ? t("fav.remove") : t("fav.add");
    btn.classList.toggle("active", active);
    btn.textContent = active ? "★" : "☆";
    btn.setAttribute("aria-pressed", String(active));
    btn.title = label;
    btn.setAttribute("aria-label", label);
  }
}

document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-fav-type][data-fav-id]");
  if (!btn) return;
  e.preventDefault();
  e.stopPropagation();
  const type = btn.dataset.favType;
  const id = Number(btn.dataset.favId);
  const set = favSets[type];
  if (!set) return;
  const wasFav = set.has(id);
  // Optimistic toggle + pop animation
  if (wasFav) set.delete(id); else set.add(id);
  syncAllButtons();
  btn.classList.remove("fav-pop");
  void btn.offsetWidth;
  btn.classList.add("fav-pop");
  try {
    if (wasFav) {
      await api.del(`/favorites/${type}/${id}`);
      toast(t("fav.removed"));
    } else {
      await api.post("/favorites", { target_type: type, target_id: id });
      toast(t("fav.added"), "success");
    }
    document.dispatchEvent(new CustomEvent("obramap:fav-change", { detail: { type, id, active: !wasFav } }));
  } catch (err) {
    // Rollback on failure
    if (wasFav) set.add(id); else set.delete(id);
    syncAllButtons();
    toastError(err);
  }
});

onAuthChange(() => { loadFavoriteIds(); });
