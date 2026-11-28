"""Stripe webhook: the ONLY place where payment statuses change.
Raw body + signature check; idempotent by event.id (stored in the same transaction as the effects)."""
import logging

import stripe
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.jobs import lock_job
from app.core.db import get_db
from app.models.contractor_profile import ContractorProfile
from app.models.job import Job, JobStatus
from app.models.payment import Payment, PaymentStatus, StripeEvent
from app.models.user import User
from app.services import chat, notifications
from app.services.notifications import eur
from app.services import stripe_service as ss

router = APIRouter(tags=["stripe"])
log = logging.getLogger("obramap.stripe")


@router.post("/stripe/webhook", include_in_schema=False)
async def stripe_webhook(request: Request, bg: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    payload = await request.body()  # raw bytes: required for the signature
    try:
        event = ss.verify_event(payload, request.headers.get("stripe-signature"))
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(400, "Invalid signature")

    db.add(StripeEvent(id=event.id, type=event.type))
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return {"received": True, "duplicate": True}

    handler = HANDLERS.get(event.type)
    if handler:
        await handler(db, event.data.object.to_dict(), bg)  # SDK 17 objects are not dicts
    await db.commit()  # event id and its effects commit together → retry-safe
    return {"received": True}


async def _payment(db: AsyncSession, obj, *, by_intent: str | None = None) -> Payment | None:
    """Find the payment, then lock job → payment (same order as the API, so no deadlocks)."""
    if ss.is_foreign(obj.get("metadata")):
        return None  # another deployment (e.g. local dev) on the same Stripe test account
    if by_intent:
        pid = await db.scalar(select(Payment.id).where(Payment.payment_intent_id == by_intent))
    else:
        pid = (obj.get("metadata") or {}).get("payment_id")
    if not pid:
        return None
    job_id = await db.scalar(select(Payment.job_id).where(Payment.id == int(pid)))
    if job_id is None:
        return None
    await lock_job(db, job_id)
    return await db.scalar(select(Payment).where(Payment.id == int(pid)).with_for_update(of=Payment)
                           .execution_options(populate_existing=True))


async def on_checkout_paid(db, session, bg):
    if session.get("payment_status") != "paid":
        return  # async method: wait for checkout.session.async_payment_succeeded
    p = await _payment(db, session)
    if not p:
        return
    intent = session["payment_intent"]
    if p.status not in (PaymentStatus.pending, PaymentStatus.cancelled, PaymentStatus.failed):
        if intent != p.payment_intent_id:
            if not ss.is_own(session.get("metadata")):
                # not provably ours (e.g. a dev server on the same Stripe account): never refund it
                log.error("Paid session %s for payment %s is not tagged by this deployment: no refund", session["id"], p.id)
                return
            # a second session got paid for the same job → never keep the duplicate money
            log.warning("Duplicate payment %s for payment %s: refunding", intent, p.id)
            await run_in_threadpool(ss.create_refund, payment_id=p.id, payment_intent_id=intent)
        return
    if not ss.is_own(session.get("metadata")) and session["id"] != p.checkout_session_id:
        log.error("Paid session %s for payment %s is not ours: ignored", session["id"], p.id)
        return
    if p.checkout_session_id and session["id"] != p.checkout_session_id:
        # an older session was paid: it wins, the current one must not stay payable
        await run_in_threadpool(ss.expire_checkout, p.checkout_session_id)
        p.checkout_session_id = session["id"]
    p.payment_intent_id = intent
    p.charge_id = await run_in_threadpool(ss.charge_of, p.payment_intent_id)
    p.status = PaymentStatus.held
    job = await db.get(Job, p.job_id)
    if job.status == JobStatus.cancelled:
        # client cancelled while paying → give the money back straight away
        p.refund_id = await run_in_threadpool(ss.create_refund, payment_id=p.id, payment_intent_id=p.payment_intent_id)
        return
    pro = await db.get(User, p.contractor_id)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"💳 Pago de {eur(p.amount_cents)} reservado en ObraMap. El profesional ya puede "
                                "empezar; el dinero se libera cuando el cliente confirme la obra.")
    bg.add_task(notifications.payment_held, pro.email, pro.name, job.title, p.amount_cents)


async def on_checkout_failed(db, session, bg):
    p = await _payment(db, session)
    if p and p.status == PaymentStatus.pending:
        p.status = PaymentStatus.failed


async def on_checkout_expired(db, session, bg):
    p = await _payment(db, session)
    if p and p.status == PaymentStatus.pending and p.checkout_session_id == session["id"]:
        p.status = PaymentStatus.cancelled


async def on_transfer_created(db, transfer, bg):
    p = await _payment(db, transfer)
    if not p or p.status != PaymentStatus.held:
        return
    p.status = PaymentStatus.released
    p.transfer_id = transfer["id"]
    job = await db.get(Job, p.job_id)
    job.status = JobStatus.completed
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == p.contractor_id)
                     .values(jobs_completed=ContractorProfile.jobs_completed + 1))
    pro = await db.get(User, p.contractor_id)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"🎉 Obra completada. ObraMap ha transferido {eur(p.payout_cents)} al profesional.")
    bg.add_task(notifications.payout_sent, pro.email, pro.name, job.title, p.payout_cents)


async def on_charge_refunded(db, charge, bg):
    if not charge.get("refunded"):  # partial refunds are not used by ObraMap
        return
    p = await _payment(db, charge, by_intent=charge.get("payment_intent"))
    if not p or p.status != PaymentStatus.held:
        return
    p.status = PaymentStatus.refunded
    job = await db.get(Job, p.job_id)
    job.status = JobStatus.cancelled
    client = await db.get(User, p.client_id)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"↩ Reembolso de {eur(p.amount_cents)} realizado al cliente.")
    bg.add_task(notifications.refunded, client.email, client.name, job.title, p.amount_cents)


async def on_refund_failed(db, refund, bg):
    p = await _payment(db, refund, by_intent=refund.get("payment_intent"))
    if not p or p.refund_id != refund["id"]:
        return
    p.refund_id = None  # money is still held: the client can retry from the dashboard
    log.error("Refund %s failed for payment %s", refund["id"], p.id)
    client = await db.get(User, p.client_id)
    bg.add_task(notifications.refund_failed, client.email, client.name, p.job.title)


async def on_account_updated(db, account, bg):
    prof = await db.scalar(select(ContractorProfile).where(ContractorProfile.stripe_account_id == account["id"]))
    if prof:
        prof.payouts_enabled = ss.account_is_ready(account)


HANDLERS = {
    "checkout.session.completed": on_checkout_paid,
    "checkout.session.async_payment_succeeded": on_checkout_paid,
    "checkout.session.async_payment_failed": on_checkout_failed,
    "checkout.session.expired": on_checkout_expired,
    "transfer.created": on_transfer_created,
    "charge.refunded": on_charge_refunded,
    "refund.failed": on_refund_failed,
    "account.updated": on_account_updated,
}
