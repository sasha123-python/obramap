"""Shared FastAPI dependencies: current user from cookie, role guards."""
import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.security import decode_token
from app.models.user import Role, User


async def get_optional_user(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    token = request.cookies.get(settings.COOKIE_NAME)
    if not token:
        return None
    try:
        user_id = int(decode_token(token)["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        return None
    user = await db.get(User, user_id)
    return user if user and user.is_active else None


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
