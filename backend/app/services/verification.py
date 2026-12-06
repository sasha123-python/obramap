"""One-time email links: confirm the sign-up address, confirm a new address («Cambiar email»).
The raw token lives only in the mail; the DB keeps its SHA-256. A link works once, for EMAIL_TOKEN_HOURS.
Every issued link is a row, so the resend limits (1 per EMAIL_RESEND_GAP_S, EMAIL_RESEND_PER_DAY per day)
survive restarts and multiple processes."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import EmailToken, User
from app.services import notifications

VERIFY, CHANGE, RESET = "verify", "change", "reset"
VERIFY_PATH = "/verificar.html"
RESET_PATH = "/restablecer.html"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def check_resend_limit(db: AsyncSession, user_id: int) -> None:
    now = datetime.now(timezone.utc)
    last = await db.scalar(select(func.max(EmailToken.created_at)).where(EmailToken.user_id == user_id))
    if last and (now - last).total_seconds() < settings.EMAIL_RESEND_GAP_S:
        wait = int(settings.EMAIL_RESEND_GAP_S - (now - last).total_seconds()) + 1
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Espera {wait} s antes de pedir otro enlace.",
            headers={"Retry-After": str(wait)},
        )
    today = await db.scalar(
        select(func.count())
        .select_from(EmailToken)
        .where(EmailToken.user_id == user_id, EmailToken.created_at > now - timedelta(days=1))
    )
    if today >= settings.EMAIL_RESEND_PER_DAY:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Has pedido demasiados enlaces hoy. Inténtalo mañana.",
            headers={"Retry-After": "3600"},
        )


async def issue(
    db: AsyncSession, bg: BackgroundTasks, user: User, purpose: str, *, claim_hash: str | None = None
) -> None:
    """New link for `user` (VERIFY/RESET → user.email, CHANGE → user.pending_email) + the mail in the background.
    The caller commits; a rolled-back request sends a mail whose link simply does not work."""
    to = user.pending_email if purpose == CHANGE else user.email
    hours = settings.PASSWORD_RESET_HOURS if purpose == RESET else settings.EMAIL_TOKEN_HOURS
    token = secrets.token_urlsafe(32)
    db.add(
        EmailToken(
            user_id=user.id,
            token_hash=hash_token(token),
            purpose=purpose,
            email=to,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=hours),
            claim_hash=claim_hash,
        )
    )
    await db.flush()
    path = RESET_PATH if purpose == RESET else VERIFY_PATH
    link = f"{path}?token={token}"
    if purpose == VERIFY:
        bg.add_task(notifications.verify_email, to, user.name, user.role.value, link, hours, lang=user.lang)
    elif purpose == RESET:
        bg.add_task(notifications.password_reset, to, user.name, link, hours, lang=user.lang)
    else:
        bg.add_task(notifications.confirm_new_email, to, user.name, link, hours, lang=user.lang)


async def find(db: AsyncSession, token: str, *, lock: bool = False) -> EmailToken | None:
    if not token or len(token) > 100:
        return None
    q = select(EmailToken).where(EmailToken.token_hash == hash_token(token))
    return await db.scalar(q.with_for_update() if lock else q)


async def find_by_claim(db: AsyncSession, token: str, *, lock: bool = False) -> EmailToken | None:
    if not token or len(token) > 100:
        return None
    q = select(EmailToken).where(EmailToken.claim_hash == hash_token(token))
    return await db.scalar(q.with_for_update() if lock else q)


def expired(t: EmailToken) -> bool:
    return t.expires_at <= datetime.now(timezone.utc)
