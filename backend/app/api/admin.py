"""admin.html — disputes (ADMIN_EMAILS with a confirmed address; every endpoint checks it: 401 / 403).
Two kinds, never mixed: the in-app dispute («Abrir disputa», the admin decides) and the bank chargeback
(charge.dispute.*: Stripe and the bank decide, money actions stay blocked until it is closed).
Money actions need a second confirmation (password, or CONFIRMAR for Google-only admins), run under the
job → payment row locks (a double click or a second tab gets 409) and are written to the append-only journal.
Payment statuses still change only in the Stripe webhook."""
import time
from datetime import datetime, timedelta, timezone

import stripe
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool as bg_io
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.conversations import _MEDIA
from app.api.jobs import lock_job
from app.api.payments import NOT_READY, TRANSFER_FAILED, _locked_payment, _refund, contractor_ready, start_transfer
from app.core.config import CHAT_UPLOAD_DIR
from app.core.db import get_db
from app.core.deps import check_reauth, require_admin
from app.core.security import admin_limiter
from app.models.conversation import Conversation, Message, MessageKind
from app.models.payment import AdminAction, Payment, PaymentStatus, StripeEvent
from app.models.quote import Quote, QuoteStatus
from app.models.user import User
from app.schemas.admin import (Actions, ChargebackInfo, ChatMessage, DisputeDetail, DisputeList, DisputeRow,
                               JournalItem, Party, ResolveIn, Split, Stats, TimelineItem)
from app.services import chat, notifications
from app.services import stripe_service as ss
from app.services.notifications import eur

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

DASHBOARD = "https://dashboard.stripe.com/test"  # test mode only (stripe_enabled refuses live keys)
HAS_DISPUTE = or_(Payment.dispute_opened_at.is_not(None), Payment.stripe_dispute_id.is_not(None))
OPEN_STATES = ("open", "waiting_stripe")
STRIPE_LABELS = {
    "checkout.session.completed": "Stripe: pago completado (Checkout)",
    "checkout.session.async_payment_succeeded": "Stripe: pago diferido confirmado",
    "checkout.session.async_payment_failed": "Stripe: pago diferido fallido",
    "checkout.session.expired": "Stripe: sesión de pago caducada",
    "transfer.created": "Stripe: transferencia al profesional creada",
    "charge.refunded": "Stripe: reembolso al cliente completado",
    "refund.failed": "Stripe: el reembolso ha fallado",
    "charge.dispute.created": "Stripe: contracargo abierto por el banco",
    "charge.dispute.updated": "Stripe: contracargo actualizado",
    "charge.dispute.closed": "Stripe: contracargo cerrado",
}


# ── classification ──
def _state(p: Payment) -> str:
    if p.status == PaymentStatus.disputed:
        return "waiting_stripe"
    if p.dispute_open:
        return "open"
    if p.dispute_resolution == "refund" or p.status == PaymentStatus.refunded:
        return "resolved_client"
    if p.dispute_resolution == "release" or p.status == PaymentStatus.released:
        return "resolved_pro"
    return "closed"  # chargeback won, the deal continues (money held until the client confirms)


def _transfer_state(p: Payment) -> str:
    if not p.transfer_id:
        return "none"
    if p.status == PaymentStatus.refunded and p.released_at:
        return "reversed"
    return "done" if p.released_at else "requested"


def _days_left(due: datetime | None) -> int | None:
    if not due:
        return None
    return int((due - datetime.now(timezone.utc)).total_seconds() // 86400)


def _party(u: User) -> Party:
    return Party(id=u.id, name=u.name, email=u.email)


async def _cb_opened(db: AsyncSession, ids: list[int]) -> dict[int, datetime]:
    """When each chargeback arrived (charge.dispute.created webhook)."""
    if not ids:
        return {}
    rows = await db.execute(select(StripeEvent.payment_id, func.min(StripeEvent.received_at))
                            .where(StripeEvent.type == "charge.dispute.created", StripeEvent.payment_id.in_(ids))
                            .group_by(StripeEvent.payment_id))
    return dict(rows.all())


def _row(p: Payment, users: dict[int, User], cb_opened: dict[int, datetime]) -> DisputeRow:
    chargeback = p.stripe_dispute_id is not None
    return DisputeRow(
        payment_id=p.id, job_id=p.job_id, job_title=p.job.title, kind="chargeback" if chargeback else "internal",
        state=_state(p), client=_party(users[p.client_id]), contractor=_party(users[p.contractor_id]),
        amount_cents=p.amount_cents, fee_cents=p.fee_cents, payout_cents=p.payout_cents, currency=p.currency,
        payment_status=p.status.value, transfer_state=_transfer_state(p), refund_requested=p.refund_id is not None,
        reason=p.dispute_reason or p.stripe_dispute_reason,
        opened_at=p.dispute_opened_at or cb_opened.get(p.id) or (p.updated_at if chargeback else None),
        resolved_at=p.dispute_resolved_at, resolution=p.dispute_resolution,
        stripe_dispute_status=p.stripe_dispute_status, stripe_due_by=p.stripe_dispute_due_by,
        days_left=_days_left(p.stripe_dispute_due_by) if p.status == PaymentStatus.disputed else None,
    )


def _urgency(r: DisputeRow):
    """Open chargebacks by evidence deadline, then open in-app disputes oldest first, then the rest newest first."""
    far = datetime.max.replace(tzinfo=timezone.utc)
    if r.state == "waiting_stripe":
        return (0, (r.stripe_due_by or far).timestamp())
    if r.state == "open":
        return (1, (r.opened_at or far).timestamp())
    return (2, -(r.resolved_at or r.opened_at or datetime.min.replace(tzinfo=timezone.utc)).timestamp())


async def _users(db: AsyncSession, pays) -> dict[int, User]:
    ids = {i for p in pays for i in (p.client_id, p.contractor_id)}
    return {u.id: u for u in await db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


async def _payment(db: AsyncSession, payment_id: int) -> Payment:
    p = await db.scalar(select(Payment).where(Payment.id == payment_id, HAS_DISPUTE))
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Disputa no encontrada")
    return p


# ── list + counter ──
@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db)):
    """Counter for the «Admin» link (loaded once per page, not per click)."""
    pays = (await db.scalars(select(Payment).where(HAS_DISPUTE))).all()
    return {"open": sum(_state(p) in OPEN_STATES for p in pays)}


@router.get("/disputes", response_model=DisputeList)
async def disputes(filter: str = Query("open", pattern="^(open|resolved|chargebacks|all)$"),
                   q: str = Query("", max_length=100), db: AsyncSession = Depends(get_db)):
    pays = (await db.scalars(select(Payment).where(HAS_DISPUTE).order_by(Payment.id.desc()).limit(1000))).all()
    users = await _users(db, pays)
    cb = await _cb_opened(db, [p.id for p in pays if p.stripe_dispute_id])
    rows = [_row(p, users, cb) for p in pays]
    since = datetime.now(timezone.utc) - timedelta(days=30)
    closed_cb = set((await db.scalars(select(StripeEvent.payment_id).where(
        StripeEvent.type == "charge.dispute.closed", StripeEvent.received_at >= since))).all())
    stats = Stats(
        open=sum(r.state in OPEN_STATES for r in rows),
        blocked_cents=sum(r.amount_cents for r in rows
                          if r.state in OPEN_STATES and r.payment_status in ("held", "disputed")),
        resolved_30d=sum((r.resolved_at is not None and r.resolved_at >= since) or
                         (r.kind == "chargeback" and r.state not in OPEN_STATES and r.payment_id in closed_cb)
                         for r in rows),
    )
    if filter == "open":
        rows = [r for r in rows if r.state in OPEN_STATES]
    elif filter == "resolved":
        rows = [r for r in rows if r.state not in OPEN_STATES]
    elif filter == "chargebacks":
        rows = [r for r in rows if r.kind == "chargeback"]
    if needle := q.strip().lower():
        rows = [r for r in rows if needle in " ".join((
            str(r.payment_id), r.job_title, r.client.name, r.client.email, r.contractor.name, r.contractor.email,
            r.reason or "")).lower()]
    return DisputeList(stats=stats, items=sorted(rows, key=_urgency))


# ── detail ──
def _split(p: Payment, action: str, stripe_fee: int | None) -> Split:
    fee = stripe_fee or 0
    if action == "refund":
        paid_out = p.payout_cents if p.transfer_id and p.released_at else 0
        return Split(client_gets_cents=p.amount_cents, contractor_gets_cents=0, contractor_returns_cents=paid_out,
                     platform_keeps_cents=-fee, stripe_fee_cents=stripe_fee)
    return Split(client_gets_cents=0, contractor_gets_cents=p.payout_cents, contractor_returns_cents=0,
                 platform_keeps_cents=p.fee_cents - fee, stripe_fee_cents=stripe_fee)


def _actions(p: Payment) -> Actions:
    if p.status == PaymentStatus.disputed:
        return Actions(refund=False, release=False, blocked_reason="Contracargo abierto: el banco y Stripe deciden. "
                                                                   "Las acciones se desbloquean cuando Stripe lo cierre.")
    if not p.dispute_open:
        return Actions(refund=False, release=False, blocked_reason="Esta disputa ya está resuelta o no hay una "
                                                                   "disputa abierta.")
    if p.refund_id:
        return Actions(refund=False, release=False, blocked_reason="Reembolso en curso: esperando a Stripe.")
    return Actions(refund=p.status in (PaymentStatus.held, PaymentStatus.released),
                   release=p.status == PaymentStatus.held and not p.transfer_id)


async def _timeline(db: AsyncSession, p: Payment, journal: list[AdminAction]) -> list[TimelineItem]:
    job = p.job
    items = [TimelineItem(at=job.created_at, kind="job", text=f"Obra publicada: «{job.title}»")]
    q = await db.scalar(select(Quote).where(Quote.id == p.quote_id))
    if q:
        items.append(TimelineItem(at=q.created_at, kind="quote",
                                  text=f"Presupuesto de {eur(q.price_cents)}"
                                       + (" (aceptado)" if q.status == QuoteStatus.accepted else "")))
    items.append(TimelineItem(at=p.created_at, kind="checkout", text=f"Pago iniciado: {eur(p.amount_cents)}"))
    for ev in await db.scalars(select(StripeEvent).where(StripeEvent.payment_id == p.id)):
        items.append(TimelineItem(at=ev.received_at, kind="stripe", text=STRIPE_LABELS.get(ev.type, f"Stripe: {ev.type}")))
    if job.work_done_at:
        items.append(TimelineItem(at=job.work_done_at, kind="done", text="El profesional marcó la obra como «Hecho»"))
    if p.dispute_opened_at:
        items.append(TimelineItem(at=p.dispute_opened_at, kind="dispute",
                                  text=f"El cliente abrió una disputa: «{(p.dispute_reason or '')[:300]}»"))
    if p.released_at:
        items.append(TimelineItem(at=p.released_at, kind="transfer",
                                  text=f"Transferencia de {eur(p.payout_cents)} al profesional"))
    if p.dispute_resolved_at:
        who = "cliente" if p.dispute_resolution == "refund" else "profesional"
        items.append(TimelineItem(at=p.dispute_resolved_at, kind="resolved", text=f"Disputa resuelta a favor del {who}"))
    for a in journal:
        what = {"refund": "decidió «Devolver al cliente»", "release": "decidió «Pagar al profesional»",
                "view_chat": "abrió el chat"}.get(a.action, a.action)
        items.append(TimelineItem(at=a.created_at, kind="admin", text=f"Admin {a.admin_email} {what}"))
    return sorted(items, key=lambda i: i.at)


def _journal_out(a: AdminAction) -> JournalItem:
    return JournalItem(id=a.id, at=a.created_at, admin_email=a.admin_email, action=a.action, payment_id=a.payment_id,
                       amount_cents=a.amount_cents, comment=a.comment)


async def _chargeback(p: Payment) -> ChargebackInfo | None:
    if not p.stripe_dispute_id:
        return None
    st = p.stripe_dispute_status
    outcome = st if st in ("won", "lost") else None
    reversal = None
    if st == "lost":
        if not (p.transfer_id and p.released_at):
            reversal = "not_needed"
        else:
            try:
                reversed_, total = await bg_io(ss.transfer_reversed, p.transfer_id)
                reversal = "done" if total and reversed_ >= total else ("partial" if reversed_ else "failed")
            except stripe.StripeError:
                reversal = "failed"
    return ChargebackInfo(dispute_id=p.stripe_dispute_id, status=st, reason=p.stripe_dispute_reason,
                          due_by=p.stripe_dispute_due_by, dashboard_url=f"{DASHBOARD}/disputes/{p.stripe_dispute_id}",
                          outcome=outcome, reversal=reversal)


@router.get("/disputes/{payment_id}", response_model=DisputeDetail)
async def dispute_detail(payment_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    p = await _payment(db, payment_id)
    users = await _users(db, [p])
    stripe_fee = None
    if p.charge_id:
        try:
            stripe_fee = await bg_io(ss.charge_fee, p.charge_id)
        except stripe.StripeError:
            stripe_fee = None  # shown as «no disponible»; never blocks the page
    journal = (await db.scalars(select(AdminAction).where(AdminAction.payment_id == p.id)
                                .order_by(AdminAction.id))).all()
    return DisputeDetail(
        row=_row(p, users, await _cb_opened(db, [p.id])), timeline=await _timeline(db, p, journal), actions=_actions(p),
        preview={"refund": _split(p, "refund", stripe_fee), "release": _split(p, "release", stripe_fee)},
        chargeback=await _chargeback(p),
        payment_dashboard_url=f"{DASHBOARD}/payments/{p.payment_intent_id}" if p.payment_intent_id else None,
        journal=[_journal_out(a) for a in reversed(journal)], needs_password=admin.password_hash is not None)


# ── chat (read only; every view is journaled) ──
async def _conversation(db: AsyncSession, p: Payment) -> Conversation | None:
    return await db.scalar(select(Conversation).where(Conversation.job_id == p.job_id,
                                                      Conversation.client_id == p.client_id,
                                                      Conversation.contractor_id == p.contractor_id))


@router.get("/disputes/{payment_id}/messages", response_model=list[ChatMessage])
async def dispute_chat(payment_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    p = await _payment(db, payment_id)
    db.add(AdminAction(admin_id=admin.id, admin_email=admin.email, action="view_chat", payment_id=p.id))
    await db.commit()
    c = await _conversation(db, p)
    if not c:
        return []
    names = {c.client_id: c.client.name, c.contractor_id: c.contractor.name}
    out = []
    for m in await db.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.id).limit(2000)):
        side = "system" if m.sender_id is None else ("client" if m.sender_id == c.client_id else "contractor")
        out.append(ChatMessage(
            id=m.id, at=m.created_at, side=side, sender=names.get(m.sender_id, "ObraMap"), kind=m.kind.value,
            body=m.body, price_cents=m.quote.price_cents if m.kind == MessageKind.quote and m.quote else None,
            photo_url=f"/api/admin/disputes/{p.id}/photos/{m.id}" if m.photo else None))
    return out


@router.get("/disputes/{payment_id}/photos/{message_id}", include_in_schema=False)
async def dispute_photo(payment_id: int, message_id: int, db: AsyncSession = Depends(get_db)):
    p = await _payment(db, payment_id)
    c = await _conversation(db, p)
    m = await db.get(Message, message_id)
    if not c or not m or m.conversation_id != c.id or not m.photo:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    path = CHAT_UPLOAD_DIR / m.photo
    if "/" in m.photo or "\\" in m.photo or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    return FileResponse(path, media_type=_MEDIA.get(path.suffix.lower(), "application/octet-stream"),
                        headers={"Cache-Control": "private, no-store"})


@router.get("/actions", response_model=list[JournalItem])
async def journal(limit: int = Query(100, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(AdminAction).order_by(AdminAction.id.desc()).limit(limit))
    return [_journal_out(a) for a in rows]


# ── decisions ──
@router.post("/disputes/{payment_id}/resolve", response_model=DisputeDetail, dependencies=[Depends(admin_limiter)])
async def resolve(payment_id: int, data: ResolveIn, bg: BackgroundTasks, admin: User = Depends(require_admin),
                  db: AsyncSession = Depends(get_db)):
    """refund: the whole amount back to the client (a transfer already paid out is reversed first);
    release: transfer amount − platform fee to the contractor. One decision per dispute."""
    await check_reauth(admin, data.password, data.confirm, "CONFIRMAR")
    job_id = await db.scalar(select(Payment.job_id).where(Payment.id == payment_id, HAS_DISPUTE))
    if job_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Disputa no encontrada")
    await lock_job(db, job_id)
    p = await _locked_payment(db, job_id)  # a second tab / double click waits here, then sees it resolved
    allowed = _actions(p)
    if not getattr(allowed, data.action):
        raise HTTPException(status.HTTP_409_CONFLICT, allowed.blocked_reason or "Esta acción no es posible ahora")
    if data.action == "release":
        prof = await contractor_ready(db, p.contractor_id)
        if not prof:
            raise HTTPException(status.HTTP_409_CONFLICT, NOT_READY)
        try:
            await start_transfer(db, p, prof)
        except stripe.StripeError:
            await db.commit()  # keeps the visible error and the next idempotency attempt; the dispute stays open
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, TRANSFER_FAILED)
        amount, who = p.payout_cents, "del profesional: se le transfieren"
    else:
        await _refund(p, f"admin-{int(time.time())}")
        amount, who = p.amount_cents, "del cliente: se le devuelven"
    p.dispute_resolved_at, p.dispute_resolution = datetime.now(timezone.utc), data.action
    db.add(AdminAction(admin_id=admin.id, admin_email=admin.email, action=data.action, payment_id=p.id,
                       amount_cents=amount, comment=data.comment))
    await chat.post_system(db, bg, job_id=job_id, contractor_id=p.contractor_id,
                           text=f"⚖️ ObraMap ha resuelto la disputa a favor {who} {eur(amount)}. "
                                f"Decisión: «{data.comment[:500]}»")
    await db.commit()
    users = await _users(db, [p])
    for uid in (p.client_id, p.contractor_id):
        u = users[uid]
        got = (amount if (data.action == "refund") == (uid == p.client_id) else None)
        bg.add_task(notifications.dispute_resolved, u.email, u.name, p.job.title, data.action, data.comment, got)
    return await dispute_detail(p.id, admin, db)
