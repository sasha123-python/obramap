"""Email + password auth: register, login (lockout after N fails), logout (this session / all), password, me."""

import asyncio
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.account import is_banned_email, log_consent_from_cookie
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import get_current_user, get_optional_user, session_user
from app.core.messages import ok
from app.core.security import (
    clear_auth_cookie,
    hash_password,
    login_limiter,
    register_limiter,
    reset_limiter,
    set_auth_cookie,
    verify_limiter,
    verify_password,
)
from app.models.user import EmailToken, RevokedToken, Role, User
from app.schemas.user import LoginIn, RegisterIn, UserOut, UserUpdate
from app.services import chat, notifications, verification

router = APIRouter(prefix="/auth", tags=["auth"])

_INVALID = HTTPException(status.HTTP_401_UNAUTHORIZED, "Email o contraseña incorrectos")
_REG_OK = ok("register_sent")
_RESEND_OK = ok("resend_sent")


async def _user_out(db: AsyncSession, user: User) -> UserOut:
    warnings = []
    if user.warnings_count:
        from app.models.moderation import UserWarning

        warnings = (
            await db.scalars(
                select(UserWarning)
                .where(UserWarning.user_id == user.id, UserWarning.revoked_at.is_(None))
                .order_by(UserWarning.created_at.desc())
            )
        ).all()
    return UserOut.of(user, warnings)


async def _can_reclaim_unverified(db: AsyncSession, user: User, now: datetime) -> bool:
    """An unconfirmed password account older than EMAIL_TOKEN_HOURS (24 h) can be overwritten by the real
    owner of the address. Never touch verified, Google, deleted, banned, or admin-journal accounts."""
    if (
        user.email_verified_at is not None
        or user.google_sub is not None
        or user.deleted_at is not None
        or user.banned_at is not None
    ):
        return False
    if user.created_at > now - timedelta(hours=settings.EMAIL_TOKEN_HOURS):
        return False
    from app.models.moderation import AdminAction

    has_journal = await db.scalar(select(AdminAction.id).where(AdminAction.admin_id == user.id).limit(1))
    return not has_journal


@router.post("/register", status_code=202, dependencies=[Depends(register_limiter)])
async def register(data: RegisterIn, request: Request, bg: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    """Always returns the same 202 body without setting a session cookie, so sign-up never reveals whether an
    email is already registered. New address → confirmation link; existing address → security notice to owner."""
    now = datetime.now(timezone.utc)
    pending_token = secrets.token_urlsafe(32)
    if await is_banned_email(db, data.email):  # a banned account keeps only the HMAC of its address
        await asyncio.to_thread(verify_password, data.password, None)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Esta cuenta ha sido suspendida permanentemente y no puede volver a registrarse."
        )
    existing = await db.scalar(select(User).where(User.email == data.email).with_for_update())
    if existing:
        if await _can_reclaim_unverified(db, existing, now):
            old_id = existing.id
            await db.delete(existing)  # cascades EmailToken / ContractorProfile; old JWTs immediately stop working
            await db.flush()
            await chat.hub.close_user(old_id)
        else:
            await asyncio.to_thread(verify_password, data.password, None)  # keep timing close to a real sign-up
            if existing.is_active and existing.deleted_at is None:
                bg.add_task(
                    notifications.register_attempt,
                    existing.email,
                    existing.name,
                    verified=existing.email_verified,
                    lang=existing.lang,
                )
            return {**_REG_OK, "pending_token": pending_token}
    user = User(
        email=data.email,
        name=data.name,
        role=Role(data.role),
        password_hash=await asyncio.to_thread(hash_password, data.password),
        terms_version=settings.TERMS_VERSION,
        terms_accepted_at=now,
        newsletter=data.newsletter,
        lang=data.lang,
    )
    db.add(user)
    await db.flush()
    await log_consent_from_cookie(db, request, user.id)
    await verification.issue(
        db, bg, user, verification.VERIFY, claim_hash=verification.hash_token(pending_token)
    )  # welcome + «Confirmar mi email»
    await db.commit()
    return {**_REG_OK, "pending_token": pending_token}


class PollIn(BaseModel):
    pending_token: str = Field(min_length=10, max_length=100)
    remember: bool = False


@router.post("/register/poll")
async def poll_registration(data: PollIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Cross-device auto-login: the registering tab polls with its one-time pending_token. Always returns
    {status: 'pending'} until the email owner clicks the confirmation link (even on another device), then sets
    the httpOnly session cookie once and burns the claim token."""
    t = await verification.find_by_claim(db, data.pending_token, lock=True)
    now = datetime.now(timezone.utc)
    if (
        not t
        or t.purpose != verification.VERIFY
        or t.used_at is None
        or t.claimed_at is not None
        or verification.expired(t)
        or t.used_at < now - timedelta(minutes=15)
    ):
        return {"status": "pending"}
    user = await db.scalar(select(User).where(User.id == t.user_id).with_for_update())
    if (
        not user
        or user.deleted_at is not None
        or not user.is_active
        or user.banned_at is not None
        or user.email_verified_at is None
    ):
        return {"status": "pending"}
    t.claimed_at = now
    await log_consent_from_cookie(db, request, user.id)
    await db.commit()
    set_auth_cookie(response, user, data.remember)
    return {"status": "authenticated", "user": await _user_out(db, user)}


# ── email confirmation (link from the mail → verificar.html → POST here; a GET would be "clicked" by mail
#    scanners and burn the one-time token) ──
class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=100)


class ResendIn(BaseModel):
    token: str | None = Field(default=None, max_length=100)  # an expired link: resend without being logged in


@router.post("/verify-email", dependencies=[Depends(verify_limiter)])
async def verify_email(
    data: TokenIn, request: Request, response: Response, bg: BackgroundTasks, db: AsyncSession = Depends(get_db)
):
    """200 {purpose, email} · 410 expired (verificar.html offers «Enviar un enlace nuevo») · 400 invalid / used.
    Sets the httpOnly session cookie so opening the link from email signs the user in right away."""
    t = await verification.find(db, data.token, lock=True)
    if not t or t.used_at or t.purpose not in (verification.VERIFY, verification.CHANGE):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El enlace no es válido o ya se ha usado.")
    user = await db.scalar(select(User).where(User.id == t.user_id).with_for_update())
    if not user or user.deleted_at is not None or not user.is_active or user.banned_at is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El enlace no es válido o ya se ha usado.")
    if t.purpose == verification.CHANGE and t.email != user.pending_email:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Este enlace ya no es válido: el cambio de email se canceló o se pidió otro."
        )
    if t.purpose == verification.VERIFY and t.email != user.email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El enlace no es válido o ya se ha usado.")
    if verification.expired(t):
        raise HTTPException(status.HTTP_410_GONE, "El enlace ha caducado.")
    now = datetime.now(timezone.utc)
    t.used_at = now
    old = user.email
    if t.purpose == verification.CHANGE:
        if await db.scalar(select(User.id).where(User.email == t.email, User.id != user.id)):
            raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe otra cuenta con este email.")
        user.email, user.pending_email = t.email, None
    if t.purpose == verification.CHANGE or user.email_verified_at is None:
        user.email_verified_at = now  # the new address is proven too
    await log_consent_from_cookie(db, request, user.id)
    await db.commit()
    existing = await session_user(db, request.cookies.get(settings.COOKIE_NAME))
    remember = bool(existing and existing[0].id == user.id and existing[1].get("rem"))
    set_auth_cookie(response, user, remember)
    if t.purpose == verification.CHANGE:
        bg.add_task(notifications.email_changed, old, user.name, user.email, lang=user.lang)
    return {"purpose": t.purpose, "email": user.email}


@router.post("/verify-email/resend", status_code=202, dependencies=[Depends(verify_limiter)])
async def resend_verification(
    bg: BackgroundTasks,
    data: ResendIn | None = None,
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
):
    """«Reenviar»: logged in → a link for whatever is pending (sign-up address or new address);
    from an expired link (not logged in) → a fresh link of the same kind. 1 per 2 min, 5 per day.
    Always returns the same neutral 202 body without echoing the email address."""
    purpose, anon = None, False
    if user is None and data and data.token:
        anon = True
        t = await verification.find(db, data.token)
        if not t or t.used_at or t.purpose not in (verification.VERIFY, verification.CHANGE):
            return _RESEND_OK
        user, purpose = await db.get(User, t.user_id), t.purpose
        if not user or not user.is_active or user.deleted_at is not None:
            return _RESEND_OK
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Inicia sesión para pedir un enlace nuevo")
    user = await db.scalar(select(User).where(User.id == user.id).with_for_update())  # serialises double clicks
    if purpose is None:  # a pending new address wins: confirming it also confirms the account (typo fix)
        purpose = verification.CHANGE if user.pending_email else verification.VERIFY
    if purpose == verification.VERIFY and user.email_verified_at is not None:
        return _RESEND_OK
    if purpose == verification.CHANGE and not user.pending_email:
        return _RESEND_OK
    try:
        await verification.check_resend_limit(db, user.id)
    except HTTPException:
        if anon:
            return _RESEND_OK
        raise
    await verification.issue(db, bg, user, purpose)
    await db.commit()
    return _RESEND_OK


@router.post("/login", response_model=UserOut, dependencies=[Depends(login_limiter)])
async def login(data: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    # row lock: parallel wrong passwords must not lose increments of failed_logins (lockout bypass)
    user = await db.scalar(select(User).where(User.email == data.email).with_for_update())
    now = datetime.now(timezone.utc)
    locked = bool(user and user.locked_until and user.locked_until > now)

    # argon2 is CPU-heavy: off the event loop; also run dummy check when locked so neither status nor timing
    # reveals that the email exists (no 423 account-enumeration oracle)
    ok = await asyncio.to_thread(verify_password, data.password, None if (not user or locked) else user.password_hash)
    if user and user.banned_at is not None and ok:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tu cuenta ha sido suspendida permanentemente por incumplir las normas de ObraMap.",
        )
    if not user or not user.is_active or user.banned_at is not None or locked:
        raise _INVALID
    if not ok:
        user.failed_logins += 1
        if user.failed_logins >= settings.LOGIN_MAX_FAILS:
            user.locked_until = now + timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
            user.failed_logins = 0
        await db.commit()
        raise _INVALID

    user.failed_logins, user.locked_until = 0, None
    await log_consent_from_cookie(db, request, user.id)
    await db.commit()
    set_auth_cookie(response, user, data.remember)
    return await _user_out(db, user)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """«Cerrar sesión»: this token stops working at once (also its chat socket), the others stay."""
    found = await session_user(db, request.cookies.get(settings.COOKIE_NAME))
    if found:
        user, claims = found
        await revoke_jti(db, claims)
        await db.commit()
        await chat.hub.close_user(user.id, jti=claims["jti"])
    clear_auth_cookie(response)


async def revoke_jti(db: AsyncSession, claims: dict) -> None:
    exp = datetime.fromtimestamp(claims["exp"], timezone.utc)
    await db.execute(pg_insert(RevokedToken).values(jti=claims["jti"], expires_at=exp).on_conflict_do_nothing())


async def revoke_all(db: AsyncSession, user: User) -> None:
    """Every token of the user stops working (they all carry the old token_version). Caller commits,
    then calls chat.hub.close_user(user.id)."""
    user.token_version = (user.token_version or 0) + 1


@router.post("/logout-all", status_code=204)
async def logout_all(response: Response, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """«Cerrar todas las sesiones» (every device, this one included)."""
    await revoke_all(db, user)
    await db.commit()
    await chat.hub.close_user(user.id)
    clear_auth_cookie(response)


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class ResetRequestIn(BaseModel):
    email: EmailStr

    @field_validator("email", mode="before")
    @classmethod
    def _norm(cls, v):
        return v.strip().lower() if isinstance(v, str) else v


class ResetConfirmIn(BaseModel):
    token: str = Field(min_length=10, max_length=100)
    new_password: str = Field(min_length=8, max_length=128)


_RESET_OK = ok("reset_sent")


@router.post("/password-reset/request", status_code=202, dependencies=[Depends(reset_limiter)])
async def request_password_reset(data: ResetRequestIn, bg: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    """«¿Olvidaste tu contraseña?»: same 202 response whether the address exists or not.
    One-time hashed token (1 h) mailed via Brevo/SMTP; per-account resend limits apply silently."""
    user = await db.scalar(select(User).where(User.email == data.email).with_for_update())
    if user and user.is_active and user.deleted_at is None:
        try:
            await verification.check_resend_limit(db, user.id)
        except HTTPException:
            return _RESET_OK
        await verification.issue(db, bg, user, verification.RESET)
        await db.commit()
    return _RESET_OK


@router.post("/password-reset/confirm", dependencies=[Depends(reset_limiter)])
async def confirm_password_reset(data: ResetConfirmIn, bg: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    """Consume a one-time reset token, set the new password, confirm email ownership, and revoke all sessions."""
    t = await verification.find(db, data.token, lock=True)
    if not t or t.purpose != verification.RESET or t.used_at:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El enlace no es válido o ya se ha usado.")
    user = await db.scalar(select(User).where(User.id == t.user_id).with_for_update())
    if not user or user.deleted_at is not None or not user.is_active or t.email != user.email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El enlace no es válido o ya se ha usado.")
    if verification.expired(t):
        raise HTTPException(status.HTTP_410_GONE, "El enlace ha caducado. Solicita uno nuevo.")
    now = datetime.now(timezone.utc)
    t.used_at = now
    # burn any older reset links for this user too
    await db.execute(
        update(EmailToken)
        .where(
            EmailToken.user_id == user.id,
            EmailToken.purpose == verification.RESET,
            EmailToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    user.password_hash = await asyncio.to_thread(hash_password, data.new_password)
    user.failed_logins, user.locked_until = 0, None
    if user.email_verified_at is None:
        user.email_verified_at = now  # opening the emailed link proved ownership of the address
    await revoke_all(db, user)
    await db.commit()
    await chat.hub.close_user(user.id)
    bg.add_task(notifications.password_changed, user.email, user.name, lang=user.lang)
    return ok("password_updated")


@router.post("/password", status_code=204, dependencies=[Depends(login_limiter)])
async def change_password(
    data: PasswordIn,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """New password → all other sessions end; this browser gets a fresh cookie."""
    if not await asyncio.to_thread(verify_password, data.current_password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "La contraseña actual no es correcta")
    user.password_hash = await asyncio.to_thread(hash_password, data.new_password)
    await revoke_all(db, user)
    await db.commit()
    await chat.hub.close_user(user.id)
    set_auth_cookie(response, user, bool(request.state.claims.get("rem")))


@router.get("/session", response_model=UserOut | None)
async def session(user: User | None = Depends(get_optional_user), db: AsyncSession = Depends(get_db)):
    """Like /me but 200 with null for anonymous visitors (no console errors on every page load)."""
    return await _user_out(db, user) if user else None


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _user_out(db, user)


@router.patch("/me", response_model=UserOut)
async def update_me(
    data: UserUpdate,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    changes = data.model_dump(exclude_unset=True)
    if "role" in changes and changes["role"] != user.role.value:
        from app.models.job import Job
        from app.models.quote import Quote

        busy_ = await db.scalar(select(Job.id).where(Job.owner_id == user.id).limit(1)) or await db.scalar(
            select(Quote.id).where(Quote.contractor_id == user.id).limit(1)
        )
        if busy_:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "No puedes cambiar de rol con obras o presupuestos existentes"
            )
    if "role" in changes:
        user.role = Role(changes.pop("role"))
        set_auth_cookie(response, user, bool(request.state.claims.get("rem")))  # refresh role claim
    for k, v in changes.items():
        setattr(user, k, v.strip() if isinstance(v, str) else v)
    await db.commit()
    return await _user_out(db, user)
