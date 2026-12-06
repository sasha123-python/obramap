"""Shared FastAPI dependencies: current user from cookie, role / verified-email / admin guards, re-auth."""

import asyncio

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.security import decode_token, verify_password
from app.models.user import RevokedToken, Role, User


async def session_user(db: AsyncSession, token: str | None) -> tuple[User, dict] | None:
    """The one session check for HTTP and the chat WebSocket: valid signature + expiry, token version equal to
    the user's (logout-all / password change / deletion bump it), jti not revoked (logout), account active."""
    if not token:
        return None
    try:
        claims = decode_token(token)
        user_id = int(claims["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        return None
    user = await db.get(User, user_id)
    if not user or not user.is_active or user.deleted_at is not None or user.banned_at is not None:
        return None
    if claims.get("tv", 0) != user.token_version:
        return None
    if await db.scalar(select(RevokedToken.jti).where(RevokedToken.jti == claims["jti"])):
        return None
    return user, claims


async def get_optional_user(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    found = await session_user(db, request.cookies.get(settings.COOKIE_NAME))
    if not found:
        return None
    request.state.claims = found[1]  # logout revokes this jti; a role change keeps "rem"
    return found[0]


async def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No autenticado")
    return user


# The word a Google-only account types to confirm, in any interface language (es = ca, en, ru).
CONFIRM_WORDS = {
    "CONFIRMAR": {"CONFIRMAR", "CONFIRM", "ПОДТВЕРДИТЬ"},
    "ELIMINAR": {"ELIMINAR", "DELETE", "УДАЛИТЬ"},
}


async def check_reauth(user: User, password: str | None, confirm: str | None, word: str) -> None:
    """Second confirmation for sensitive actions inside a live session: the password, or for Google-only
    accounts (no password) typing `word` (ELIMINAR, CONFIRMAR…) in any of the site's languages."""
    if user.password_hash is not None:
        if not password or not await asyncio.to_thread(verify_password, password, user.password_hash):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "La contraseña no es correcta")
    elif (confirm or "").strip().upper() not in CONFIRM_WORDS.get(word, {word}):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Escribe {word} para confirmar")


UNVERIFIED = "Confirma tu email para continuar. Te hemos enviado un enlace; puedes pedir otro desde el aviso de arriba."


def check_verified(user: User) -> None:
    """Publishing, chatting, proposals and reports need a confirmed email (browsing does not)."""
    if user.email_verified_at is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, UNVERIFIED, headers={"X-Reason": "email_unverified"})


async def require_verified(user: User = Depends(get_current_user)) -> User:
    check_verified(user)
    return user


def require_role(role: Role, *, verified: bool = False):
    async def guard(user: User = Depends(get_current_user)) -> User:
        if user.role != role:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Acción no permitida para tu rol")
        if verified:
            check_verified(user)
        return user

    return guard


require_client = require_role(Role.client)
require_contractor = require_role(Role.contractor)
require_verified_client = require_role(Role.client, verified=True)
require_verified_contractor = require_role(Role.contractor, verified=True)


def is_admin(user: User | None) -> bool:
    """ADMIN_EMAILS only counts for a *confirmed* active address: otherwise anyone could register the admin's email
    before the admin does and access moderation tools."""
    return bool(
        user
        and user.email_verified_at is not None
        and user.banned_at is None
        and user.email.lower() in settings.ADMIN_EMAILS
    )


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not is_admin(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo para administradores de ObraMap")
    return user
