"""Email + password auth: register, login (lockout after N fails), logout, me."""
import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.account import log_consent_from_cookie
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import get_current_user, get_optional_user
from app.core.security import (
    clear_auth_cookie, hash_password, login_limiter, register_limiter,
    set_auth_cookie, verify_password,
)
from app.models.user import Role, User
from app.schemas.user import LoginIn, RegisterIn, UserOut, UserUpdate

router = APIRouter(prefix="/auth", tags=["auth"])

_INVALID = HTTPException(status.HTTP_401_UNAUTHORIZED, "Email o contraseña incorrectos")


@router.post("/register", response_model=UserOut, status_code=201,
             dependencies=[Depends(register_limiter)])
async def register(data: RegisterIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    if await db.scalar(select(User.id).where(User.email == data.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una cuenta con este email")
    user = User(email=data.email, name=data.name, role=Role(data.role),
                password_hash=await asyncio.to_thread(hash_password, data.password))
    db.add(user)
    await db.flush()
    await log_consent_from_cookie(db, request, user.id)
    await db.commit()
    set_auth_cookie(response, user.id, user.role.value)
    return UserOut.of(user)


@router.post("/login", response_model=UserOut, dependencies=[Depends(login_limiter)])
async def login(data: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    # row lock: parallel wrong passwords must not lose increments of failed_logins (lockout bypass)
    user = await db.scalar(select(User).where(User.email == data.email).with_for_update())
    now = datetime.now(timezone.utc)

    if user and user.locked_until and user.locked_until > now:
        raise HTTPException(status.HTTP_423_LOCKED,
                            "Cuenta bloqueada temporalmente por intentos fallidos. Inténtalo más tarde.")

    # argon2 is CPU-heavy: off the event loop, so a login flood does not freeze chat and the rest of the API
    ok = await asyncio.to_thread(verify_password, data.password, user.password_hash if user else None)
    if not user or not user.is_active:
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
    set_auth_cookie(response, user.id, user.role.value)
    return UserOut.of(user)


@router.post("/logout", status_code=204)
async def logout(response: Response):
    clear_auth_cookie(response)


@router.get("/session", response_model=UserOut | None)
async def session(user: User | None = Depends(get_optional_user)):
    """Like /me but 200 with null for anonymous visitors (no console errors on every page load)."""
    return UserOut.of(user) if user else None


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return UserOut.of(user)


@router.patch("/me", response_model=UserOut)
async def update_me(data: UserUpdate, response: Response,
                    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    changes = data.model_dump(exclude_unset=True)
    if "role" in changes and changes["role"] != user.role.value:
        from app.models.job import Job
        from app.models.quote import Quote
        busy_ = await db.scalar(select(Job.id).where(Job.owner_id == user.id).limit(1)) or             await db.scalar(select(Quote.id).where(Quote.contractor_id == user.id).limit(1))
        if busy_:
            raise HTTPException(status.HTTP_409_CONFLICT, "No puedes cambiar de rol con obras o presupuestos existentes")
    if "role" in changes:
        user.role = Role(changes.pop("role"))
        set_auth_cookie(response, user.id, user.role.value)  # refresh role claim
    for k, v in changes.items():
        setattr(user, k, v.strip() if isinstance(v, str) else v)
    await db.commit()
    return UserOut.of(user)
