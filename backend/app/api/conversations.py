"""Messenger REST + WebSocket. Only the two participants can read or write a conversation
(everyone else gets 404, so ids cannot be probed). Writes are REST; the socket only pushes events."""
import logging
import secrets
import time
from datetime import datetime, timezone

import jwt
from fastapi import (APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, UploadFile, WebSocket,
                     WebSocketDisconnect, status)
from fastapi.responses import FileResponse
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.contractors import MAX_BYTES, clean_image
from app.api.quotes import submit_quote
from app.core import db as dbmod
from app.core.config import CHAT_UPLOAD_DIR, settings
from app.core.db import get_db
from app.core.deps import get_current_user
from app.core.security import chat_start_limiter, decode_token, message_limiter, upload_limiter
from app.models.contractor_profile import ContractorProfile
from app.models.conversation import ChatReport, Conversation, Message, MessageKind, RequestStatus
from app.models.job import Job, JobStatus
from app.models.payment import Payment, PaymentStatus
from app.models.quote import Quote, QuoteStatus
from app.models.user import Role, User
from app.schemas.conversation import (INFO_ITEMS, ArchiveIn, ConversationDetail, ConversationOut, InfoAnswerIn,
                                      InfoCard, InfoItem, InfoRequestIn, JobBrief, MessageIn, MessageOut, Party,
                                      QuoteCard, ReadIn, ReportIn, RequestIn, StartIn, UnreadOut)
from app.schemas.quote import QuoteIn
from app.services import chat, notifications

router = APIRouter(prefix="/conversations", tags=["messages"])
ws_router = APIRouter(tags=["messages"])
log = logging.getLogger("obramap.chat")

_NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Conversación no encontrada")
_MEDIA = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


# ── output helpers ──
def message_out(m: Message, c: Conversation, viewer: int) -> MessageOut:
    other_read = c.contractor_last_read if viewer == c.client_id else c.client_last_read
    q = m.quote
    return MessageOut(
        id=m.id, conversation_id=m.conversation_id, sender_id=m.sender_id, mine=m.sender_id == viewer,
        kind=m.kind.value, text=m.body,
        photo_url=f"/api/conversations/{c.id}/photos/{m.photo}" if m.photo else None,
        quote=QuoteCard(id=q.id, price_cents=q.price_cents, days=q.days, message=q.message,
                        status=q.status.value) if q else None,
        info=_info_card(m) if m.kind == MessageKind.info_request else None,
        contact_warning=m.contact_warning, is_auto=m.is_auto, read=m.sender_id == viewer and other_read >= m.id,
        created_at=m.created_at,
    )


def _info_card(m: Message) -> InfoCard:
    meta = m.meta or {}  # old requests (before 0010) have no meta: empty, still answerable
    answers = meta.get("answers")
    return InfoCard(items=[InfoItem(key=k, label=INFO_ITEMS[k]) for k in meta.get("items", []) if k in INFO_ITEMS],
                    note=meta.get("note"), answered=answers is not None, answers=answers)


def _unanswered_info():
    """info_request messages the client has not answered yet (`->>` is NULL for JSON null and no meta)."""
    return and_(Message.kind == MessageKind.info_request, Message.meta["answers"].astext.is_(None))


def _avatar(prof: ContractorProfile | None) -> str | None:
    return f"/uploads/{prof.photos[0]}" if prof and prof.photos else None


def _deal(c: Conversation, role: str, q: Quote | None, pay: Payment | None, info_pending: bool = False) -> dict:
    """Deal state shared by the list (filters) and the chat header (buttons). DB values only.
    info_pending: an info_request in this chat still waits for the client's answers."""
    j = c.job
    hired = q is not None and q.status == QuoteStatus.accepted
    pst = pay.status if pay and hired else None
    has_offer = q is not None and q.status == QuoteStatus.pending and j is not None and j.status == JobStatus.open
    in_prog = j is not None and j.status == JobStatus.in_progress and hired
    if role == "client":
        needs = has_offer or info_pending or (in_prog and pst in (None, PaymentStatus.pending, PaymentStatus.cancelled,
                                                  PaymentStatus.failed)) \
            or (in_prog and pst == PaymentStatus.held and j.work_done_at is not None and not pay.transfer_id)
    else:
        needs = (c.request_status == RequestStatus.pending and c.initiator_id != c.contractor_id) \
            or (in_prog and pst == PaymentStatus.held and j.work_done_at is None)
    return dict(hired=hired, pay_status=pst, has_offer=has_offer, needs_action=bool(needs) and c.blocked_by is None)


def _base(c: Conversation, uid: int, unread: int, last: Message | None, prof: ContractorProfile | None,
          deal: dict) -> dict:
    role = chat.participant_role(c, uid)
    other = c.contractor if role == "client" else c.client
    j = c.job
    return dict(
        id=c.id, my_role=role,
        other=Party(id=other.id, name=other.name, role=other.role.value,
                    avatar_url=_avatar(prof) if role == "client" else None),
        job=JobBrief(id=j.id, title=j.title, status=j.status.value, category=j.category.value,
                     budget_cents=j.budget_cents) if j else None,
        request_status=c.request_status.value, initiated_by_me=c.initiator_id == uid,
        blocked=c.blocked_by is not None, blocked_by_me=c.blocked_by == uid,
        unread=unread or 0, last_message=message_out(last, c, uid) if last else None,
        last_message_at=c.last_message_at,
        archived=c.client_archived if role == "client" else c.contractor_archived,
        has_offer=deal["has_offer"], needs_action=deal["needs_action"],
        other_online=chat.hub.online(other.id), other_last_seen=chat.hub.last_seen(other.id),
    )


def _my_last_read(uid: int):
    return case((Conversation.client_id == uid, Conversation.client_last_read),
                else_=Conversation.contractor_last_read)


def _unread_expr(uid: int):
    return (select(func.count(Message.id))
            .where(Message.conversation_id == Conversation.id, Message.id > _my_last_read(uid),
                   or_(Message.sender_id.is_(None), Message.sender_id != uid))
            .correlate(Conversation).scalar_subquery())


async def _load(db: AsyncSession, conv_id: int, user: User, *, lock=False) -> Conversation:
    stmt = select(Conversation).where(Conversation.id == conv_id,
                                      or_(Conversation.client_id == user.id, Conversation.contractor_id == user.id))
    if lock:
        stmt = stmt.with_for_update(of=Conversation).execution_options(populate_existing=True)
    c = await db.scalar(stmt)
    if not c:
        raise _NOT_FOUND
    chat.hub.touch(user.id)  # polling fallback keeps the user "online" (no offline email)
    return c


async def _detail(db: AsyncSession, c: Conversation, user: User) -> ConversationDetail:
    unread = await db.scalar(select(_unread_expr(user.id)).where(Conversation.id == c.id))
    last = await db.scalar(select(Message).where(Message.conversation_id == c.id).order_by(Message.id.desc()).limit(1))
    prof = await db.get(ContractorProfile, c.contractor_id)
    pay = await db.scalar(select(Payment).where(Payment.job_id == c.job_id)) if c.job_id else None
    q = await db.scalar(select(Quote).where(Quote.job_id == c.job_id, Quote.contractor_id == c.contractor_id)) \
        if c.job_id else None
    role = chat.participant_role(c, user.id)
    job_open = c.job is not None and c.job.status == JobStatus.open
    info_pending = role == "client" and bool(await db.scalar(
        select(Message.id).where(Message.conversation_id == c.id, _unanswered_info()).limit(1)))
    deal = _deal(c, role, q, pay, info_pending)
    hired = deal["hired"]
    return ConversationDetail(
        **_base(c, user.id, unread, last, prof, deal),
        other_last_read=c.contractor_last_read if role == "client" else c.client_last_read,
        payment_status=pay.status.value if pay and hired else None,
        payment_amount_cents=pay.amount_cents if pay and hired else None,
        work_done=bool(c.job and c.job.work_done_at and hired),
        hired=hired, quote_id=q.id if q else None, quote_status=q.status.value if q else None,
        can_quote=role == "contractor" and job_open and c.blocked_by is None and c.request_status != RequestStatus.declined
                  and (q is None or q.status in (QuoteStatus.withdrawn, QuoteStatus.rejected)),
        protected=bool(pay and hired and pay.status in (PaymentStatus.held, PaymentStatus.released,
                                                                PaymentStatus.disputed)),
        dispute_open=bool(pay and hired and pay.dispute_open),
    )


# ── list / start ──
@router.get("", response_model=list[ConversationOut])
async def list_conversations(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
                             job_id: int | None = Query(None)):
    chat.hub.touch(user.id)
    stmt = (select(Conversation, _unread_expr(user.id))
            .where(or_(Conversation.client_id == user.id, Conversation.contractor_id == user.id)))
    if job_id is not None:
        stmt = stmt.where(Conversation.job_id == job_id)
    rows = (await db.execute(stmt.order_by(Conversation.last_message_at.desc()).limit(200))).all()
    if not rows:
        return []
    ids = [c.id for c, _ in rows]
    last_ids = select(func.max(Message.id)).where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id)
    lasts = {m.conversation_id: m for m in await db.scalars(select(Message).where(Message.id.in_(last_ids)))}
    profs = {p.user_id: p for p in await db.scalars(
        select(ContractorProfile).where(ContractorProfile.user_id.in_({c.contractor_id for c, _ in rows})))}
    job_ids = {c.job_id for c, _ in rows if c.job_id}
    quotes = {(q.job_id, q.contractor_id): q for q in await db.scalars(select(Quote).where(Quote.job_id.in_(job_ids)))}
    pays = {p.job_id: p for p in await db.scalars(select(Payment).where(Payment.job_id.in_(job_ids)))}
    as_client = [c.id for c, _ in rows if c.client_id == user.id]
    info_wait = set((await db.scalars(select(Message.conversation_id).distinct().where(
        Message.conversation_id.in_(as_client), _unanswered_info()))).all()) if as_client else set()
    out = []
    for c, n in rows:
        role = chat.participant_role(c, user.id)
        deal = _deal(c, role, quotes.get((c.job_id, c.contractor_id)), pays.get(c.job_id), c.id in info_wait)
        out.append(ConversationOut(**_base(c, user.id, n, lasts.get(c.id), profs.get(c.contractor_id), deal)))
    return out


@router.get("/unread", response_model=UnreadOut)
async def unread_total(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    chat.hub.touch(user.id)
    n = await db.scalar(select(func.coalesce(func.sum(_unread_expr(user.id)), 0))
                        .where(or_(Conversation.client_id == user.id, Conversation.contractor_id == user.id)))
    return UnreadOut(unread=n or 0)


@router.post("", response_model=ConversationDetail)
async def start_conversation(data: StartIn, bg: BackgroundTasks, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    """Open (or reuse) the chat for this client–contractor pair and job."""
    if user.role == Role.client:
        if not data.contractor_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Falta el profesional")
        pro = await db.scalar(select(User).join(ContractorProfile, ContractorProfile.user_id == User.id)
                              .where(User.id == data.contractor_id, User.role == Role.contractor,
                                     User.is_active.is_(True)))
        if not pro:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Profesional no encontrado")
        job = None
        if data.job_id is not None:
            job = await db.get(Job, data.job_id)
            if not job or job.owner_id != user.id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
        client_id, contractor_id = user.id, pro.id
    else:
        if not data.job_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Falta la obra")
        if not await db.get(ContractorProfile, user.id):
            raise HTTPException(status.HTTP_409_CONFLICT, "Crea tu perfil de profesional para escribir a clientes")
        job = await db.get(Job, data.job_id)
        if not job:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
        mine = await db.scalar(select(Quote.status).where(Quote.job_id == job.id, Quote.contractor_id == user.id))
        if job.status != JobStatus.open and mine != QuoteStatus.accepted:
            raise HTTPException(status.HTTP_409_CONFLICT, "La obra ya no está abierta")
        client_id, contractor_id = job.owner_id, user.id

    job_id = job.id if job else None
    pair = and_(Conversation.client_id == client_id, Conversation.contractor_id == contractor_id)
    c = await db.scalar(select(Conversation).where(pair, func.coalesce(Conversation.job_id, 0) == (job_id or 0)))
    if c is None:
        if await db.scalar(select(Conversation.id).where(pair, Conversation.blocked_by.is_not(None)).limit(1)):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No puedes escribir a este usuario")
        chat_start_limiter.check(f"u{user.id}")
        c = Conversation(client_id=client_id, contractor_id=contractor_id, job_id=job_id, initiator_id=user.id,
                         request_status=RequestStatus.pending if user.role == Role.client else RequestStatus.none)
        db.add(c)
        try:
            await db.flush()
        except IntegrityError:  # created concurrently by a double click
            await db.rollback()
            c = await db.scalar(select(Conversation).where(pair, func.coalesce(Conversation.job_id, 0) == (job_id or 0)))
    if data.text:
        await db.refresh(c)
        await _send_text(db, bg, c, user, data.text)
    await db.commit()
    c = await _load(db, c.id, user)
    return await _detail(db, c, user)


@router.get("/{conv_id}", response_model=ConversationDetail)
async def get_conversation(conv_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _detail(db, await _load(db, conv_id, user), user)


# ── messages ──
@router.get("/{conv_id}/messages", response_model=list[MessageOut])
async def list_messages(conv_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
                        before: int | None = Query(None, ge=1), after: int | None = Query(None, ge=0),
                        limit: int = Query(50, ge=1, le=100)):
    c = await _load(db, conv_id, user)
    stmt = select(Message).where(Message.conversation_id == c.id)
    if after is not None:  # polling fallback: only what is new
        rows = (await db.scalars(stmt.where(Message.id > after).order_by(Message.id).limit(limit))).all()
    else:
        if before is not None:
            stmt = stmt.where(Message.id < before)
        rows = list(reversed((await db.scalars(stmt.order_by(Message.id.desc()).limit(limit))).all()))
    return [message_out(m, c, user.id) for m in rows]


def _check_can_write(c: Conversation) -> None:
    if c.blocked_by is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Esta conversación está bloqueada")


async def _send_text(db, bg, c: Conversation, user: User, text: str) -> Message:
    _check_can_write(c)
    message_limiter.check(f"u{user.id}")
    warn = chat.has_contact(text) and not await chat.payment_protected(db, c.job_id)
    m = chat.add_message(db, c, sender_id=user.id, kind=MessageKind.text, body=text, contact_warning=warn)
    await db.flush()
    bg.add_task(chat.deliver, m.id)
    await _maybe_auto_reply(db, bg, c, user, m)
    return m


async def _maybe_auto_reply(db, bg, c: Conversation, user: User, first: Message) -> None:
    """The contractor's auto-reply answers the client's first message in a conversation, once."""
    if user.id != c.client_id:
        return
    earlier = await db.scalar(select(Message.id).where(Message.conversation_id == c.id, Message.id != first.id,
                                                       Message.sender_id.in_([c.client_id, c.contractor_id])).limit(1))
    if earlier:
        return
    prof = await db.get(ContractorProfile, c.contractor_id)
    if not prof or not prof.auto_reply:
        return
    a = chat.add_message(db, c, sender_id=c.contractor_id, kind=MessageKind.text, body=prof.auto_reply, is_auto=True)
    await db.flush()
    bg.add_task(chat.deliver, a.id)


@router.post("/{conv_id}/messages", response_model=MessageOut, status_code=201)
async def send_message(conv_id: int, data: MessageIn, bg: BackgroundTasks, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user, lock=True)
    m = await _send_text(db, bg, c, user, data.text)
    await db.commit()
    await db.refresh(m)
    return message_out(m, c, user.id)


@router.post("/{conv_id}/photos", response_model=MessageOut, status_code=201)
async def send_photo(conv_id: int, file: UploadFile, bg: BackgroundTasks, text: str = Form("", max_length=2000),
                     user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user, lock=True)
    _check_can_write(c)
    message_limiter.check(f"u{user.id}")
    upload_limiter.check(f"u{user.id}")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "La foto supera 5 MB")
    data, ext = await clean_image(data)  # decoded + re-encoded, never the browser's content-type
    name = f"c{c.id}_{secrets.token_hex(12)}{ext}"
    CHAT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (CHAT_UPLOAD_DIR / name).write_bytes(data)
    from app.schemas.job import clean_text
    body = clean_text(text)
    warn = bool(body) and chat.has_contact(body) and not await chat.payment_protected(db, c.job_id)
    m = chat.add_message(db, c, sender_id=user.id, kind=MessageKind.photo, body=body, photo=name, contact_warning=warn)
    await db.commit()
    await db.refresh(m)
    bg.add_task(chat.deliver, m.id)
    return message_out(m, c, user.id)


@router.get("/{conv_id}/photos/{name}", include_in_schema=False)
async def get_photo(conv_id: int, name: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user)
    # only names stored on this conversation's messages → no path traversal, no cross-chat access
    if not await db.scalar(select(Message.id).where(Message.conversation_id == c.id, Message.photo == name)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    path = CHAT_UPLOAD_DIR / name
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    return FileResponse(path, media_type=_MEDIA.get(path.suffix, "application/octet-stream"),
                        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.post("/{conv_id}/read", status_code=204)
async def mark_read(conv_id: int, data: ReadIn, bg: BackgroundTasks, user: User = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user, lock=True)
    top = await db.scalar(select(func.max(Message.id)).where(Message.conversation_id == c.id)) or 0
    upto = min(data.last_id, top)
    attr = "client_last_read" if c.client_id == user.id else "contractor_last_read"
    if upto > getattr(c, attr):
        setattr(c, attr, upto)
        await db.commit()
        bg.add_task(chat.push_read, c, user.id, upto)


# ── deal inside the chat ──
@router.post("/{conv_id}/request", response_model=ConversationDetail)
async def answer_request(conv_id: int, data: RequestIn, bg: BackgroundTasks, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    """The client wrote first: the contractor takes the job request ("Aceptar encargo") or declines it."""
    c = await _load(db, conv_id, user, lock=True)
    if c.contractor_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo el profesional puede responder al encargo")
    _check_can_write(c)
    if c.request_status != RequestStatus.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este encargo ya está respondido")
    c.request_status = RequestStatus.accepted if data.accept else RequestStatus.declined
    text = (f"🤝 {user.name} ha aceptado el encargo" + (" y te enviará un presupuesto." if c.job_id else ".")
            if data.accept else f"✖ {user.name} ha rechazado el encargo.")
    m = chat.add_message(db, c, sender_id=None, kind=MessageKind.system, body=text)
    await db.commit()
    bg.add_task(chat.deliver, m.id)
    return await _detail(db, await _load(db, c.id, user), user)


@router.post("/{conv_id}/quote", response_model=MessageOut, status_code=201)
async def send_quote_card(conv_id: int, data: QuoteIn, bg: BackgroundTasks, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    """Proposal card: an ordinary Quote (same rules as the map form) shown as a card in the chat."""
    c = await _load(db, conv_id, user)
    if c.contractor_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo el profesional puede enviar presupuestos")
    _check_can_write(c)
    if not c.job_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta conversación no está vinculada a una obra")
    if c.request_status == RequestStatus.declined:
        raise HTTPException(status.HTTP_409_CONFLICT, "Rechazaste este encargo")
    message_limiter.check(f"u{user.id}")
    q, _ = await submit_quote(db, user, c.job_id, data)  # locks the job first (same lock order as payments)
    c = await _load(db, conv_id, user, lock=True)
    if c.request_status == RequestStatus.pending:
        c.request_status = RequestStatus.accepted  # sending a price answers the request
    m = chat.add_message(db, c, sender_id=user.id, kind=MessageKind.quote, body=q.message, quote_id=q.id)
    await db.commit()
    await db.refresh(m)
    bg.add_task(chat.deliver, m.id)
    return message_out(m, c, user.id)


@router.post("/{conv_id}/info-request", response_model=MessageOut, status_code=201)
async def info_request(conv_id: int, data: InfoRequestIn, bg: BackgroundTasks, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    """Contractor asks for photos / measurements before quoting: a checklist card in the chat."""
    c = await _load(db, conv_id, user, lock=True)
    if c.contractor_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo el profesional puede pedir detalles")
    _check_can_write(c)
    message_limiter.check(f"u{user.id}")
    keys = list(dict.fromkeys(data.items))
    body = "\n".join(INFO_ITEMS[k] for k in keys)
    if data.note:
        body += f"\n\n{data.note}"
    m = chat.add_message(db, c, sender_id=user.id, kind=MessageKind.info_request, body=body,
                         meta={"items": keys, "note": data.note, "answers": None})
    await db.commit()
    await db.refresh(m)
    bg.add_task(chat.deliver, m.id)
    return message_out(m, c, user.id)


def _info_summary(a: dict) -> str:
    lines = ["📋 Detalles de la obra"]
    if a.get("size_m2") is not None:
        lines.append(f"📐 {a['size_m2']:g} m²")
    floor, lift = a.get("floor"), a.get("elevator")
    if floor is not None or lift is not None:
        parts = []
        if floor is not None:
            parts.append("Planta baja" if floor == 0 else f"Planta {floor}")
        if lift is not None:
            parts.append("con ascensor" if lift else "sin ascensor")
        text = " · ".join(parts)
        lines.append(f"🏢 {text[0].upper()}{text[1:]}")
    if a.get("access"):
        lines.append(f"🚗 {a['access']}")
    if a.get("dates"):
        lines.append(f"📅 {a['dates']}")
    if a.get("budget_cents") is not None:
        lines.append(f"💶 {notifications.eur(a['budget_cents'])}")
    if a.get("note"):
        lines.append(f"📝 {a['note']}")
    return "\n".join(lines)


@router.post("/{conv_id}/info-request/{msg_id}/answer", response_model=MessageOut)
async def answer_info_request(conv_id: int, msg_id: int, data: InfoAnswerIn, bg: BackgroundTasks,
                              user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The client fills the contractor's checklist; answers are stored on the request card and summarised
    in a text message. Photos are sent separately through POST /{conv_id}/photos."""
    c = await _load(db, conv_id, user, lock=True)
    if c.client_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo el cliente puede responder")
    _check_can_write(c)
    req = await db.scalar(select(Message).where(Message.id == msg_id, Message.conversation_id == c.id,
                                                Message.kind == MessageKind.info_request))
    if not req:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Solicitud no encontrada")
    if (req.meta or {}).get("answers") is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya respondiste a esta solicitud")
    message_limiter.check(f"u{user.id}")
    answers = data.model_dump(exclude_none=True)
    req.meta = {"items": [], "note": None, **(req.meta or {}), "answers": answers}  # new dict → JSONB update
    summary = _info_summary(answers)
    warn = chat.has_contact(summary) and not await chat.payment_protected(db, c.job_id)
    s = chat.add_message(db, c, sender_id=user.id, kind=MessageKind.text, body=summary, contact_warning=warn)
    await db.commit()
    await db.refresh(req)
    bg.add_task(chat.deliver, s.id)
    bg.add_task(chat.hub.send, c.contractor_id, {"type": "info_answered", "conversation_id": c.id,
                                                 "message_id": req.id})
    return message_out(req, c, user.id)


@router.post("/{conv_id}/archive", status_code=204)
async def archive(conv_id: int, data: ArchiveIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user, lock=True)
    setattr(c, "client_archived" if c.client_id == user.id else "contractor_archived", data.archived)
    await db.commit()


# ── safety ──
@router.post("/{conv_id}/block", response_model=ConversationDetail)
async def block(conv_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user)
    if c.blocked_by is not None and c.blocked_by != user.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta conversación ya está bloqueada")
    # the block covers every chat between the pair, so a new conversation cannot bypass it
    await db.execute(update(Conversation).where(Conversation.client_id == c.client_id,
                                                Conversation.contractor_id == c.contractor_id,
                                                Conversation.blocked_by.is_(None)).values(blocked_by=user.id))
    await db.commit()
    return await _detail(db, await _load(db, conv_id, user, lock=True), user)


@router.post("/{conv_id}/unblock", response_model=ConversationDetail)
async def unblock(conv_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user)
    if c.blocked_by != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo quien bloqueó puede desbloquear")
    await db.execute(update(Conversation).where(Conversation.client_id == c.client_id,
                                                Conversation.contractor_id == c.contractor_id,
                                                Conversation.blocked_by == user.id).values(blocked_by=None))
    await db.commit()
    return await _detail(db, await _load(db, conv_id, user, lock=True), user)


@router.post("/{conv_id}/report", status_code=204)
async def report(conv_id: int, data: ReportIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await _load(db, conv_id, user)
    message_limiter.check(f"u{user.id}")
    db.add(ChatReport(conversation_id=c.id, reporter_id=user.id, reason=data.reason))
    await db.commit()
    log.warning("Chat report: conversation=%s reporter=%s", c.id, user.id)


# ── WebSocket: push only. Auth = the same httpOnly JWT cookie; Origin must be ours (no CSWSH). ──
@ws_router.websocket("/ws")
async def websocket(ws: WebSocket):
    if ws.headers.get("origin") not in settings.CORS_ORIGINS:
        await ws.close(code=1008)
        return
    try:
        claims = decode_token(ws.cookies.get(settings.COOKIE_NAME) or "")
        uid = int(claims["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        await ws.close(code=1008)
        return
    async with dbmod.SessionLocal() as db:
        u = await db.get(User, uid)
        if not u or not u.is_active:
            await ws.close(code=1008)
            return
    await ws.accept()
    if chat.hub.add(uid, ws):
        await chat.broadcast_presence(uid, True)
    targets: dict[int, int | None] = {}  # conversation id → other participant (checked once per socket)
    last_typing = 0.0
    try:
        await ws.send_json({"type": "hello", "user_id": uid})
        while True:
            msg = await ws.receive_json()
            if datetime.now(timezone.utc).timestamp() > claims["exp"]:
                await ws.close(code=4401)  # session expired: the page reconnects after a new login
                break
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "ping":
                await ws.send_json({"type": "pong"})
            elif msg.get("type") == "typing" and isinstance(msg.get("conversation_id"), int):
                now = time.monotonic()
                if now - last_typing < 2:  # throttle
                    continue
                last_typing = now
                cid = msg["conversation_id"]
                if cid not in targets and len(targets) < 200:
                    targets[cid] = await chat.typing_target(uid, cid)
                if targets.get(cid):
                    await chat.hub.send(targets[cid], {"type": "typing", "conversation_id": cid, "user_id": uid})
    except (WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        if chat.hub.remove(uid, ws):
            await chat.broadcast_presence(uid, False)
