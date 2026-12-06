"""Geo helpers: WKT points, Barcelona bounds, Nominatim geocoding with DB cache + 1 req/s throttle."""

import asyncio
import re
import time

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.geocode_cache import GeocodeCache

# Barcelona metropolitan area (generous box)
BCN_BOUNDS = {"min_lat": 41.25, "max_lat": 41.55, "min_lng": 1.95, "max_lng": 2.35}
BCN_VIEWBOX = "1.95,41.55,2.35,41.25"  # lon1,lat1,lon2,lat2 for Nominatim


def in_barcelona(lat: float, lng: float) -> bool:
    b = BCN_BOUNDS
    return b["min_lat"] <= lat <= b["max_lat"] and b["min_lng"] <= lng <= b["max_lng"]


def point_wkt(lat: float, lng: float) -> str:
    return f"SRID=4326;POINT({lng} {lat})"


def geog_point(lat: float, lng: float):
    """SQL geography point for ST_DWithin / ST_Distance."""
    from sqlalchemy import func

    return func.ST_GeogFromText(point_wkt(lat, lng))


def lat_lng_cols(geog_col):
    """(lat, lng) SQL expressions for a geography column."""
    from geoalchemy2 import Geometry
    from sqlalchemy import cast, func

    g = cast(geog_col, Geometry)
    return func.ST_Y(g).label("lat"), func.ST_X(g).label("lng")


def normalize_query(q: str) -> str:
    return re.sub(r"\s+", " ", q.strip().lower())[:200]


_lock = asyncio.Lock()
_last_call = 0.0


async def _fetch_nominatim(q: str) -> list[dict]:
    """Network call. Nominatim policy: identify with User-Agent, max 1 request/second."""
    global _last_call
    async with _lock:
        wait = 1.0 - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(
                f"{settings.NOMINATIM_URL}/search",
                params={
                    "q": q,
                    "format": "jsonv2",
                    "addressdetails": 1,
                    "limit": 6,
                    "countrycodes": "es",
                    "viewbox": BCN_VIEWBOX,
                    "bounded": 1,
                    "accept-language": "es",
                },
                headers={"User-Agent": settings.NOMINATIM_USER_AGENT},
            )
        _last_call = time.monotonic()
    r.raise_for_status()
    out = []
    for it in r.json():
        a = it.get("address", {})
        out.append(
            {
                "label": it.get("display_name", "")[:255],
                "lat": float(it["lat"]),
                "lng": float(it["lon"]),
                "district": a.get("city_district") or a.get("suburb") or a.get("town") or a.get("city"),
            }
        )
    return out


async def geocode(db: AsyncSession, q: str) -> list[dict]:
    key = normalize_query(q)
    cached = await db.get(GeocodeCache, key)
    if cached is not None:
        return cached.results
    results = await _fetch_nominatim(key)
    await db.merge(GeocodeCache(query=key, results=results))
    await db.commit()
    return results
