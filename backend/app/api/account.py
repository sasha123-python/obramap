"""«Mi cuenta» privacy endpoints (RGPD): cookie-consent log."""
import ipaddress
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import parse_qs, unquote

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.deps import get_optional_user
from app.core.security import consent_limiter
from app.models.user import ConsentLog, User

router = APIRouter(tags=["account"])

CONSENT_COOKIE = "obramap_consent"
OptionalCategory = Literal["preferences", "analytics", "marketing"]


def truncate_ip(host: str | None) -> str | None:
    """IPv4 without the last octet (x.y.z.0), IPv6 cut to /48."""
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return None
    net = ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 48}", strict=False)
    return str(net.network_address)


async def log_consent(db: AsyncSession, request: Request, user_id: int, version: str, categories: list[str],
                      ts: int | None) -> None:
    """Adds a consent row unless the user's latest one is the same choice (page reloads, re-login). No commit."""
    at = datetime.fromtimestamp(ts, timezone.utc) if ts else datetime.now(timezone.utc)
    cats = sorted(set(categories))
    last = await db.scalar(select(ConsentLog).where(ConsentLog.user_id == user_id)
                           .order_by(ConsentLog.id.desc()).limit(1))
    if last and last.policy_version == version and sorted(last.categories) == cats and last.consented_at == at:
        return
    db.add(ConsentLog(user_id=user_id, policy_version=version, categories=cats, consented_at=at,
                      user_agent=(request.headers.get("user-agent") or "")[:255] or None,
                      ip_truncated=truncate_ip(request.client.host if request.client else None)))


def consent_from_cookie(request: Request) -> tuple[list[str], int] | None:
    """The banner's cookie (v=…&t=…&c=a.b) for the current policy version, else None."""
    raw = request.cookies.get(CONSENT_COOKIE)
    if not raw:
        return None
    q = parse_qs(unquote(raw))
    if q.get("v", [""])[0] != settings.COOKIE_POLICY_VERSION:
        return None
    try:
        ts = int(q.get("t", ["0"])[0])
    except ValueError:
        return None
    now = int(datetime.now(timezone.utc).timestamp())
    if not 0 < ts <= now + 300:
        return None
    cats = [c for c in q.get("c", [""])[0].split(".") if c in OptionalCategory.__args__]
    return cats, ts


async def log_consent_from_cookie(db: AsyncSession, request: Request, user_id: int) -> None:
    """At login / sign-up: the choice made while anonymous becomes provable for this account. No commit."""
    c = consent_from_cookie(request)
    if c:
        await log_consent(db, request, user_id, settings.COOKIE_POLICY_VERSION, *c)


class ConsentIn(BaseModel):
    version: str = Field(max_length=20)
    categories: list[OptionalCategory] = Field(default_factory=list, max_length=3)
    ts: int | None = Field(default=None, ge=0)


@router.post("/consent", status_code=204, dependencies=[Depends(consent_limiter)])
async def record_consent(data: ConsentIn, request: Request, user: User | None = Depends(get_optional_user),
                         db: AsyncSession = Depends(get_db)):
    """Called by the banner on every choice. Anonymous visitors: nothing is stored (the cookie is the record)."""
    if data.version != settings.COOKIE_POLICY_VERSION:
        raise HTTPException(status.HTTP_409_CONFLICT, "Versión de la política de cookies desactualizada")
    if user:
        now = int(datetime.now(timezone.utc).timestamp())
        ts = data.ts if data.ts and abs(now - data.ts) < 600 else now  # never trust an arbitrary client clock
        await log_consent(db, request, user.id, data.version, list(data.categories), ts)
        await db.commit()
    return Response(status_code=204)
