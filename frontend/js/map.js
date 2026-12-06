// Leaflet wrapper. Markers are created once per item and kept in a Map; filtering only
// adds/removes layers in batches, highlighting swaps two icons. No full redraws.
/* global L */
import { CATEGORIES, cat, icon } from "./ui.js";

export const BCN_CENTER = [41.3926, 2.1640];
// OSM standard tiles (no API key); darkened with a CSS filter on .tiles-dark
const TILE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';

export function addTiles(map) {
  return L.tileLayer(TILE, { attribution: ATTR, maxZoom: 19, className: "tiles-dark" }).addTo(map);
}

const iconCache = new Map();
function pinIcon(kind, category, active, available = null) {
  const avKey = kind === "pro" ? (available ? "1" : "0") : "";
  const key = `${kind}:${category}:${active}:${avKey}`;
  if (!iconCache.has(key)) {
    const img = kind === "pro" ? "profesionales" : cat(category).icon;
    const dot = kind === "pro" ? `<span class="pin-dot${available ? " on" : ""}"></span>` : "";
    iconCache.set(key, L.divIcon({
      className: `pin${kind === "pro" ? " pin-pro" : ""}${active ? " active" : ""}`,
      html: `<div class="pin-b" style="--c:var(--c-${category in CATEGORIES ? category : "other"})">${icon(img, 28, "pin-ic")}${dot}</div>`,
      iconSize: [40, 40], iconAnchor: [20, 40], popupAnchor: [0, -40],
    }));
  }
  return iconCache.get(key);
}

export function createMap(el, { center = BCN_CENTER, zoom = 13, onSelect, cluster = true } = {}) {
  const map = L.map(el, { center, zoom, zoomControl: false, preferCanvas: true });
  // top right: the detail card and the cookie banner live at the bottom
  L.control.zoom({ position: "topright" }).addTo(map);
  addTiles(map);

  const groups = {};      // kind -> layer group
  const markers = new Map(); // "kind:id" -> marker
  const visible = new Set();
  let active = null;

  function group(kind) {
    if (!groups[kind]) {
      groups[kind] = cluster && L.markerClusterGroup
        ? L.markerClusterGroup({ showCoverageOnHover: false, maxClusterRadius: 45, chunkedLoading: true })
        : L.layerGroup();
      groups[kind].addTo(map);
    }
    return groups[kind];
  }

  /** Register items ({id, lat, lng, category}); creates only missing markers. */
  function setItems(kind, items) {
    const keep = new Set();
    for (const it of items) {
      const key = `${kind}:${it.id}`;
      keep.add(key);
      let m = markers.get(key);
      if (!m) {
        m = L.marker([it.lat, it.lng], { icon: pinIcon(kind, it.category, false, !!it.is_available), keyboard: false });
        m._om = { kind, id: it.id, category: it.category, available: !!it.is_available };
        m.on("click", () => onSelect?.(kind, it.id));
        markers.set(key, m);
      } else {
        m.setLatLng([it.lat, it.lng]);
        m._om.category = it.category;
        m._om.available = !!it.is_available;
        const ic = pinIcon(kind, it.category, active === key, !!it.is_available);
        if (m._map) m.setIcon(ic);
        else m.options.icon = ic;
      }
    }
    const drop = [];
    for (const [key, m] of markers) {
      if (key.startsWith(`${kind}:`) && !keep.has(key)) { drop.push(m); markers.delete(key); visible.delete(key); }
    }
    if (!drop.length) return;
    const g = group(kind);
    if (g.removeLayers) g.removeLayers(drop); // cluster group: one batch
    else drop.forEach(m => g.removeLayer(m));
  }

  /** Show exactly these ids for a kind (diff, batched). */
  function show(kind, ids) {
    const g = group(kind), add = [], rem = [];
    const want = new Set([...ids].map(id => `${kind}:${id}`));
    for (const [key, m] of markers) {
      if (!key.startsWith(`${kind}:`)) continue;
      const on = visible.has(key);
      if (want.has(key) && !on) { add.push(m); visible.add(key); }
      else if (!want.has(key) && on) { rem.push(m); visible.delete(key); }
    }
    if (g.addLayers) { if (rem.length) g.removeLayers(rem); if (add.length) g.addLayers(add); }
    else { rem.forEach(m => g.removeLayer(m)); add.forEach(m => g.addLayer(m)); }
  }

  function hideKind(kind) { show(kind, []); }

  function highlight(kind, id) {
    if (active) {
      const prev = markers.get(active);
      prev?.setIcon(pinIcon(prev._om.kind, prev._om.category, false, prev._om.available));
      prev?.setZIndexOffset(0);
    }
    active = id == null ? null : `${kind}:${id}`;
    const m = active && markers.get(active);
    if (m) { m.setIcon(pinIcon(kind, m._om.category, true, m._om.available)); m.setZIndexOffset(1000); }
  }

  function focus(kind, id, z = 16) {
    const m = markers.get(`${kind}:${id}`);
    if (!m) return;
    const g = group(kind);
    if (g.zoomToShowLayer && visible.has(`${kind}:${id}`)) g.zoomToShowLayer(m, () => map.panTo(m.getLatLng()));
    else map.flyTo(m.getLatLng(), Math.max(map.getZoom(), z), { duration: 0.6 });
  }

  let me = null;
  function setMe(lat, lng) {
    if (!me) me = L.marker([lat, lng], { icon: L.divIcon({ className: "pin-me", iconSize: [16, 16] }), interactive: false }).addTo(map);
    else me.setLatLng([lat, lng]);
  }

  let circle = null;
  function setRadius(center, km) {
    if (!km) { circle?.remove(); circle = null; return; }
    if (!circle) circle = L.circle(center, { radius: km * 1000, color: "#f5a623", weight: 1, fillOpacity: 0.05, interactive: false }).addTo(map);
    else { circle.setLatLng(center); circle.setRadius(km * 1000); }
  }

  return { map, setItems, show, hideKind, highlight, focus, setMe, setRadius };
}
