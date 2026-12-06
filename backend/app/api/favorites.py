"""Favorites API: clients star contractors, contractors star jobs. Strict owner isolation (IDOR-safe),
banned/deleted targets are filtered out automatically."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.contractors import _LAT as _CLAT, _LNG as _CLNG, _out as _contractor_out
from app.api.jobs import _LAT as _JLAT, _LNG as _JLNG, _QC, _out as _job_out
from app.core.db import get_db
from app.core.deps import get_current_user
from app.models.contractor_profile import ContractorProfile as CP
from app.models.favorite import Favorite
from app.models.job import Job
from app.models.user import Role, User
from app.schemas.contractor import ContractorOut
from app.schemas.job import JobOut
from app.services import chat

router = APIRouter(prefix="/favorites", tags=["favorites"])

FavType = Literal["contractor", "job"]


class FavoriteIn(BaseModel):
    target_type: FavType
    target_id: int = Field(ge=1)


class FavoriteIdsOut(BaseModel):
    contractor: list[int] = []
    job: list[int] = []


class FavoritesListOut(BaseModel):
    contractors: list[ContractorOut] = []
    jobs: list[JobOut] = []


@router.get("/ids", response_model=FavoriteIdsOut)
async def list_favorite_ids(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Favorite.target_type, Favorite.target_id).where(Favorite.user_id == user.id))).all()
    out = {"contractor": [], "job": []}
    for ttype, tid in rows:
        if ttype in out:
            out[ttype].append(tid)
    return FavoriteIdsOut(**out)


@router.get("", response_model=FavoritesListOut)
async def list_favorites(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Saved contractors (only active, non-banned, non-deleted)
    c_rows = (
        await db.execute(
            select(CP, _CLAT, _CLNG)
            .join(Favorite, (Favorite.target_type == "contractor") & (Favorite.target_id == CP.user_id))
            .join(User, User.id == CP.user_id)
            .where(
                Favorite.user_id == user.id,
                User.role == Role.contractor,
                User.is_active.is_(True),
                User.banned_at.is_(None),
                User.deleted_at.is_(None),
            )
            .order_by(Favorite.created_at.desc())
        )
    ).all()
    stats = await chat.response_stats(db, [r[0].user_id for r in c_rows]) if c_rows else {}
    contractors = [_contractor_out(r[0], r[1], r[2], stats=stats) for r in c_rows]

    # Saved jobs (only active, non-banned, non-deleted owners; deleted jobs disappear via JOIN)
    j_rows = (
        await db.execute(
            select(Job, _JLAT, _JLNG, _QC)
            .join(Favorite, (Favorite.target_type == "job") & (Favorite.target_id == Job.id))
            .join(User, User.id == Job.owner_id)
            .where(
                Favorite.user_id == user.id,
                User.is_active.is_(True),
                User.banned_at.is_(None),
                User.deleted_at.is_(None),
            )
            .order_by(Favorite.created_at.desc())
        )
    ).all()
    jobs = [_job_out(*r) for r in j_rows]

    return FavoritesListOut(contractors=contractors, jobs=jobs)


@router.post("", status_code=201)
async def add_favorite(data: FavoriteIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if data.target_type == "contractor":
        if user.role != Role.client:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo los clientes pueden guardar profesionales")
        exists = await db.scalar(
            select(CP.user_id)
            .join(User, User.id == CP.user_id)
            .where(
                CP.user_id == data.target_id,
                User.role == Role.contractor,
                User.is_active.is_(True),
                User.banned_at.is_(None),
                User.deleted_at.is_(None),
            )
        )
        if not exists:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Perfil no encontrado")
    else:
        if user.role != Role.contractor:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo los profesionales pueden guardar obras")
        exists = await db.scalar(
            select(Job.id)
            .join(User, User.id == Job.owner_id)
            .where(
                Job.id == data.target_id,
                User.is_active.is_(True),
                User.banned_at.is_(None),
                User.deleted_at.is_(None),
            )
        )
        if not exists:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")

    stmt = (
        pg_insert(Favorite)
        .values(user_id=user.id, target_type=data.target_type, target_id=data.target_id)
        .on_conflict_do_nothing(constraint="uq_favorites_user_target")
    )
    await db.execute(stmt)
    await db.commit()
    return {"ok": True, "target_type": data.target_type, "target_id": data.target_id}


@router.delete("/{target_type}/{target_id}", status_code=204)
async def remove_favorite(
    target_type: FavType, target_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await db.execute(
        delete(Favorite).where(
            Favorite.user_id == user.id,
            Favorite.target_type == target_type,
            Favorite.target_id == target_id,
        )
    )
    await db.commit()
