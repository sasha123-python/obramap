"""Passwords (argon2), JWT (PyJWT only), auth cookie, in-memory rate limiter."""
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request, Response, status

from app.core.config import settings

_ph = PasswordHasher()
# Used when the email does not exist, so response time does not reveal it
_DUMMY_HASH = _ph.hash("dummy-password-for-timing")


def hash_password(plain: str) -> str:
    return _ph.hash(plain)


def verify_password(plain: str, hashed: str | None) -> bool:
    try:
        return _ph.verify(hashed or _DUMMY_HASH, plain) and hashed is not None
    except (VerificationError, InvalidHashError):
        return False


def create_token(user_id: int, role: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),  # always a string (RFC 7519)
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.JWT_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    return jwt.decode(
        token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM],
        options={"require": ["sub", "exp"]},
    )


def set_auth_cookie(response: Response, user_id: int, role: str) -> None:
    response.set_cookie(
        settings.COOKIE_NAME,
        create_token(user_id, role),
        max_age=settings.JWT_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(settings.COOKIE_NAME, path="/")


class RateLimiter:
    """Sliding-window limiter per (client IP, bucket). Single-process only."""

    def __init__(self, limit: int, window_s: int, bucket: str):
        self.limit, self.window, self.bucket = limit, window_s, bucket
        self.hits: dict[str, deque] = defaultdict(deque)

    def __call__(self, request: Request) -> None:
        self.check(request.client.host if request.client else "?")

    def check(self, key: str) -> None:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Demasiados intentos. Inténtalo más tarde.",
                headers={"Retry-After": str(self.window)},
            )
        q.append(now)

    def reset(self) -> None:
        self.hits.clear()


login_limiter = RateLimiter(10, 60, "login")
register_limiter = RateLimiter(5, 60, "register")
contact_limiter = RateLimiter(20, 60, "contact")
contact_user_limiter = RateLimiter(30, 3600, "contact-user")  # per account, against scraping
geo_limiter = RateLimiter(30, 60, "geo")
message_limiter = RateLimiter(20, 60, "message")         # per account
chat_start_limiter = RateLimiter(20, 3600, "chat-start")  # new conversations per account
upload_limiter = RateLimiter(30, 3600, "upload")          # photos (profile + chat) per account: disk filling
consent_limiter = RateLimiter(30, 60, "consent")
ALL_LIMITERS = (login_limiter, register_limiter, contact_limiter, contact_user_limiter, geo_limiter,
                message_limiter, chat_start_limiter, upload_limiter, consent_limiter)
