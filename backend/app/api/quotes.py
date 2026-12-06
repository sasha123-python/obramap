"""Quotes: contractor sends a price for an open job; the owner accepts exactly one (row lock) or rejects."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.jobs import expire_stale, lock_job
from app.core.db import get_db
from app.core.deps import get_current_user, require_contractor, require_verified, require_verified_contractor
from app.core.security import message_limiter
from app.models.contractor_profile import ContractorProfile
from app.models.job import Job, JobStatus
from app.models.quote import Quote, QuoteStatus
from app.models.user import User
from app.schemas.quote import QuoteIn, QuoteOut
from app.services import chat, notifications
from app.services.notifications import eur

router = APIRouter(tags=["quotes"])


def quote_out(q: Quote, prof: ContractorProfile | None = None) -> QuoteOut:
    return QuoteOut(
        id=q.id,
        job_id=q.job_id,
        job_title=q.job.title,
        job_status=q.job.status.value,
        contractor_id=q.contractor_id,
        contractor_name=q.contractor.name,
        contractor_rating=round(prof.rating_avg, 2) if prof else 0,
        contractor_reviews=prof.rating_count if prof else 0,
        price_cents=q.price_cents,
        days=q.days,
        message=q.message,
        status=q.status.value,
        created_at=q.created_at,
    )


async def submit_quote(db: AsyncSession, user: User, job_id: int, data: QuoteIn) -> tuple[Quote, ContractorProfile]:
    """Create (or re-offer after withdrawing) a quote and flush it. The caller commits.
    Shared by the map form and the proposal card in the chat."""
    prof = await db.get(ContractorProfile, user.id)
    if not prof:
        raise HTTPException(status.HTTP_409_CONFLICT, "Crea tu perfil de profesional antes de enviar presupuestos")
    await expire_stale(db)
    job = await lock_job(db, job_id)
    if not job.owner.is_active or job.owner.banned_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
    if job.owner_id == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No puedes ofertar en tu propia obra")
    if job.status != JobStatus.open:
        raise HTTPException(status.HTTP_409_CONFLICT, "La obra ya no acepta presupuestos")
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.contractor_id == user.id))
    if q and q.status not in (QuoteStatus.withdrawn, QuoteStatus.rejected):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya enviaste un presupuesto para esta obra")
    if q:  # re-offer after withdrawing / after the client rejected the previous price
        q.price_cents, q.days, q.message, q.status = data.price_cents, data.days, data.message, QuoteStatus.pending
    else:
        q = Quote(
            job_id=job.id,
            contractor_id=user.id,
            price_cents=data.price_cents,
            days=data.days,
            message=data.message,
            status=QuoteStatus.pending,
        )
        db.add(q)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya enviaste un presupuesto para esta obra")
    return q, prof


@router.post("/jobs/{job_id}/quotes", response_model=QuoteOut, status_code=201)
async def create_quote(
    job_id: int,
    data: QuoteIn,
    bg: BackgroundTasks,
    user: User = Depends(require_verified_contractor),
    db: AsyncSession = Depends(get_db),
):
    message_limiter.check(f"u{user.id}")  # same per-account limit as the chat proposal card
    q, prof = await submit_quote(db, user, job_id, data)
    await db.commit()
    q = await db.get(Quote, q.id, populate_existing=True)  # load job/owner eagerly (no lazy IO)
    if q.job.owner.notify_messages:
        bg.add_task(
            notifications.new_quote,
            q.job.owner.email,
            q.job.owner.name,
            q.job.title,
            user.name,
            q.price_cents,
            q.job_id,
            lang=q.job.owner.lang,
        )
    return quote_out(q, prof)


@router.get("/jobs/{job_id}/quotes", response_model=list[QuoteOut])
async def list_job_quotes(job_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await db.get(Job, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
    stmt = (
        select(Quote, ContractorProfile)
        .outerjoin(ContractorProfile, ContractorProfile.user_id == Quote.contractor_id)
        .where(Quote.job_id == job_id)
        .order_by(Quote.price_cents)
    )
    if job.owner_id != user.id:  # a contractor only sees their own quote
        stmt = stmt.where(Quote.contractor_id == user.id)
    return [quote_out(q, p) for q, p in (await db.execute(stmt)).all()]


@router.get("/quotes/mine", response_model=list[QuoteOut])
async def my_quotes(user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.scalars(select(Quote).where(Quote.contractor_id == user.id).order_by(Quote.created_at.desc()))
    ).all()
    prof = await db.get(ContractorProfile, user.id)
    return [quote_out(q, prof) for q in rows]


@router.post("/quotes/{quote_id}/accept", response_model=QuoteOut)
async def accept_quote(
    quote_id: int, bg: BackgroundTasks, user: User = Depends(require_verified), db: AsyncSession = Depends(get_db)
):
    q = await db.get(Quote, quote_id)
    if not q:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Presupuesto no encontrado")
    await expire_stale(db)
    job = await lock_job(db, q.job_id)  # serialises concurrent accepts on the same job
    if job.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No es tu obra")
    await db.refresh(q)
    if job.status != JobStatus.open or q.status != QuoteStatus.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este presupuesto ya no se puede aceptar")

    q.status = QuoteStatus.accepted
    job.status = JobStatus.in_progress
    losers = (
        await db.scalars(
            select(Quote).where(Quote.job_id == job.id, Quote.id != q.id, Quote.status == QuoteStatus.pending)
        )
    ).all()
    await db.execute(
        update(Quote)
        .where(Quote.job_id == job.id, Quote.id != q.id, Quote.status == QuoteStatus.pending)
        .values(status=QuoteStatus.rejected)
    )
    await chat.post_system(
        db, bg, job_id=job.id, contractor_id=q.contractor_id, code="quote_accepted", name=user.name, cents=q.price_cents
    )
    for lq in losers:
        await chat.post_system(db, bg, job_id=job.id, contractor_id=lq.contractor_id, code="quote_lost")
    await db.commit()

    bg.add_task(
        notifications.quote_accepted,
        q.contractor.email,
        q.contractor.name,
        job.title,
        q.price_cents,
        lang=q.contractor.lang,
    )
    for lq in losers:
        bg.add_task(
            notifications.quote_rejected, lq.contractor.email, lq.contractor.name, job.title, lang=lq.contractor.lang
        )
    await db.refresh(q)
    return quote_out(q, await db.get(ContractorProfile, q.contractor_id))


@router.post("/quotes/{quote_id}/reject", response_model=QuoteOut)
async def reject_quote(
    quote_id: int, bg: BackgroundTasks, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    q = await db.get(Quote, quote_id)
    if not q:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Presupuesto no encontrado")
    job = await lock_job(db, q.job_id)
    if job.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No es tu obra")
    await db.refresh(q)
    if q.status != QuoteStatus.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este presupuesto ya no está pendiente")
    q.status = QuoteStatus.rejected
    await chat.post_system(
        db, bg, job_id=job.id, contractor_id=q.contractor_id, code="quote_rejected", name=user.name, cents=q.price_cents
    )
    await db.commit()
    bg.add_task(notifications.quote_rejected, q.contractor.email, q.contractor.name, job.title, lang=q.contractor.lang)
    await db.refresh(q)
    return quote_out(q, await db.get(ContractorProfile, q.contractor_id))


@router.post("/quotes/{quote_id}/withdraw", response_model=QuoteOut)
async def withdraw_quote(quote_id: int, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    q = await db.get(Quote, quote_id)
    if not q or q.contractor_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Presupuesto no encontrado")
    await lock_job(db, q.job_id)  # same lock as accept → withdraw and accept cannot interleave
    await db.refresh(q)
    if q.status != QuoteStatus.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Solo se pueden retirar presupuestos pendientes")
    q.status = QuoteStatus.withdrawn
    await db.commit()
    await db.refresh(q)
    return quote_out(q, await db.get(ContractorProfile, user.id))
