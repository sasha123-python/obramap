"""Payments (Stripe Connect, separate charges and transfers). This module only *requests* actions
from Stripe; payment statuses are changed exclusively by the signed webhook (stripe_webhook.py).
The in-app dispute (dispute_opened_at / dispute_resolved_at) is app state, not a payment status: it only
freezes confirm / cancel / auto-confirm until an admin (ADMIN_EMAILS) asks Stripe to refund or release."""
import logging
import time
from datetime import datetime, timedelta, timezone

import stripe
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
from app.models.job import JobStatus
from app.models.payment import Payment, PaymentStatus
from app.schemas.quote import min_price_text
from app.models.quote import Quote, QuoteStatus
from app.models.user import User
from app.api.jobs import lock_job
from app.schemas.payment import AdminPaymentOut, ConnectStatus, DisputeIn, PaymentOut, RedirectOut, ResolveIn
from app.services import chat, notifications
from app.services import stripe_service as ss

router = APIRouter(prefix="/payments", tags=["payments"])
log = logging.getLogger("obramap.stripe")

BANK_DISPUTE = ("El banco del cliente ha abierto una disputa sobre este pago. "
                "Hay que esperar a que Stripe la resuelva.")
TRANSFER_FAILED = ("Stripe no pudo transferir el pago al profesional. El dinero sigue reservado en ObraMap; "
                   "inténtalo de nuevo más tarde.")
NOT_READY = ("La cuenta de cobro del profesional no está activa. Pídele que revise sus datos en Stripe "
             "desde «Mi panel».")


def auto_confirm_at(p: Payment) -> datetime | None:
    if (p.job.work_done_at and p.status == PaymentStatus.held and not p.transfer_id and not p.refund_id
            and not p.dispute_open):
        return p.job.work_done_at + timedelta(days=settings.AUTO_CONFIRM_DAYS)
    return None


def payment_out(p: Payment) -> PaymentOut:
    return PaymentOut(
        id=p.id, job_id=p.job_id, job_title=p.job.title, job_status=p.job.status.value,
        contractor_id=p.contractor_id, amount_cents=p.amount_cents, fee_cents=p.fee_cents,
        payout_cents=p.payout_cents, currency=p.currency, status=p.status.value,
        releasing=p.status == PaymentStatus.held and p.transfer_id is not None,
        refunding=p.status in (PaymentStatus.held, PaymentStatus.released) and p.refund_id is not None,
        work_done=p.job.work_done_at is not None,
        dispute_open=p.dispute_open, dispute_reason=p.dispute_reason, dispute_resolution=p.dispute_resolution,
        transfer_error=p.transfer_error, auto_confirm_at=auto_confirm_at(p),
        created_at=p.created_at, updated_at=p.updated_at,
    )


async def _locked_payment(db: AsyncSession, job_id: int) -> Payment | None:
    return await db.scalar(select(Payment).where(Payment.job_id == job_id).with_for_update(of=Payment)
                           .execution_options(populate_existing=True))


async def contractor_ready(db: AsyncSession, contractor_id: int) -> ContractorProfile | None:
    """The contractor's profile if their Stripe account can receive transfers. Asks Stripe directly when
    the flag is off (account.updated may have been missed). The caller commits."""
    prof = await db.get(ContractorProfile, contractor_id)
    if not prof or not prof.stripe_account_id:
        return None
    if not prof.payouts_enabled:
        prof.payouts_enabled = await bg_io(ss.account_ready, prof.stripe_account_id)
    return prof if prof.payouts_enabled else None


async def start_transfer(db: AsyncSession, p: Payment, prof: ContractorProfile) -> None:
    """Ask Stripe for the transfer (amount − fee) from the held charge; transfer.created marks it released.
    One function for client confirm, admin release and auto-confirm. A Stripe error is stored on the payment
    (shown to the client, retry possible) and re-raised; the status is never touched here."""
    try:
        p.transfer_id = await bg_io(ss.create_transfer, payment_id=p.id, job_id=p.job_id,
                                    amount_cents=p.payout_cents, destination=prof.stripe_account_id,
                                    charge_id=p.charge_id, attempt=p.transfer_attempt)
    except stripe.StripeError as e:
        log.warning("Transfer for payment %s failed: %s", p.id, e.user_message or e)
        p.transfer_error = f"La transferencia falló ({e.code or type(e).__name__}). El dinero sigue reservado."[:255]
        if isinstance(e, stripe.InvalidRequestError) and not isinstance(e, stripe.IdempotencyError):
            p.transfer_attempt += 1  # definitive: Stripe cached this error under the old idempotency key
        raise
    p.transfer_error = None


async def _refund(p: Payment, attempt: str) -> None:
    """Refund the client. After a transfer the money is first pulled back from the contractor (with separate
    charges a refund never touches the transfer)."""
    if p.transfer_id and p.released_at:
        await bg_io(ss.reverse_transfer, payment_id=p.id, transfer_id=p.transfer_id)
    p.refund_id = await bg_io(ss.create_refund, payment_id=p.id, payment_intent_id=p.payment_intent_id,
                              attempt=attempt)


@router.get("/mine", response_model=list[PaymentOut])
async def my_payments(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Payment).where(or_(Payment.client_id == user.id, Payment.contractor_id == user.id))
                            .order_by(Payment.created_at.desc()))
    return [payment_out(p) for p in rows]


@router.post("/jobs/{job_id}/checkout", response_model=RedirectOut)
async def checkout(job_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
                   conversation_id: int | None = Query(None)):
    """The amount always comes from the accepted quote in the DB, never from the browser.
    `conversation_id` only changes where Stripe sends the user back (the chat instead of the dashboard).
    Double click / second tab: while a session is open the same URL comes back, never a second session."""
    job = await lock_job(db, job_id, owner=user)
    if job.status != JobStatus.in_progress:
        raise HTTPException(status.HTTP_409_CONFLICT, "Primero acepta un presupuesto")
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.status == QuoteStatus.accepted))
    if not q:
        raise HTTPException(status.HTTP_409_CONFLICT, "No hay presupuesto aceptado")
    if q.price_cents < max(settings.MIN_PAYMENT_CENTS, ss.MIN_CHARGE_CENTS):
        raise HTTPException(status.HTTP_409_CONFLICT, f"El importe mínimo para pagar es {min_price_text()}")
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
        state, url = await bg_io(ss.checkout_state, p.checkout_session_id)
        if state == "open" and url:
            return RedirectOut(url=url)  # the same payable session: at most one charge
        # a completed session (paid, or async payment in flight) must not get a second, payable session;
        # a session whose async payment failed is also "complete" but is over → new attempt
        if state == "complete" and p.status != PaymentStatus.failed:
            raise HTTPException(status.HTTP_409_CONFLICT, "Tu pago se está confirmando. Actualiza en unos segundos.")

    session_id, url = await bg_io(ss.create_checkout, payment_id=p.id, job_id=job.id, title=job.title,
                                         amount_cents=p.amount_cents, email=user.email,
                                         attempt=p.checkout_session_id or "first", conversation_id=conversation_id)
    p.checkout_session_id = session_id
    await db.commit()
    return RedirectOut(url=url)


@router.post("/jobs/{job_id}/done", response_model=PaymentOut)
async def mark_done(job_id: int, bg: BackgroundTasks, user: User = Depends(require_contractor),
                    db: AsyncSession = Depends(get_db)):
    """The hired contractor says the work is finished; only the client's confirmation (or the automatic
    one after AUTO_CONFIRM_DAYS) releases the money."""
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
                           text=f"🔨 {user.name} ha marcado la obra como terminada. Revísala y confirma para "
                                f"liberar el pago. Si hay un problema, abre una disputa. Sin respuesta en "
                                f"{settings.AUTO_CONFIRM_DAYS} días se confirmará automáticamente.")
    await db.commit()
    bg.add_task(notifications.work_done, job.owner.email, job.owner.name, job.title, user.name,
                settings.AUTO_CONFIRM_DAYS)
    await db.refresh(p)
    return payment_out(p)


@router.post("/jobs/{job_id}/confirm", response_model=PaymentOut)
async def confirm_completion(job_id: int, bg: BackgroundTasks, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    """Client confirms the work is done → transfer (amount − fee) to the contractor."""
    job = await lock_job(db, job_id, owner=user)
    p = await _locked_payment(db, job.id)
    if p and p.status == PaymentStatus.disputed:
        raise HTTPException(status.HTTP_409_CONFLICT, BANK_DISPUTE)
    if p and p.dispute_open:
        raise HTTPException(status.HTTP_409_CONFLICT, "Hay una disputa abierta: ObraMap la está revisando")
    if job.status != JobStatus.in_progress or not p or p.status != PaymentStatus.held or not p.charge_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "El pago aún no está reservado")
    if p.transfer_id or p.refund_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "El pago ya se está procesando")
    prof = await contractor_ready(db, p.contractor_id)
    if not prof:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
    try:
        await start_transfer(db, p, prof)
    except stripe.StripeError:
        await db.commit()  # keep the visible error and the next idempotency attempt
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, TRANSFER_FAILED)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"👍 {user.name} ha confirmado que la obra está terminada. Transfiriendo el pago…")
    await db.commit()
    await db.refresh(p)
    return payment_out(p)


@router.post("/jobs/{job_id}/cancel", response_model=PaymentOut | None)
async def cancel_job(job_id: int, bg: BackgroundTasks, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    """Cancel an in-progress job. Paid money is refunded (status → refunded via webhook).
    Not after the contractor marked the work done: then the client opens a dispute instead.
    Also retries the refund of an already cancelled job whose refund failed."""
    job = await lock_job(db, job_id, owner=user)
    p = await _locked_payment(db, job.id)
    retry = job.status == JobStatus.cancelled and p and p.status == PaymentStatus.held and not p.refund_id
    if job.status != JobStatus.in_progress and not retry:
        raise HTTPException(status.HTTP_409_CONFLICT, "Solo se pueden cancelar obras en curso")
    if p and p.status == PaymentStatus.disputed:
        raise HTTPException(status.HTTP_409_CONFLICT, BANK_DISPUTE)
    if p and p.dispute_open:
        raise HTTPException(status.HTTP_409_CONFLICT, "Hay una disputa abierta: la resolverá ObraMap")
    if p and (p.transfer_id or p.status == PaymentStatus.released):
        raise HTTPException(status.HTTP_409_CONFLICT, "El pago ya se transfirió al profesional")
    if p and p.status == PaymentStatus.held and job.work_done_at and not retry:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "El profesional ya marcó la obra como terminada. Si algo no está bien, abre una "
                            "disputa y ObraMap decidirá sobre el pago.")
    if p and p.status == PaymentStatus.held and not p.refund_id:
        await _refund(p, f"retry-{int(time.time())}" if retry else "1")
    elif p and p.status in (PaymentStatus.pending, PaymentStatus.failed, PaymentStatus.cancelled) \
            and p.checkout_session_id:
        # a retry after a failure/expiry keeps that status while its new session is open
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


@router.post("/jobs/{job_id}/dispute", response_model=PaymentOut)
async def open_dispute(job_id: int, data: DisputeIn, bg: BackgroundTasks, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    """«Abrir disputa» (client): freezes the held money; an admin then refunds or releases it."""
    job = await lock_job(db, job_id, owner=user)
    p = await _locked_payment(db, job.id)
    if (job.status != JobStatus.in_progress or not p or p.status != PaymentStatus.held
            or p.transfer_id or p.refund_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Solo puedes abrir una disputa sobre un pago reservado")
    if p.dispute_open:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya hay una disputa abierta sobre esta obra")
    p.dispute_opened_at, p.dispute_reason = datetime.now(timezone.utc), data.reason
    p.dispute_resolved_at = p.dispute_resolution = None
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"⚖️ {user.name} ha abierto una disputa: «{data.reason[:300]}». El pago queda "
                                "congelado hasta que ObraMap la resuelva.")
    await db.commit()
    pro = await db.get(User, p.contractor_id)
    bg.add_task(notifications.dispute_opened, user.email, user.name, job.title, data.reason, for_client=True)
    bg.add_task(notifications.dispute_opened, pro.email, pro.name, job.title, data.reason, for_client=False)
    await db.refresh(p)
    return payment_out(p)


# ── admin: in-app disputes (ADMIN_EMAILS) ──
async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.email.lower() not in settings.ADMIN_EMAILS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo para administradores de ObraMap")
    return user


def admin_out(p: Payment) -> AdminPaymentOut:
    return AdminPaymentOut(**payment_out(p).model_dump(), client_id=p.client_id,
                           dispute_opened_at=p.dispute_opened_at, stripe_dispute_status=p.stripe_dispute_status)


@router.get("/admin/disputes", response_model=list[AdminPaymentOut])
async def admin_disputes(_: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Open in-app disputes and bank chargebacks (the latter are only shown: Stripe/the bank decide)."""
    rows = await db.scalars(select(Payment).where(or_(
        (Payment.dispute_opened_at.is_not(None)) & (Payment.dispute_resolved_at.is_(None)),
        Payment.status == PaymentStatus.disputed)).order_by(Payment.updated_at))
    return [admin_out(p) for p in rows]


@router.post("/admin/{payment_id}/resolve", response_model=AdminPaymentOut)
async def admin_resolve(payment_id: int, data: ResolveIn, bg: BackgroundTasks, _: User = Depends(require_admin),
                        db: AsyncSession = Depends(get_db)):
    """refund: back to the client (reversing the transfer first if it already happened);
    release: transfer to the contractor. Statuses still change only in the webhook."""
    job_id = await db.scalar(select(Payment.job_id).where(Payment.id == payment_id))
    if job_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pago no encontrado")
    await lock_job(db, job_id)
    p = await _locked_payment(db, job_id)
    if p.status == PaymentStatus.disputed:
        raise HTTPException(status.HTTP_409_CONFLICT, "Disputa bancaria: la resuelven el banco y Stripe")
    frozen = p.dispute_open and p.status == PaymentStatus.held and not p.transfer_id and not p.refund_id
    if data.action == "release":
        if not frozen:
            raise HTTPException(status.HTTP_409_CONFLICT, "No hay una disputa abierta con dinero reservado")
        prof = await contractor_ready(db, p.contractor_id)
        if not prof:
            raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
        try:
            await start_transfer(db, p, prof)
        except stripe.StripeError:
            await db.commit()
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, TRANSFER_FAILED)
        text = "⚖️ ObraMap ha resuelto la disputa a favor del profesional. Transfiriendo el pago…"
    else:
        after_transfer = p.status == PaymentStatus.released and p.transfer_id and not p.refund_id
        if not frozen and not after_transfer:
            raise HTTPException(status.HTTP_409_CONFLICT, "No hay una disputa abierta sobre este pago")
        await _refund(p, f"admin-{int(time.time())}")
        text = "⚖️ ObraMap ha resuelto a favor del cliente: se le devolverá el pago."
    if p.dispute_open:
        p.dispute_resolved_at, p.dispute_resolution = datetime.now(timezone.utc), data.action
    await chat.post_system(db, bg, job_id=job_id, contractor_id=p.contractor_id, text=text)
    await db.commit()
    await db.refresh(p)
    for uid in (p.client_id, p.contractor_id):
        u = await db.get(User, uid)
        bg.add_task(notifications.dispute_resolved, u.email, u.name, p.job.title, data.action)
    return admin_out(p)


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
