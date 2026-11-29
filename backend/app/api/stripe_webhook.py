"""Stripe webhook: the ONLY place where payment statuses change.
Raw body + signature check; idempotent by event.id (stored in the same transaction as the effects).
Events may arrive late, twice or out of order: every handler re-checks the current state under the row lock."""
import logging
from datetime import datetime, timezone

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

PAYABLE = (PaymentStatus.pending, PaymentStatus.cancelled, PaymentStatus.failed)  # no money held yet
TOUCHED = "stripe_payment_id"  # db.info key: the payment _payment() found for the current event


@router.post("/stripe/webhook", include_in_schema=False)
async def stripe_webhook(request: Request, bg: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    payload = await request.body()  # raw bytes: required for the signature
    try:
        event = ss.verify_event(payload, request.headers.get("stripe-signature"))
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(400, "Invalid signature")

    ev = StripeEvent(id=event.id, type=event.type)
    db.add(ev)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return {"received": True, "duplicate": True}

    handler = HANDLERS.get(event.type)
    if handler:
        await handler(db, event.data.object.to_dict(), bg)  # SDK 17 objects are not dicts
    ev.payment_id = db.info.pop(TOUCHED, None)  # admin timeline: which payment this event was about
    await db.commit()  # event id and its effects commit together → retry-safe
    return {"received": True}


async def _payment(db: AsyncSession, obj, *, intent: str | None = None, charge: str | None = None) -> Payment | None:
    """Find the payment (metadata payment_id, else by payment intent, else by charge), then lock
    job → payment (same order as the API, so no deadlocks). Disputes carry no metadata of ours."""
    if ss.is_foreign(obj.get("metadata")):
        return None  # another deployment (e.g. local dev) on the same Stripe test account
    pid = (obj.get("metadata") or {}).get("payment_id")
    if not pid and intent:
        pid = await db.scalar(select(Payment.id).where(Payment.payment_intent_id == intent))
    if not pid and charge:
        pid = await db.scalar(select(Payment.id).where(Payment.charge_id == charge))
    if not pid:
        return None
    job_id = await db.scalar(select(Payment.job_id).where(Payment.id == int(pid)))
    if job_id is None:
        return None
    await lock_job(db, job_id)
    db.info[TOUCHED] = int(pid)
    return await db.scalar(select(Payment).where(Payment.id == int(pid)).with_for_update(of=Payment)
                           .execution_options(populate_existing=True))


async def on_checkout_paid(db, session, bg):
    if session.get("payment_status") != "paid":
        return  # async method: wait for checkout.session.async_payment_succeeded
    p = await _payment(db, session)
    if not p:
        return
    intent = session["payment_intent"]
    if p.status not in PAYABLE:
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
    client = await db.get(User, p.client_id)
    bg.add_task(notifications.payment_held_client, client.email, client.name, job.title, p.amount_cents)


async def on_checkout_failed(db, session, bg):
    """Declined / failed async payment of the CURRENT session → failed; the client can pay again."""
    p = await _payment(db, session)
    if p and p.status in PAYABLE and p.checkout_session_id == session["id"]:
        p.status = PaymentStatus.failed


async def on_checkout_expired(db, session, bg):
    p = await _payment(db, session)
    if p and p.status in (PaymentStatus.pending, PaymentStatus.failed) and p.checkout_session_id == session["id"]:
        p.status = PaymentStatus.cancelled


async def _finish_release(db, p: Payment, bg) -> None:
    p.status = PaymentStatus.released
    job = await db.get(Job, p.job_id)
    job.status = JobStatus.completed
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == p.contractor_id)
                     .values(jobs_completed=ContractorProfile.jobs_completed + 1))
    pro = await db.get(User, p.contractor_id)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"🎉 Obra completada. ObraMap ha transferido {eur(p.payout_cents)} al profesional.")
    bg.add_task(notifications.payout_sent, pro.email, pro.name, job.title, p.payout_cents)


async def on_transfer_created(db, transfer, bg):
    p = await _payment(db, transfer)
    if not p or p.released_at or p.status not in (PaymentStatus.held, PaymentStatus.disputed):
        return
    p.transfer_id = transfer["id"]
    p.released_at = datetime.now(timezone.utc)
    if p.status == PaymentStatus.held:
        await _finish_release(db, p, bg)
    # disputed: the transfer is recorded; the job completes when the bank dispute is won


async def on_charge_refunded(db, charge, bg):
    if not charge.get("refunded"):  # partial refunds are not used by ObraMap
        return
    intent = charge.get("payment_intent")
    p = await _payment(db, charge, intent=intent)
    if not p or (p.payment_intent_id and p.payment_intent_id != intent):
        return  # not ours, or the refund of a duplicate charge
    if p.status in PAYABLE and p.payment_intent_id is None and ss.is_own(charge.get("metadata")):
        # processed before checkout.session.completed: remember the charge so the late event is a no-op
        p.payment_intent_id, p.charge_id = intent, charge.get("id")
    elif p.status not in (PaymentStatus.held, PaymentStatus.released):
        return
    p.status = PaymentStatus.refunded
    job = await db.get(Job, p.job_id)
    job.status = JobStatus.cancelled
    client = await db.get(User, p.client_id)
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text=f"↩ Reembolso de {eur(p.amount_cents)} realizado al cliente.")
    bg.add_task(notifications.refunded, client.email, client.name, job.title, p.amount_cents)


async def on_refund_failed(db, refund, bg):
    p = await _payment(db, refund, intent=refund.get("payment_intent"))
    if not p or p.refund_id != refund["id"]:
        return
    p.refund_id = None  # money is still held: the client (or the admin) can retry
    if p.dispute_resolution == "refund":
        p.dispute_resolved_at = p.dispute_resolution = None  # back to the admin's list
    log.error("Refund %s failed for payment %s", refund["id"], p.id)
    client = await db.get(User, p.client_id)
    bg.add_task(notifications.refund_failed, client.email, client.name, p.job.title)


async def _dispute_payment(db, dispute) -> Payment | None:
    intent = dispute.get("payment_intent")
    p = await _payment(db, dispute, intent=intent, charge=dispute.get("charge"))
    if p or not intent:
        return p
    # the dispute can arrive before checkout.session.completed linked intent/charge to the payment:
    # the intent's own metadata says which payment it is — only when this deployment tagged it
    md = await run_in_threadpool(ss.intent_metadata, intent)
    return await _payment(db, {"metadata": md}) if ss.is_own(md) else None


async def on_dispute_created(db, dispute, bg):
    """Bank chargeback: the money is frozen (no transfer) until Stripe closes the dispute."""
    p = await _dispute_payment(db, dispute)
    if p and p.status in PAYABLE and p.payment_intent_id is None:
        # early dispute: remember intent + charge so the late checkout.session.completed is a no-op
        # (it then sees a non-payable payment with the same intent → neither "held" nor a duplicate refund)
        p.payment_intent_id, p.charge_id = dispute.get("payment_intent"), dispute.get("charge")
    elif not p or p.status not in (PaymentStatus.held, PaymentStatus.released, PaymentStatus.disputed):
        return
    p.stripe_dispute_id = dispute["id"]
    _dispute_fields(p, dispute)
    if p.status == PaymentStatus.disputed:
        return
    p.status = PaymentStatus.disputed
    log.warning("Chargeback %s on payment %s (%s)", dispute["id"], p.id, dispute.get("reason"))
    await chat.post_system(db, bg, job_id=p.job_id, contractor_id=p.contractor_id,
                           text="🏦 El banco del cliente ha abierto una disputa (contracargo) sobre el pago. "
                                "El dinero queda congelado hasta que se resuelva.")


async def on_dispute_updated(db, dispute, bg):
    p = await _dispute_payment(db, dispute)
    if p and p.stripe_dispute_id == dispute["id"]:
        _dispute_fields(p, dispute)


def _dispute_fields(p: Payment, dispute) -> None:
    """Status, reason and the evidence deadline (shown on admin.html with the days left)."""
    p.stripe_dispute_status = dispute.get("status")
    p.stripe_dispute_reason = (dispute.get("reason") or "")[:40] or p.stripe_dispute_reason
    due = (dispute.get("evidence_details") or {}).get("due_by")
    if due:
        p.stripe_dispute_due_by = datetime.fromtimestamp(int(due), timezone.utc)


async def on_dispute_closed(db, dispute, bg):
    p = await _dispute_payment(db, dispute)
    if not p or p.status != PaymentStatus.disputed or (p.stripe_dispute_id and p.stripe_dispute_id != dispute["id"]):
        return
    st = p.stripe_dispute_status = dispute.get("status")
    job = await db.get(Job, p.job_id)
    if st == "lost":  # the cardholder got the money back through the bank
        p.status = PaymentStatus.refunded
        text = "🏦 El banco ha resuelto la disputa a favor del cliente y le ha devuelto el pago."
        if p.released_at and p.transfer_id:
            # the platform paid the bank; the contractor's payout is pulled back (same reversal key as an admin
            # refund, so it never happens twice). If their balance is empty Stripe refuses: README → «Chargeback».
            try:
                rev = await run_in_threadpool(ss.reverse_transfer, payment_id=p.id, transfer_id=p.transfer_id)
                log.warning("Chargeback lost on payment %s: transfer %s reversed (%s)", p.id, p.transfer_id, rev)
                text += " ObraMap ha recuperado la transferencia hecha al profesional."
            except stripe.StripeError as e:
                log.error("Chargeback lost on payment %s: reversal of %s failed (%s). Recover it manually.",
                          p.id, p.transfer_id, e.user_message or type(e).__name__)
        elif not p.released_at:
            job.status = JobStatus.cancelled
        await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id, text=text)
        return
    # won / warning_closed / prevented: back to where it was
    await chat.post_system(db, bg, job_id=job.id, contractor_id=p.contractor_id,
                           text="🏦 La disputa bancaria se ha cerrado sin devolución. El pago sigue su curso.")
    if not p.released_at:
        p.status = PaymentStatus.held
    elif job.status == JobStatus.completed:
        p.status = PaymentStatus.released
    else:
        await _finish_release(db, p, bg)  # the transfer arrived while the dispute was open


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
    "charge.dispute.created": on_dispute_created,
    "charge.dispute.updated": on_dispute_updated,
    "charge.dispute.closed": on_dispute_closed,
    "account.updated": on_account_updated,
}
