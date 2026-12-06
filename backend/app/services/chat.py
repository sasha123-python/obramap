"""Messenger internals: in-process WebSocket hub, presence, system messages, delivery + offline email.
Writes go through REST; the socket only pushes events. Single process (like the rate limiter)."""

import asyncio
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, WebSocket
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core import db as dbmod
from app.core.config import settings
from app.core.messages import SYSTEM
from app.models.conversation import ChatReminder, Conversation, Message, MessageKind
from app.models.job import Job, JobStatus
from app.models.quote import Quote, QuoteStatus
from app.services import notifications

log = logging.getLogger("obramap.chat")
EMAIL_EVERY = timedelta(minutes=15)
ONLINE_GRACE_S = 45  # polling clients count as online this long after their last request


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


def system_body(code: str, **p) -> dict:
    """Spanish body + meta for a system message: each reader sees it in their own language (sys.<code>)."""
    fmt = {**p, "price": notifications.eur(p["cents"])} if "cents" in p else p
    return {"body": SYSTEM[code].format(**fmt), "meta": {"sys": code, "p": p}}


def add_system(db, c: Conversation, code: str, **p) -> Message:
    return add_message(db, c, sender_id=None, kind=MessageKind.system, **system_body(code, **p))


async def post_system(db, bg: BackgroundTasks, *, job_id: int, contractor_id: int, code: str, **p) -> None:
    """Status change → system message in the (job, contractor) conversation, if one exists.
    Delivered after the caller commits (background task); a rolled back message is simply not found."""
    convs = (
        await db.scalars(
            select(Conversation).where(Conversation.job_id == job_id, Conversation.contractor_id == contractor_id)
        )
    ).all()
    for c in convs:
        m = add_system(db, c, code, **p)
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
            await hub.send(
                uid,
                {"type": "message", "conversation_id": c.id, "message": message_out(m, c, uid).model_dump(mode="json")},
            )
        if m.sender_id is None or m.is_auto:
            return  # system events have their own emails; auto-replies answer someone who is online
        to = other_id(c, m.sender_id)
        rcpt_user = c.client if to == c.client_id else c.contractor
        if hub.online(to) or not rcpt_user.notify_messages or not rcpt_user.is_active:
            return  # online, banned, or switched new-message emails off in «Mi cuenta»
        col = Conversation.client_emailed_at if to == c.client_id else Conversation.contractor_emailed_at
        now = datetime.now(timezone.utc)
        won = await db.scalar(
            update(Conversation)
            .where(Conversation.id == c.id, or_(col.is_(None), col < now - EMAIL_EVERY))
            .values({col.key: now})
            .returning(Conversation.id)
        )
        await db.commit()
        if not won:
            return
        rcpt, sender = (c.client, c.contractor) if to == c.client_id else (c.contractor, c.client)
        # photo / proposal / checklist cards: a label in the recipient's language instead of the Spanish body
        kind = "info" if m.kind == MessageKind.info_request or (m.meta or {}).get("sys") else m.kind.value
        # blocking SMTP (retries + pauses) must not freeze the event loop: gunicorn kills a stuck worker
        await asyncio.to_thread(
            notifications.new_message, rcpt.email, rcpt.name, sender.name, m.body[:200], c.id, rcpt.lang, kind
        )


async def push_read(c: Conversation, reader_id: int, last_read: int) -> None:
    await hub.send(
        other_id(c, reader_id),
        {"type": "read", "conversation_id": c.id, "reader_id": reader_id, "last_read": last_read},
    )


# ── presence + typing ──
async def partners(uid: int) -> set[int]:
    async with dbmod.SessionLocal() as db:
        rows = await db.execute(
            select(Conversation.client_id, Conversation.contractor_id).where(
                or_(Conversation.client_id == uid, Conversation.contractor_id == uid)
            )
        )
        return {a if b == uid else b for a, b in rows}


async def broadcast_presence(uid: int, online: bool) -> None:
    payload = {
        "type": "presence",
        "user_id": uid,
        "online": online,
        "last_seen": None if online else datetime.now(timezone.utc).isoformat(),
    }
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
    won = await db.scalar(pg_insert(ChatReminder).values(key=key).on_conflict_do_nothing().returning(ChatReminder.key))
    return won is not None


async def run_reminders() -> int:
    """Pending proposal for too long / work marked done but not confirmed → one system message
    in the chat + one email to the client. Idempotent through chat_reminders."""
    now = datetime.now(timezone.utc)
    sent, to_deliver, mails = 0, [], []
    async with dbmod.SessionLocal() as db:
        quotes = (
            await db.scalars(
                select(Quote)
                .join(Job, Job.id == Quote.job_id)
                .where(
                    Quote.status == QuoteStatus.pending,
                    Job.status == JobStatus.open,
                    Quote.created_at < now - timedelta(hours=settings.REMIND_QUOTE_HOURS),
                )
            )
        ).all()
        for q in quotes:
            if not q.job.owner.is_active:
                continue
            if not await _claim(db, f"quote:{q.id}:{q.price_cents}"):
                continue
            p = {"name": q.contractor.name, "cents": q.price_cents}
            to_deliver += await _system_to(db, q.job_id, q.contractor_id, "remind_quote", p)
            if q.job.owner.notify_reminders:
                mails.append((q.job.owner.email, q.job.owner.name, q.job.title, "remind_quote", p, q.job.owner.lang))
            sent += 1
        done_jobs = (
            await db.scalars(
                select(Job).where(
                    Job.status == JobStatus.in_progress,
                    Job.work_done_at.is_not(None),
                    Job.work_done_at < now - timedelta(hours=settings.REMIND_CONFIRM_HOURS),
                )
            )
        ).all()
        for j in done_jobs:
            if not j.owner.is_active:
                continue
            if not await _claim(db, f"confirm:{j.id}"):
                continue
            to_deliver += await _system_to(db, j.id, await _hired(db, j.id), "remind_confirm", {})
            if j.owner.notify_reminders:
                mails.append((j.owner.email, j.owner.name, j.title, "remind_confirm", {}, j.owner.lang))
            sent += 1
        await db.commit()
    for mid in to_deliver:
        await deliver(mid)
    for args in mails:
        await asyncio.to_thread(notifications.reminder, *args)
    return sent


async def _hired(db, job_id: int) -> int | None:
    return await db.scalar(
        select(Quote.contractor_id).where(Quote.job_id == job_id, Quote.status == QuoteStatus.accepted)
    )


async def _system_to(db, job_id: int, contractor_id: int | None, code: str, p: dict) -> list[int]:
    if contractor_id is None:
        return []
    ids = []
    for c in (
        await db.scalars(
            select(Conversation).where(Conversation.job_id == job_id, Conversation.contractor_id == contractor_id)
        )
    ).all():
        m = add_system(db, c, code, **p)
        await db.flush()
        ids.append(m.id)
    return ids


async def purge_old_consents() -> None:
    """Consent proofs are kept CONSENT_LOG_RETENTION_DAYS (stated in privacidad.html), then deleted."""
    from app.models.user import ConsentLog, RevokedToken

    now = datetime.now(timezone.utc)
    async with dbmod.SessionLocal() as db:
        await db.execute(
            delete(ConsentLog).where(ConsentLog.created_at < now - timedelta(days=settings.CONSENT_LOG_RETENTION_DAYS))
        )
        await db.execute(delete(RevokedToken).where(RevokedToken.expires_at < now))  # expired anyway
        await db.commit()


async def purge_old_moderation() -> tuple[int, int]:
    """Warnings and reports older than MODERATION_RETENTION_DAYS (2 years, stated in privacidad.html) are deleted.
    A ban is its own flag on the user and stays; the append-only admin journal keeps its rows (report_id there is
    a plain number, not a FK). Returns (warnings, reports) deleted."""
    from app.models.moderation import Report, UserWarning
    from app.models.user import User

    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.MODERATION_RETENTION_DAYS)
    async with dbmod.SessionLocal() as db:
        owners = (
            await db.scalars(delete(UserWarning).where(UserWarning.created_at < cutoff).returning(UserWarning.user_id))
        ).all()
        uids = set(owners)
        r = await db.execute(delete(Report).where(Report.created_at < cutoff))
        if uids:  # users.warnings_count caches the active warnings (banner, admin list)
            active = (
                select(func.count(UserWarning.id))
                .where(UserWarning.user_id == User.id, UserWarning.revoked_at.is_(None))
                .scalar_subquery()
            )
            await db.execute(update(User).where(User.id.in_(uids)).values(warnings_count=active))
        await db.commit()
    if owners or r.rowcount:
        log.info("moderation retention: %s warnings, %s reports deleted", len(owners), r.rowcount)
    return len(owners), r.rowcount


async def reminder_loop() -> None:
    from app.services.stats import run_daily_stats

    last_stats_day = None
    while True:
        try:
            await run_reminders()
            await purge_old_consents()
            today = datetime.now(timezone.utc).date()
            if last_stats_day != today:  # once a day
                await run_daily_stats()
                await purge_old_moderation()
                last_stats_day = today
        except Exception:  # never let the loop die
            log.exception("reminders failed")
        await asyncio.sleep(settings.REMINDER_EVERY_S)
