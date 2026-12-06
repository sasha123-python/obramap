"""Contractor profiles: upsert own profile, work photos, search on map/list (category, radius, rating)."""

import asyncio
import io
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from PIL import Image, ImageOps
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import UPLOAD_DIR
from app.core.db import get_db
from app.core.deps import require_contractor
from app.core.security import upload_limiter
from app.models.contractor_profile import ContractorProfile as CP
from app.models.job import Category
from app.models.user import Role, User
from app.schemas.contractor import AvailabilityIn, ContractorMe, ContractorOut, ProfileIn
from app.services import chat, geo

router = APIRouter(prefix="/contractors", tags=["contractors"])

_LAT, _LNG = geo.lat_lng_cols(CP.base_location)

MAX_PHOTOS, MAX_BYTES = 8, 5 * 1024 * 1024
MAX_PIXELS = 40_000_000  # ~8000×5000; a small file decoding to more is a decompression bomb
_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


def _reencode(data: bytes) -> tuple[bytes, str] | None:
    """Decode the upload with Pillow and save a fresh copy: drops EXIF (GPS, camera) and anything hidden
    after a valid header (HTML/JS polyglots). The format comes from the decoded image, never the browser."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = im.format
            if fmt not in _FORMATS or im.width * im.height > MAX_PIXELS:
                return None
            im = ImageOps.exif_transpose(im)  # keep the photo upright once the orientation tag is gone
            if fmt == "JPEG" and im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            out = io.BytesIO()
            im.save(out, fmt, **({"quality": 85, "optimize": True} if fmt == "JPEG" else {}))
            return out.getvalue(), _FORMATS[fmt]
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        return None


async def clean_image(data: bytes) -> tuple[bytes, str]:
    """Shared by profile and chat photos. CPU-bound → worker thread, the event loop keeps serving."""
    res = await asyncio.to_thread(_reencode, data)
    if not res:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Solo fotos JPG, PNG o WEBP")
    return res


def _is_available(p: CP) -> bool:
    return bool(p.available_until and p.available_until > datetime.now(timezone.utc))


def _out(p: CP, lat: float, lng: float, dist_m: float | None = None, me=False, stats: dict | None = None):
    rate, hours = (stats or {}).get(p.user_id, (None, None))
    avail = _is_available(p)
    data = dict(
        id=p.user_id,
        name=p.user.name,
        headline=p.headline,
        bio=p.bio,
        categories=p.categories,
        district=p.district,
        service_radius_km=p.service_radius_km,
        hourly_rate_cents=p.hourly_rate_cents,
        years_experience=p.years_experience,
        photos=[f"/uploads/{n}" for n in p.photos],
        rating_avg=round(p.rating_avg, 2),
        rating_count=p.rating_count,
        jobs_completed=p.jobs_completed,
        response_rate=rate,
        response_hours=hours,
        distance_km=round(dist_m / 1000, 2) if dist_m is not None else None,
        is_available=avail,
        available_until=p.available_until if avail else None,
    )
    if me:
        return ContractorMe(**data, lat=lat, lng=lng, base_address=p.base_address)
    return ContractorOut(**data, lat=round(lat, 3), lng=round(lng, 3))


async def _load(db: AsyncSession, user_id: int):
    row = (
        await db.execute(
            select(CP, _LAT, _LNG)
            .join(User)
            .where(
                CP.user_id == user_id, User.role == Role.contractor, User.is_active.is_(True), User.banned_at.is_(None)
            )
        )
    ).first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Perfil no encontrado")
    return row


@router.get("", response_model=list[ContractorOut])
async def search(
    db: AsyncSession = Depends(get_db),
    lat: float | None = Query(None, ge=-90, le=90),
    lng: float | None = Query(None, ge=-180, le=180),
    radius_km: float = Query(15, gt=0, le=50),
    category: Category | None = None,
    min_rating: float = Query(0, ge=0, le=5),
    only_available: bool = False,
    limit: int = Query(500, ge=1, le=1000),
    sort: Literal["relevance", "distance", "rating"] = "relevance",
):
    active = (User.is_active.is_(True), User.banned_at.is_(None), User.role == Role.contractor)
    stmt = select(CP, _LAT, _LNG).join(User).where(*active)
    if lat is not None and lng is not None:
        here = geo.geog_point(lat, lng)
        dist = func.ST_Distance(CP.base_location, here)
        stmt = (
            select(CP, _LAT, _LNG, dist.label("d"))
            .join(User)
            .where(*active)
            .where(func.ST_DWithin(CP.base_location, here, radius_km * 1000))
            .order_by(dist)
        )
    else:
        stmt = stmt.order_by(CP.rating_avg.desc(), CP.rating_count.desc())
    if category:
        stmt = stmt.where(CP.categories.any(category.value))
    if min_rating:
        stmt = stmt.where(CP.rating_avg >= min_rating)
    if only_available:
        stmt = stmt.where(CP.available_until.is_not(None), CP.available_until > func.now())
    rows = (await db.execute(stmt.limit(limit))).all()
    stats = await chat.response_stats(db, [r[0].user_id for r in rows])
    if sort == "rating" and len(rows) and len(rows[0]) > 3:
        rows = sorted(rows, key=lambda r: (-r[0].rating_avg, -r[0].rating_count))  # stable: ties stay by distance
    elif sort == "relevance":
        rows = sorted(rows, key=lambda r: -_relevance(r[0], stats, r[3] if len(r) > 3 else None))
    return [_out(r[0], r[1], r[2], r[3] if len(r) > 3 else None, stats=stats) for r in rows]


def _relevance(p: CP, stats: dict, dist_m: float | None) -> float:
    """Rating + bonus for contractors who answer chats fast − a gentle distance penalty (0.05 per km)."""
    score = p.rating_avg
    rate, hours = stats.get(p.user_id, (None, None))
    if hours is not None:
        if rate >= 80 and hours <= 4:
            score += 0.5
        elif hours <= 12:
            score += 0.25
    if dist_m is not None:
        score -= 0.05 * dist_m / 1000
    return score


@router.get("/me", response_model=ContractorMe)
async def my_profile(user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    p, la, ln = await _load(db, user.id)
    return _out(p, la, ln, me=True)


@router.put("/me", response_model=ContractorMe)
async def upsert_profile(data: ProfileIn, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    p = await db.get(CP, user.id)
    if p is None:
        p = CP(user_id=user.id, photos=[])
        db.add(p)
    for k in (
        "headline",
        "bio",
        "categories",
        "base_address",
        "district",
        "service_radius_km",
        "hourly_rate_cents",
        "years_experience",
    ):
        setattr(p, k, getattr(data, k))
    p.base_location = geo.point_wkt(data.lat, data.lng)
    await db.commit()
    db.expunge(p)
    p, la, ln = await _load(db, user.id)
    return _out(p, la, ln, me=True)


@router.patch("/me/availability", response_model=ContractorMe)
async def set_availability(
    data: AvailabilityIn, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)
):
    """Toggle «Disponible esta semana» (auto-resets after 7 days) / «Ocupado»."""
    p, _, _ = await _load(db, user.id)
    p.available_until = datetime.now(timezone.utc) + timedelta(days=7) if data.available else None
    await db.commit()
    db.expunge(p)
    p, la, ln = await _load(db, user.id)
    return _out(p, la, ln, me=True)


@router.post("/me/photos", response_model=ContractorMe, status_code=201)
async def add_photo(file: UploadFile, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    p, _, _ = await _load(db, user.id)
    if len(p.photos) >= MAX_PHOTOS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Máximo {MAX_PHOTOS} fotos")
    upload_limiter.check(f"u{user.id}")  # add/delete loops cannot hammer the disk
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "La foto supera 5 MB")
    data, ext = await clean_image(data)
    name = f"{user.id}_{secrets.token_hex(8)}{ext}"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (UPLOAD_DIR / name).write_bytes(data)
    p.photos = [*p.photos, name]
    await db.commit()
    p, la, ln = await _load(db, user.id)
    return _out(p, la, ln, me=True)


@router.delete("/me/photos/{name}", response_model=ContractorMe)
async def delete_photo(name: str, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    p, _, _ = await _load(db, user.id)
    if name not in p.photos:  # also blocks path traversal: only known names are touched
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    p.photos = [n for n in p.photos if n != name]
    await db.commit()
    (UPLOAD_DIR / name).unlink(missing_ok=True)
    p, la, ln = await _load(db, user.id)
    return _out(p, la, ln, me=True)


@router.get("/{user_id}", response_model=ContractorOut)
async def get_contractor(user_id: int, db: AsyncSession = Depends(get_db)):
    p, la, ln = await _load(db, user_id)
    return _out(p, la, ln, stats=await chat.response_stats(db, [user_id]))
