"""Messenger internals: in-process WebSocket hub, presence, system messages, delivery + offline email.
Writes go through REST; the socket only pushes events. Single process (like the rate limiter)."""
import asyncio
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import stripe
from fastapi import BackgroundTasks, WebSocket
from sqlalchemy import delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core import db as dbmod
from app.core.config import settings
from app.models.conversation import ChatReminder, Conversation, Message, MessageKind
from app.models.job import Job, JobStatus
from app.models.payment import Payment, PaymentStatus
from app.models.quote import Quote, QuoteStatus
from app.services import notifications

log = logging.getLogger("obramap.chat")
EMAIL_EVERY = timedelta(minutes=15)
ONLINE_GRACE_S = 45  # polling clients count as online this long after their last request

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\s.\-()]?){9,}")


def has_contact(text: str) -> bool:
    return bool(_EMAIL.search(text) or _PHONE.search(text))


class Hub:
    def __init__(self):
        self.sockets: dict[int, set[WebSocket]] = defaultdict(set)
        self.jti: dict[WebSocket, str] = {}  # which session opened the socket (single-session logout)
        self.seen: dict[int, float] = {}
        self.seen_at: dict[int, datetime] = {}  # wall clock, for "visto hace…"

    def add(self, uid: int, ws: WebSocket, jti: str | None = None) -> bool:
        """Returns True when this is the user's first open socket (→ came online)."""
        first = not self.sockets.get(uid)
        self.sockets[uid].add(ws)
        if jti:
            self.jti[ws] = jti
        return first

    async def close_user(self, uid: int, jti: str | None = None) -> None:
        """Revoked session(s): close the user's sockets (all, or only the one opened with this jti).
        4401 = the page stops reconnecting until the user logs in again."""
        for ws in list(self.sockets.get(uid, ())):
            if jti is None or self.jti.get(ws) == jti:
                try:
                    await ws.close(code=4401)
                except Exception:  # already closed
                    pass
                self.remove(uid, ws)

    def remove(self, uid: int, ws: WebSocket) -> bool:
        """Returns True when the user's last socket closed (→ went offline)."""
        had = ws in self.sockets.get(uid, ())
        self.sockets[uid].discard(ws)
        self.jti.pop(ws, None)
        if not self.sockets[uid]:
            self.sockets.pop(uid, None)
        self.touch(uid)
        return had and uid not in self.sockets

    def touch(self, uid: int) -> None:
        self.seen[uid] = time.monotonic()
        self.seen_at[uid] = datetime.now(timezone.utc)

    def last_seen(self, uid: int) -> datetime | None:
        return None if self.online(uid) else self.seen_at.get(uid)

    def online(self, uid: int) -> bool:
        return bool(self.sockets.get(uid)) or time.monotonic() - self.seen.get(uid, -1e9) < ONLINE_GRACE_S

    async def send(self, uid: int, payload: dict) -> None:
        for ws in list(self.sockets.get(uid, ())):
            try:
                await ws.send_json(payload)
            except Exception:  # closed socket: forget it
                self.remove(uid, ws)

    def reset(self) -> None:
        self.sockets.clear()
        self.jti.clear()
        self.seen.clear()
        self.seen_at.clear()


hub = Hub()


def participant_role(c: Conversation, uid: int) -> str | None:
    return "client" if c.client_id == uid else "contractor" if c.contractor_id == uid else None


def other_id(c: Conversation, uid: int) -> int:
    return c.contractor_id if c.client_id == uid else c.client_id


async def payment_protected(db, job_id: int | None) -> bool:
    """True once the client has paid inside ObraMap → no more 'pay inside' warnings."""
    if not job_id:
        return False
    st = await db.scalar(select(Payment.status).where(Payment.job_id == job_id))
    return st in (PaymentStatus.held, PaymentStatus.released, PaymentStatus.disputed)


def add_message(db, c: Conversation, **kw) -> Message:
    m = Message(conversation_id=c.id, **kw)
    db.add(m)
    c.last_message_at = datetime.now(timezone.utc)
    sender = kw.get("sender_id")
    # a new message brings an archived chat back to the recipient's inbox
    if sender != c.client_id:
        c.client_archived = False
    if sender != c.contractor_id:
        c.contractor_archived = False
    return m


async def post_system(db, bg: BackgroundTasks, *, job_id: int, contractor_id: int, text: str) -> None:
    """Status change → system message in the (job, contractor) conversation, if one exists.
    Delivered after the caller commits (background task); a rolled back message is simply not found."""
    convs = (await db.scalars(select(Conversation).where(Conversation.job_id == job_id,
                                                         Conversation.contractor_id == contractor_id))).all()
    for c in convs:
        m = add_message(db, c, sender_id=None, kind=MessageKind.system, body=text)
        await db.flush()
        bg.add_task(deliver, m.id)


async def deliver(message_id: int) -> None:
    """Push a committed message to both participants; email the recipient if offline (throttled)."""
    from app.api.conversations import message_out  # late import: api depends on this module
    async with dbmod.SessionLocal() as db:
        m = await db.get(Message, message_id)
        if not m:
            return
        c = await db.get(Conversation, m.conversation_id)
        for uid in (c.client_id, c.contractor_id):
            await hub.send(uid, {"type": "message", "conversation_id": c.id,
                                 "message": message_out(m, c, uid).model_dump(mode="json")})
        if m.sender_id is None or m.is_auto:
            return  # system events have their own emails; auto-replies answer someone who is online
        to = other_id(c, m.sender_id)
        if hub.online(to) or not (c.client if to == c.client_id else c.contractor).notify_messages:
            return  # online, or switched new-message emails off in «Mi cuenta»
        col = Conversation.client_emailed_at if to == c.client_id else Conversation.contractor_emailed_at
        now = datetime.now(timezone.utc)
        won = await db.scalar(update(Conversation).where(Conversation.id == c.id,
                                                         or_(col.is_(None), col < now - EMAIL_EVERY))
                              .values({col.key: now}).returning(Conversation.id))
        await db.commit()
        if not won:
            return
        rcpt, sender = (c.client, c.contractor) if to == c.client_id else (c.contractor, c.client)
        preview = {"photo": "📷 Foto", "quote": "💶 Nueva propuesta"}.get(m.kind.value, m.body)
        # blocking SMTP (retries + pauses) must not freeze the event loop: gunicorn kills a stuck worker
        await asyncio.to_thread(notifications.new_message, rcpt.email, rcpt.name, sender.name, preview[:200], c.id)


async def push_read(c: Conversation, reader_id: int, last_read: int) -> None:
    await hub.send(other_id(c, reader_id), {"type": "read", "conversation_id": c.id,
                                            "reader_id": reader_id, "last_read": last_read})



# ── presence + typing ──
async def partners(uid: int) -> set[int]:
    async with dbmod.SessionLocal() as db:
        rows = await db.execute(select(Conversation.client_id, Conversation.contractor_id)
                                .where(or_(Conversation.client_id == uid, Conversation.contractor_id == uid)))
        return {a if b == uid else b for a, b in rows}


async def broadcast_presence(uid: int, online: bool) -> None:
    payload = {"type": "presence", "user_id": uid, "online": online,
               "last_seen": None if online else datetime.now(timezone.utc).isoformat()}
    for other in await partners(uid):
        await hub.send(other, payload)


async def typing_target(uid: int, conv_id: int) -> int | None:
    """The other participant of conv_id, or None if uid is not in it."""
    async with dbmod.SessionLocal() as db:
        c = await db.get(Conversation, conv_id)
        if not c or participant_role(c, uid) is None or c.blocked_by is not None:
            return None
        return other_id(c, uid)


# ── "suele responder en…" (first reply of the contractor to chats opened by clients) ──
_STATS_SQL = text("""
WITH t AS (
  SELECT c.contractor_id,
    (SELECT min(m.created_at) FROM messages m WHERE m.conversation_id = c.id AND m.sender_id = c.client_id) AS asked,
    (SELECT min(m.created_at) FROM messages m WHERE m.conversation_id = c.id AND m.sender_id = c.contractor_id
                                                AND NOT m.is_auto) AS answered
  FROM conversations c
  WHERE c.initiator_id = c.client_id AND c.contractor_id = ANY(:ids)
    AND c.created_at > now() - interval '90 days')
SELECT contractor_id,
  count(*) AS threads,
  count(*) FILTER (WHERE answered IS NOT NULL AND answered - asked <= interval '24 hours') AS fast,
  avg(extract(epoch FROM answered - asked)) FILTER (WHERE answered IS NOT NULL) AS avg_s
FROM t
WHERE asked IS NOT NULL AND (answered IS NOT NULL OR asked < now() - interval '24 hours')
GROUP BY contractor_id
""")


async def response_stats(db, ids: list[int]) -> dict[int, tuple[int, float]]:
    """contractor id → (response rate % within 24 h, average first-reply hours). Unanswered chats younger
    than 24 h do not count yet; auto-replies never count as an answer."""
    if not ids:
        return {}
    out = {}
    for uid, threads, fast, avg_s in (await db.execute(_STATS_SQL, {"ids": list(ids)})).all():
        if threads >= settings.RESPONSE_STATS_MIN_THREADS and avg_s is not None:
            out[uid] = (round(100 * fast / threads), round(avg_s / 3600, 1))
    return out


# ── reminders (background loop started in main.lifespan) ──
async def _claim(db, key: str) -> bool:
    won = await db.scalar(pg_insert(ChatReminder).values(key=key).on_conflict_do_nothing()
                          .returning(ChatReminder.key))
    return won is not None


async def run_reminders() -> int:
    """Pending proposal for too long / work marked done but not confirmed → one system message
    in the chat + one email to the client. Idempotent through chat_reminders."""
    now = datetime.now(timezone.utc)
    sent, to_deliver, mails = 0, [], []
    async with dbmod.SessionLocal() as db:
        quotes = (await db.scalars(select(Quote).join(Job, Job.id == Quote.job_id).where(
            Quote.status == QuoteStatus.pending, Job.status == JobStatus.open,
            Quote.created_at < now - timedelta(hours=settings.REMIND_QUOTE_HOURS)))).all()
        for q in quotes:
            if not await _claim(db, f"quote:{q.id}:{q.price_cents}"):
                continue
            text_ = (f"⏰ Recordatorio: la propuesta de {q.contractor.name} ({notifications.eur(q.price_cents)}) "
                     "sigue pendiente. Acéptala o recházala para que sepa a qué atenerse.")
            to_deliver += await _system_to(db, q.job_id, q.contractor_id, text_)
            if q.job.owner.notify_reminders:  # «Mi cuenta» → Recordatorios
                mails.append((q.job.owner.email, q.job.owner.name, q.job.title, text_))
            sent += 1
        auto_after = timedelta(days=settings.AUTO_CONFIRM_DAYS)
        auto_jobs = []
        for j in await _awaiting_confirmation(db, now - timedelta(hours=settings.REMIND_CONFIRM_HOURS)):
            age = now - j.work_done_at
            if age >= auto_after:
                auto_jobs.append(j.id)  # handled below, one locked transaction per job
                continue
            final = age >= timedelta(hours=settings.REMIND_CONFIRM_FINAL_HOURS)
            if not await _claim(db, f"{'confirm2' if final else 'confirm'}:{j.id}"):
                continue
            days_left = max(1, -(-(auto_after - age) // timedelta(days=1)))  # ceil
            when = "mañana" if days_left == 1 else f"dentro de {days_left} días"
            text_ = (("⏰ Último recordatorio" if final else "⏰ Recordatorio")
                     + ": el profesional marcó la obra como terminada. Confírmala para liberar el pago, o abre "
                     f"una disputa si algo no está bien. Si no respondes, se confirmará automáticamente {when}.")
            to_deliver += await _system_to(db, j.id, await _hired(db, j.id), text_)
            if j.owner.notify_reminders:
                mails.append((j.owner.email, j.owner.name, j.title, text_))
            sent += 1
        await db.commit()
    for mid in to_deliver:
        await deliver(mid)
    for args in mails:
        await asyncio.to_thread(notifications.reminder, *args)
    for job_id in auto_jobs:
        try:
            sent += await auto_confirm(job_id)
        except Exception:  # one broken job must not stop the others
            log.exception("auto-confirm of job %s failed", job_id)
    return sent


def _confirmable():
    """Held money, work marked done, nothing in flight, no open in-app dispute (a bank chargeback
    has status 'disputed', so it is excluded by the status)."""
    return (Job.status == JobStatus.in_progress, Job.work_done_at.is_not(None),
            Payment.status == PaymentStatus.held, Payment.transfer_id.is_(None), Payment.refund_id.is_(None),
            Payment.charge_id.is_not(None),
            or_(Payment.dispute_opened_at.is_(None), Payment.dispute_resolved_at.is_not(None)))


async def _awaiting_confirmation(db, done_before: datetime) -> list[Job]:
    return list((await db.scalars(select(Job).join(Payment, Payment.job_id == Job.id)
                                  .where(*_confirmable(), Job.work_done_at < done_before))).all())


async def _hired(db, job_id: int) -> int | None:
    return await db.scalar(select(Quote.contractor_id).where(Quote.job_id == job_id,
                                                             Quote.status == QuoteStatus.accepted))


async def auto_confirm(job_id: int) -> int:
    """AUTO_CONFIRM_DAYS after "done" without confirmation or dispute → transfer like a client confirm.
    Idempotent: row locks + re-check (transfer_id set in the same commit) + the transfer's idempotency key.
    A Stripe error is stored on the payment and retried on the next run. Returns 1 if a transfer started."""
    from app.api.jobs import lock_job  # late import: api depends on this module
    from app.api.payments import _locked_payment, contractor_ready, start_transfer

    async with dbmod.SessionLocal() as db:
        job = await lock_job(db, job_id)
        p = await _locked_payment(db, job_id)
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings.AUTO_CONFIRM_DAYS)
        if not (p and await db.scalar(select(Job.id).join(Payment, Payment.job_id == Job.id)
                                      .where(Job.id == job_id, *_confirmable(), Job.work_done_at < cutoff))):
            return 0  # confirmed, disputed or cancelled meanwhile
        prof = await contractor_ready(db, p.contractor_id)
        if not prof:
            p.transfer_error = "La cuenta de cobro del profesional no está activa. El dinero sigue reservado."
            await db.commit()
            return 0
        try:
            await start_transfer(db, p, prof)
        except stripe.StripeError:
            await db.commit()  # error + next idempotency attempt are kept; retried on the next run
            return 0
        ids = await _system_to(db, job.id, p.contractor_id,
                               f"🤖 Han pasado {settings.AUTO_CONFIRM_DAYS} días sin respuesta del cliente: la obra "
                               "se ha confirmado automáticamente. Transfiriendo el pago al profesional…")
        await db.commit()
    for mid in ids:
        await deliver(mid)
    return 1


async def _system_to(db, job_id: int, contractor_id: int | None, text_: str) -> list[int]:
    if contractor_id is None:
        return []
    ids = []
    for c in (await db.scalars(select(Conversation).where(Conversation.job_id == job_id,
                                                          Conversation.contractor_id == contractor_id))).all():
        m = add_message(db, c, sender_id=None, kind=MessageKind.system, body=text_)
        await db.flush()
        ids.append(m.id)
    return ids


async def purge_old_consents() -> None:
    """Consent proofs are kept CONSENT_LOG_RETENTION_DAYS (stated in privacidad.html), then deleted."""
    from app.models.user import ConsentLog, RevokedToken
    now = datetime.now(timezone.utc)
    async with dbmod.SessionLocal() as db:
        await db.execute(delete(ConsentLog).where(
            ConsentLog.created_at < now - timedelta(days=settings.CONSENT_LOG_RETENTION_DAYS)))
        await db.execute(delete(RevokedToken).where(RevokedToken.expires_at < now))  # expired anyway
        await db.commit()


async def reminder_loop() -> None:
    while True:
        try:
            await run_reminders()
            await purge_old_consents()
        except Exception:  # never let the loop die
            log.exception("reminders failed")
        await asyncio.sleep(settings.REMINDER_EVERY_S)
