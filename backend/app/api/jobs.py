"""Jobs CRUD, radius search (ST_DWithin), auto-expiry, contact reveal, geocoding."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.deps import (get_current_user, get_optional_user, require_contractor, require_verified,
                            require_verified_client, require_verified_contractor)
from app.core.security import contact_limiter, contact_user_limiter, geo_limiter
from app.models.contractor_profile import ContractorProfile
from app.models.job import Category, Job, JobStatus
from app.models.quote import Quote, QuoteStatus
from app.models.user import User
from app.schemas.job import JobContact, JobCreate, JobOut, JobOwnerOut, JobUpdate
from app.services import chat, geo, notifications

router = APIRouter(prefix="/jobs", tags=["jobs"])
geo_router = APIRouter(prefix="/geo", tags=["geo"])

_LAT, _LNG = geo.lat_lng_cols(Job.location)
_QC = (select(func.count(Quote.id)).where(Quote.job_id == Job.id, Quote.status == QuoteStatus.pending)
       .correlate(Job).scalar_subquery().label("qc"))


async def lock_job(db: AsyncSession, job_id: int, owner: User | None = None) -> Job:
    """SELECT … FOR UPDATE on the job: serialises accept/pay/confirm/cancel and webhooks per job."""
    job = await db.scalar(select(Job).where(Job.id == job_id).with_for_update(of=Job)
                          .execution_options(populate_existing=True))
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
    if owner is not None and job.owner_id != owner.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No es tu obra")
    return job


async def expire_stale(db: AsyncSession) -> None:
    await db.execute(update(Job)
                     .where(Job.status == JobStatus.open, Job.expires_at < func.now())
                     .values(status=JobStatus.expired))
    await db.commit()


def _out(job: Job, lat: float, lng: float, qc: int = 0, dist_m: float | None = None, *, owner_view=False):
    data = dict(
        id=job.id, title=job.title, description=job.description, category=job.category.value,
        budget_cents=job.budget_cents, district=job.district,
        status=job.status.value, owner_id=job.owner_id, owner_name=job.owner.name.split(" ")[0],
        created_at=job.created_at, expires_at=job.expires_at, work_done_at=job.work_done_at,
        distance_km=round(dist_m / 1000, 2) if dist_m is not None else None, quotes_count=qc or 0,
    )
    if owner_view:
        return JobOwnerOut(**data, lat=lat, lng=lng, address=job.address, contact_phone=job.contact_phone)
    # ~110 m precision publicly: the exact house is not exposed
    return JobOut(**data, lat=round(lat, 3), lng=round(lng, 3))


async def _get_job(db: AsyncSession, job_id: int, *, include_banned: bool = False):
    stmt = select(Job, _LAT, _LNG, _QC).join(User, User.id == Job.owner_id).where(Job.id == job_id)
    if not include_banned:
        stmt = stmt.where(User.is_active.is_(True), User.banned_at.is_(None))
    row = (await db.execute(stmt)).first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
    return row


@router.get("", response_model=list[JobOut])
async def list_jobs(
    db: AsyncSession = Depends(get_db),
    lat: float | None = Query(None, ge=-90, le=90),
    lng: float | None = Query(None, ge=-180, le=180),
    radius_km: float = Query(15, gt=0, le=50),
    category: Category | None = None,
    status_: JobStatus = Query(JobStatus.open, alias="status"),
    min_budget: int | None = Query(None, ge=0),
    max_budget: int | None = Query(None, ge=0),
    q: str | None = Query(None, max_length=80),
    limit: int = Query(500, ge=1, le=1000),
):
    await expire_stale(db)
    active_owner = (User.is_active.is_(True), User.banned_at.is_(None))
    stmt = select(Job, _LAT, _LNG, _QC).join(User, User.id == Job.owner_id).where(Job.status == status_, *active_owner)
    if lat is not None and lng is not None:
        here = geo.geog_point(lat, lng)
        dist = func.ST_Distance(Job.location, here)
        stmt = (select(Job, _LAT, _LNG, _QC, dist.label("dist"))
                .join(User, User.id == Job.owner_id)
                .where(Job.status == status_, *active_owner, func.ST_DWithin(Job.location, here, radius_km * 1000))
                .order_by(dist))
    else:
        stmt = stmt.order_by(Job.created_at.desc())
    if category:
        stmt = stmt.where(Job.category == category)
    if min_budget is not None:
        stmt = stmt.where(Job.budget_cents >= min_budget)
    if max_budget is not None:
        stmt = stmt.where(Job.budget_cents <= max_budget)
    if q:
        # % and _ from the user are literal characters, not LIKE wildcards
        term = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{term}%"
        stmt = stmt.where(Job.title.ilike(like, escape="\\") | Job.description.ilike(like, escape="\\"))
    rows = (await db.execute(stmt.limit(limit))).all()
    return [_out(*r) for r in rows]


@router.get("/mine", response_model=list[JobOwnerOut])
async def my_jobs(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await expire_stale(db)
    rows = (await db.execute(select(Job, _LAT, _LNG, _QC).where(Job.owner_id == user.id)
                             .order_by(Job.created_at.desc()))).all()
    return [_out(*r, owner_view=True) for r in rows]


@router.post("", response_model=JobOwnerOut, status_code=201)
async def create_job(data: JobCreate, user: User = Depends(require_verified_client),
                     db: AsyncSession = Depends(get_db)):
    job = Job(
        owner_id=user.id, title=data.title, description=data.description,
        category=Category(data.category), budget_cents=data.budget_cents,
        address=data.address, district=data.district, contact_phone=data.contact_phone,
        location=geo.point_wkt(data.lat, data.lng), status=JobStatus.open,
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.JOB_EXPIRE_DAYS),
    )
    db.add(job)
    await db.commit()
    return _out(*await _get_job(db, job.id), owner_view=True)


@router.get("/{job_id}", response_model=JobOut | JobOwnerOut)
async def get_job(job_id: int, db: AsyncSession = Depends(get_db),
                  user: User | None = Depends(get_optional_user)):
    await expire_stale(db)
    row = await _get_job(db, job_id)
    return _out(*row, owner_view=bool(user and user.id == row[0].owner_id))


@router.patch("/{job_id}", response_model=JobOwnerOut)
async def update_job(job_id: int, data: JobUpdate, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    j = (await _get_job(db, job_id))[0]
    if j.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No es tu obra")
    if j.status != JobStatus.open:
        raise HTTPException(status.HTTP_409_CONFLICT, "Solo se pueden editar obras abiertas")
    changes = data.model_dump(exclude_unset=True)
    lat, lng = changes.pop("lat", None), changes.pop("lng", None)
    if lat is not None:
        j.location = geo.point_wkt(lat, lng)
    if "category" in changes:
        changes["category"] = Category(changes["category"])
    for k, v in changes.items():
        setattr(j, k, v)
    await db.commit()
    return _out(*await _get_job(db, job_id), owner_view=True)


@router.delete("/{job_id}", status_code=204)
async def delete_job(job_id: int, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    j = (await _get_job(db, job_id))[0]
    if j.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No es tu obra")
    if j.status not in (JobStatus.open, JobStatus.expired):
        raise HTTPException(status.HTTP_409_CONFLICT, "La obra ya está en curso y no se puede borrar")
    await db.delete(j)
    await db.commit()


@router.get("/{job_id}/contact", response_model=JobContact, dependencies=[Depends(contact_limiter)])
async def job_contact(job_id: int, user: User = Depends(require_contractor),
                      db: AsyncSession = Depends(get_db)):
    j = (await _get_job(db, job_id))[0]
    if j.status not in (JobStatus.open, JobStatus.in_progress):
        raise HTTPException(status.HTTP_409_CONFLICT, "La obra ya no está activa")
    if not await db.get(ContractorProfile, user.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Crea tu perfil de profesional para ver contactos")
    if j.status == JobStatus.in_progress and not await db.scalar(
            select(Quote.id).where(Quote.job_id == j.id, Quote.contractor_id == user.id,
                                   Quote.status == QuoteStatus.accepted)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "La obra ya está asignada a otro profesional")
    contact_user_limiter.check(f"u{user.id}")
    return JobContact(name=j.owner.name, email=j.owner.email,
                      phone=j.contact_phone or j.owner.phone, address=j.address)


@router.post("/{job_id}/done", response_model=JobOut)
async def mark_work_done(job_id: int, bg: BackgroundTasks, user: User = Depends(require_verified_contractor),
                         db: AsyncSession = Depends(get_db)):
    """Hired contractor marks the work as finished; client can then confirm and leave a review."""
    job = await lock_job(db, job_id)
    if job.status != JobStatus.in_progress:
        raise HTTPException(status.HTTP_409_CONFLICT, "La obra no está en curso")
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.contractor_id == user.id,
                                            Quote.status == QuoteStatus.accepted))
    if not q:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No eres el profesional asignado a esta obra")
    if job.work_done_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "La obra ya está marcada como terminada")
    job.work_done_at = datetime.now(timezone.utc)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=user.id,
                           text=f"🔨 {user.name} ha marcado el trabajo como terminado. "
                                "Confírmalo cuando lo hayas revisado para completar la obra y dejar una valoración.")
    await db.commit()
    bg.add_task(notifications.work_done, job.owner.email, job.owner.name, job.title, user.name)
    return _out(*await _get_job(db, job.id))


@router.post("/{job_id}/confirm", response_model=JobOwnerOut)
async def confirm_work_done(job_id: int, bg: BackgroundTasks, user: User = Depends(require_verified),
                            db: AsyncSession = Depends(get_db)):
    """Job owner confirms completion → job becomes completed, contractor jobs_completed += 1, review unlocked."""
    job = await lock_job(db, job_id, owner=user)
    if job.status != JobStatus.in_progress:
        raise HTTPException(status.HTTP_409_CONFLICT, "La obra no está en curso")
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.status == QuoteStatus.accepted))
    if not q:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta obra no tiene un presupuesto aceptado")
    now = datetime.now(timezone.utc)
    if job.work_done_at is None:
        job.work_done_at = now
    job.status = JobStatus.completed
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == q.contractor_id)
                     .values(jobs_completed=ContractorProfile.jobs_completed + 1))
    await chat.post_system(db, bg, job_id=job.id, contractor_id=q.contractor_id,
                           text=f"🎉 {user.name} ha confirmado el trabajo terminado. ¡Ya puede dejar una valoración!")
    await db.commit()
    bg.add_task(notifications.work_confirmed, q.contractor.email, q.contractor.name, job.title)
    return _out(*await _get_job(db, job.id), owner_view=True)


@router.post("/{job_id}/cancel", response_model=JobOwnerOut)
async def cancel_job(job_id: int, bg: BackgroundTasks, user: User = Depends(require_verified),
                     db: AsyncSession = Depends(get_db)):
    """Job owner cancels an in-progress job before completion."""
    job = await lock_job(db, job_id, owner=user)
    if job.status != JobStatus.in_progress:
        raise HTTPException(status.HTTP_409_CONFLICT, "Solo se pueden cancelar obras en curso")
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.status == QuoteStatus.accepted))
    job.status = JobStatus.cancelled
    if q:
        await chat.post_system(db, bg, job_id=job.id, contractor_id=q.contractor_id,
                               text=f"✖ {user.name} ha cancelado la obra.")
    await db.commit()
    if q:
        bg.add_task(notifications.job_cancelled, q.contractor.email, q.contractor.name, job.title)
    return _out(*await _get_job(db, job.id), owner_view=True)


@geo_router.get("/search", dependencies=[Depends(geo_limiter)])
async def geocode_search(q: str = Query(min_length=3, max_length=200), db: AsyncSession = Depends(get_db)):
    try:
        return await geo.geocode(db, q)
    except Exception:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Servicio de direcciones no disponible")
