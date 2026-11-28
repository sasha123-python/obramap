"""Payments (Stripe Connect, separate charges and transfers). This module only *requests* actions
from Stripe; payment statuses are changed exclusively by the signed webhook (stripe_webhook.py)."""
import time

from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool as bg_io
from fastapi.responses import RedirectResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.deps import get_current_user, require_contractor
from app.models.contractor_profile import ContractorProfile
from app.models.conversation import Conversation
from app.models.job import Job, JobStatus
from app.models.payment import Payment, PaymentStatus
from app.models.quote import Quote, QuoteStatus
from app.models.user import User
from app.api.jobs import lock_job
from app.schemas.payment import ConnectStatus, PaymentOut, RedirectOut
from app.services import chat, notifications
from app.services import stripe_service as ss

router = APIRouter(prefix="/payments", tags=["payments"])


def payment_out(p: Payment) -> PaymentOut:
    return PaymentOut(
        id=p.id, job_id=p.job_id, job_title=p.job.title, job_status=p.job.status.value,
        contractor_id=p.contractor_id, amount_cents=p.amount_cents, fee_cents=p.fee_cents,
        payout_cents=p.payout_cents, currency=p.currency, status=p.status.value,
        releasing=p.status == PaymentStatus.held and p.transfer_id is not None,
        refunding=p.status == PaymentStatus.held and p.refund_id is not None,
        work_done=p.job.work_done_at is not None,
        created_at=p.created_at, updated_at=p.updated_at,
    )


async def _locked_payment(db: AsyncSession, job_id: int) -> Payment | None:
    return await db.scalar(select(Payment).where(Payment.job_id == job_id).with_for_update(of=Payment)
                           .execution_options(populate_existing=True))


@router.get("/mine", response_model=list[PaymentOut])
async def my_payments(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Payment).where(or_(Payment.client_id == user.id, Payment.contractor_id == user.id))
                            .order_by(Payment.created_at.desc()))
    return [payment_out(p) for p in rows]


@router.post("/jobs/{job_id}/checkout", response_model=RedirectOut)
async def checkout(job_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
                   conversation_id: int | None = Query(None)):
    """The amount always comes from the accepted quote in the DB, never from the browser.
    `conversation_id` only changes where Stripe sends the user back (the chat instead of the dashboard)."""
    job = await lock_job(db, job_id, owner=user)
    if job.status != JobStatus.in_progress:
        raise HTTPException(status.HTTP_409_CONFLICT, "Primero acepta un presupuesto")
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.status == QuoteStatus.accepted))
    if not q:
        raise HTTPException(status.HTTP_409_CONFLICT, "No hay presupuesto aceptado")
    prof = await db.get(ContractorProfile, q.contractor_id)
    if not prof or not prof.stripe_account_id:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "El profesional aún no ha activado los cobros en ObraMap. Pídele que lo haga desde su panel.")
    if not prof.payouts_enabled:  # the account.updated webhook may have been missed: ask Stripe directly
        prof.payouts_enabled = await bg_io(ss.account_ready, prof.stripe_account_id)
        await db.commit()
        job = await lock_job(db, job_id, owner=user)  # the commit released the row lock
        if job.status != JobStatus.in_progress:
            raise HTTPException(status.HTTP_409_CONFLICT, "Primero acepta un presupuesto")
        if not prof.payouts_enabled:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "El profesional todavía no ha completado sus datos en Stripe, así que aún no puede "
                                "recibir pagos. Pídele que entre en «Mi panel» → «Continuar en Stripe».")
    if conversation_id is not None and not await db.scalar(
            select(Conversation.id).where(Conversation.id == conversation_id, Conversation.client_id == user.id,
                                          Conversation.job_id == job.id)):
        conversation_id = None  # not this user's chat about this job: fall back to the dashboard

    p = await _locked_payment(db, job.id)
    if p and p.status not in (PaymentStatus.pending, PaymentStatus.cancelled, PaymentStatus.failed):
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta obra ya está pagada")
    if not p:
        p = Payment(job_id=job.id, quote_id=q.id, client_id=user.id, contractor_id=q.contractor_id,
                    amount_cents=q.price_cents, fee_cents=ss.fee_for(q.price_cents),
                    currency=settings.CURRENCY, status=PaymentStatus.pending)
        db.add(p)
        await db.flush()
    elif p.checkout_session_id:
        # a completed session (paid, or async payment in flight) must not get a second, payable session
        if await bg_io(ss.checkout_status, p.checkout_session_id) == "complete":
            raise HTTPException(status.HTTP_409_CONFLICT, "Tu pago se está confirmando. Actualiza en unos segundos.")
        await bg_io(ss.expire_checkout, p.checkout_session_id)  # never leave two payable sessions for one job

    session_id, url = await bg_io(ss.create_checkout, payment_id=p.id, job_id=job.id, title=job.title,
                                         amount_cents=p.amount_cents, email=user.email,
                                         attempt=p.checkout_session_id or "first", conversation_id=conversation_id)
    p.checkout_session_id = session_id
    await db.commit()
    return RedirectOut(url=url)


@router.post("/jobs/{job_id}/done", response_model=PaymentOut)
async def mark_done(job_id: int, bg: BackgroundTasks, user: User = Depends(require_contractor),
                    db: AsyncSession = Depends(get_db)):
    """The hired contractor says the work is finished; only the client's confirmation releases the money."""
    job = await lock_job(db, job_id)
    hired = await db.scalar(select(Quote.id).where(Quote.job_id == job.id, Quote.contractor_id == user.id,
                                                   Quote.status == QuoteStatus.accepted))
    if not hired:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
    p = await _locked_payment(db, job.id)
    if job.status != JobStatus.in_progress or not p or p.status != PaymentStatus.held or p.refund_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "La obra debe estar pagada y en curso")
    if job.work_done_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya marcaste la obra como terminada")
    job.work_done_at = datetime.now(timezone.utc)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=user.id,
                           text=f"🔨 {user.name} ha marcado la obra como terminada. "
                                "Revísala y confirma para liberar el pago.")
    await db.commit()
    await db.refresh(p)
    return payment_out(p)


@router.post("/jobs/{job_id}/confirm", response_model=PaymentOut)
async def confirm_completion(job_id: int, bg: BackgroundTasks, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    """Client confirms the work is done → transfer (amount − fee) to the contractor."""
    job = await lock_job(db, job_id, owner=user)
    p = await _locked_payment(db, job.id)
    if job.status != JobStatus.in_progress or not p or p.status != PaymentStatus.held or not p.charge_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "El pago aún no está reservado")
    if p.transfer_id or p.refund_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "El pago ya se está procesando")
    prof = await db.get(ContractorProfile, p.contractor_id)
    if not prof or not prof.stripe_account_id or not prof.payouts_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "La cuenta de cobro del profesional no está activa")
    p.transfer_id = await bg_io(ss.create_transfer, payment_id=p.id, job_id=job.id, amount_cents=p.payout_cents,
                                       destination=prof.stripe_account_id, charge_id=p.charge_id)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"👍 {user.name} ha confirmado que la obra está terminada. Transfiriendo el pago…")
    await db.commit()
    await db.refresh(p)
    return payment_out(p)


@router.post("/jobs/{job_id}/cancel", response_model=PaymentOut | None)
async def cancel_job(job_id: int, bg: BackgroundTasks, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    """Cancel an in-progress job. Paid money is refunded (status → refunded via webhook).
    Also retries the refund of an already cancelled job whose refund failed."""
    job = await lock_job(db, job_id, owner=user)
    p = await _locked_payment(db, job.id)
    retry = job.status == JobStatus.cancelled and p and p.status == PaymentStatus.held and not p.refund_id
    if job.status != JobStatus.in_progress and not retry:
        raise HTTPException(status.HTTP_409_CONFLICT, "Solo se pueden cancelar obras en curso")
    if p and (p.transfer_id or p.status == PaymentStatus.released):
        raise HTTPException(status.HTTP_409_CONFLICT, "El pago ya se transfirió al profesional")
    if p and p.status == PaymentStatus.held and not p.refund_id:
        p.refund_id = await bg_io(ss.create_refund, payment_id=p.id, payment_intent_id=p.payment_intent_id,
                                  attempt=f"retry-{int(time.time())}" if retry else "1")
    elif p and p.status == PaymentStatus.pending and p.checkout_session_id:
        await bg_io(ss.expire_checkout, p.checkout_session_id)
    job.status = JobStatus.cancelled
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.status == QuoteStatus.accepted))
    if q and not retry:
        await chat.post_system(db, bg, job_id=job.id, contractor_id=q.contractor_id,
                               text="🚫 El cliente ha cancelado la obra."
                                    + (" Se le devolverá el pago." if p and p.refund_id else ""))
    await db.commit()
    if q and not retry:
        bg.add_task(notifications.job_cancelled, q.contractor.email, q.contractor.name, job.title)
    if p:
        await db.refresh(p)
        return payment_out(p)
    return None


# ── Connect onboarding (contractor) ──
@router.post("/connect/onboard", response_model=RedirectOut)
async def onboard(user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    prof = await db.get(ContractorProfile, user.id)
    if not prof:
        raise HTTPException(status.HTTP_409_CONFLICT, "Crea tu perfil antes de activar los cobros")
    if not prof.stripe_account_id:
        prof.stripe_account_id = await bg_io(ss.create_connected_account, user.email, user.id)
        await db.commit()
    return RedirectOut(url=await bg_io(ss.onboarding_link, prof.stripe_account_id))


@router.get("/connect/refresh", include_in_schema=False)
async def onboard_refresh(user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    """Stripe sends the user here when an Account Link expired: issue a fresh one."""
    prof = await db.get(ContractorProfile, user.id)
    if not prof or not prof.stripe_account_id:
        return RedirectResponse("/dashboard.html")
    return RedirectResponse(await bg_io(ss.onboarding_link, prof.stripe_account_id), status_code=303)


@router.get("/connect/status", response_model=ConnectStatus)
async def connect_status(user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    prof = await db.get(ContractorProfile, user.id)
    if not prof or not prof.stripe_account_id:
        return ConnectStatus(has_account=False, ready=False)
    if not prof.payouts_enabled:  # webhook may lag behind the redirect back from Stripe
        prof.payouts_enabled = await bg_io(ss.account_ready, prof.stripe_account_id)
        await db.commit()
    return ConnectStatus(has_account=True, ready=prof.payouts_enabled)
