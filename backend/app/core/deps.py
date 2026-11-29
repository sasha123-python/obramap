"""Shared FastAPI dependencies: current user from cookie, role guards."""
import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.security import decode_token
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
    if not user or not user.is_active or user.deleted_at is not None:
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


def require_role(role: Role):
    async def guard(user: User = Depends(get_current_user)) -> User:
        if user.role != role:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Acción no permitida para tu rol")
        return user
    return guard


require_client = require_role(Role.client)
require_contractor = require_role(Role.contractor)
