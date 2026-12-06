"""Passwords (argon2), JWT (PyJWT only), auth cookie, client IP behind the proxy, in-memory rate limiter."""

import hashlib
import hmac
import ipaddress
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import lru_cache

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


def ban_email_hash(email: str) -> str:
    """HMAC-SHA256 of the normalised e-mail (trim + lowercase): all that is kept of a banned account's address,
    enough to refuse the same address at sign-up / Google / «Cambiar email», useless without BAN_HASH_SECRET."""
    return hmac.new(settings.BAN_HASH_SECRET.encode(), email.strip().lower().encode(), hashlib.sha256).hexdigest()


def session_lifetime(remember: bool) -> timedelta:
    return timedelta(days=settings.REMEMBER_DAYS) if remember else timedelta(minutes=settings.JWT_EXPIRE_MINUTES)


def create_token(user_id: int, role: str, token_version: int = 0, remember: bool = False) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),  # always a string (RFC 7519)
        "role": role,
        "tv": token_version,  # ≠ users.token_version → revoked (logout-all, password, deletion)
        "jti": secrets.token_hex(16),  # single-session logout → revoked_tokens
        "rem": remember,  # re-issued cookies (role change) keep the same lifetime
        "iat": now,
        "exp": now + session_lifetime(remember),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    return jwt.decode(
        token,
        settings.JWT_SECRET,
        algorithms=[settings.JWT_ALGORITHM],
        options={"require": ["sub", "exp", "jti"]},
    )


def set_auth_cookie(response: Response, user, remember: bool = False) -> None:
    """«Recordarme» → persistent cookie for REMEMBER_DAYS; otherwise a browser-session cookie (no Max-Age)
    whose JWT still expires after JWT_EXPIRE_MINUTES."""
    response.set_cookie(
        settings.COOKIE_NAME,
        create_token(user.id, user.role.value, user.token_version or 0, remember),
        max_age=int(session_lifetime(True).total_seconds()) if remember else None,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(settings.COOKIE_NAME, path="/")


@lru_cache(maxsize=1)
def _proxy_nets(raw: tuple[str, ...]) -> tuple:
    return tuple(ipaddress.ip_network(n, strict=False) for n in raw)


def _is_proxy(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in _proxy_nets(tuple(settings.TRUSTED_PROXIES)))


def client_ip(request: Request) -> str:
    """The real visitor IP. X-Forwarded-For is read ONLY when the TCP peer is a trusted proxy (Caddy), and then
    from the right: each proxy appends the address it saw, so entries a client typed itself sit on the left
    and are never reached. Anything unparsable → the peer (never a client-chosen string)."""
    peer = request.client.host if request.client else "?"
    if not _is_proxy(peer):
        return peer
    hops = [h.strip() for v in request.headers.getlist("x-forwarded-for") for h in v.split(",")]
    for hop in reversed(hops):
        try:
            ip = str(ipaddress.ip_address(hop))
        except ValueError:
            return peer
        if not _is_proxy(ip):
            return ip
    return peer


class RateLimiter:
    """Sliding-window limiter per (client IP, bucket). Single-process only."""

    def __init__(self, limit: int, window_s: int, bucket: str):
        self.limit, self.window, self.bucket = limit, window_s, bucket
        self.hits: dict[str, deque] = defaultdict(deque)

    def __call__(self, request: Request) -> None:
        self.check(client_ip(request))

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
message_limiter = RateLimiter(20, 60, "message")  # per account
chat_start_limiter = RateLimiter(20, 3600, "chat-start")  # new conversations per account
upload_limiter = RateLimiter(30, 3600, "upload")  # photos (profile + chat) per account: disk filling
consent_limiter = RateLimiter(30, 60, "consent")
export_limiter = RateLimiter(5, 3600, "export")  # «Descargar mis datos» per account: a full dump is heavy
csp_limiter = RateLimiter(60, 60, "csp")
verify_limiter = RateLimiter(20, 60, "verify")  # per IP: guessing tokens / hammering «Reenviar»
reset_limiter = RateLimiter(5, 60, "password-reset")  # per IP: password reset requests & confirm
admin_limiter = RateLimiter(60, 60, "admin")  # per IP on admin actions + re-auth (password guessing)
report_limiter = RateLimiter(5, 3600, "report")  # per account: prevent spam reporting
report_ip_limiter = RateLimiter(15, 3600, "report-ip")  # per IP: prevent spam reporting
ALL_LIMITERS = (
    login_limiter,
    register_limiter,
    contact_limiter,
    contact_user_limiter,
    geo_limiter,
    message_limiter,
    chat_start_limiter,
    upload_limiter,
    consent_limiter,
    export_limiter,
    csp_limiter,
    verify_limiter,
    reset_limiter,
    admin_limiter,
    report_limiter,
    report_ip_limiter,
)
