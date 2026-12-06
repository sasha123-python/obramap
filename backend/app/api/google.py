"""Google OAuth (OpenID Connect) via Authlib. Runs in a popup; result goes back by postMessage
to the exact site origin. The JWT itself is only in the httpOnly cookie, never in JS."""

import html
import json
from datetime import datetime, timedelta, timezone

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.account import is_banned_email, log_consent_from_cookie
from app.core.config import settings
from app.core.db import get_db
from app.core.messages import ERRORS, error_code
from app.core.security import set_auth_cookie
from app.models.user import Role, User
from app.services import notifications

router = APIRouter(prefix="/auth/google", tags=["auth"])

oauth = OAuth()
oauth.register(
    name="google",
    client_id=settings.GOOGLE_CLIENT_ID,
    client_secret=settings.GOOGLE_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

CALLBACK_PATH = "/api/auth/google/callback"


@router.get("/login")
async def google_login(
    request: Request,
    role: Role = Query(Role.client),
    terms: bool = Query(False),
    newsletter: bool = Query(False),
    remember: bool = Query(False),
):
    """`terms` / `newsletter` come from the sign-up form checkboxes (a new account needs terms=1);
    `remember` from «Recordarme»."""
    if not (settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET):
        # opened in a popup: a readable page + postMessage (toast on the site), never raw JSON
        return _popup_result(
            False,
            error="El inicio de sesión con Google no está disponible ahora mismo. Entra con tu email y contraseña.",
            status_code=503,
        )
    request.session.update(
        oauth_role=role.value, oauth_terms=terms, oauth_newsletter=newsletter, oauth_remember=remember
    )
    return await oauth.google.authorize_redirect(request, settings.public_origin + CALLBACK_PATH)


@router.get("/callback")
async def google_callback(request: Request, bg: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError:
        # never echo e.error: it comes from the attacker-controllable ?error= query parameter
        return _popup_result(False, error="Google no completó el inicio de sesión")
    info = token.get("userinfo") or {}
    sub, email = info.get("sub"), (info.get("email") or "").lower()
    if not sub or not email or not info.get("email_verified"):
        return _popup_result(False, error="Email no verificado por Google")
    remember = bool(request.session.pop("oauth_remember", False))
    if await is_banned_email(db, email):  # the banned account itself is anonymised: only the hash is left
        return _popup_result(
            False,
            error="Tu cuenta ha sido suspendida permanentemente por incumplir las normas de ObraMap.",
            status_code=403,
        )

    is_new = False
    user = await db.scalar(select(User).where(User.google_sub == sub))
    if not user:
        user = await db.scalar(select(User).where(User.email == email).with_for_update())
        if user and user.banned_at is not None:
            return _popup_result(
                False,
                error="Tu cuenta ha sido suspendida permanentemente por incumplir las normas de ObraMap.",
                status_code=403,
            )
        if user and user.password_hash is not None and user.email_verified_at is None:
            now = datetime.now(timezone.utc)
            if user.deleted_at is None and user.created_at <= now - timedelta(hours=settings.EMAIL_TOKEN_HOURS):
                # stale unconfirmed squatter (>24 h): discard it and let the real Google-verified owner sign up
                if not request.session.get("oauth_terms", False):
                    return _popup_result(False, error=ERRORS["google_no_account"])
                await db.delete(user)
                await db.flush()
                user = None
            else:
                # an unconfirmed password account with this address may have been created by someone else
                # (account pre-hijacking). Only a confirmed one is linked: then both sides proved the address.
                return _popup_result(
                    False,
                    error="No se pudo vincular este email con Google. Si es tu correo, "
                    "recupera el acceso con «¿Olvidaste tu contraseña?».",
                )
        if user:
            user.google_sub = sub
        else:
            if not request.session.pop("oauth_terms", False):  # the sign-up checkbox: 18+ and Términos/Privacidad
                return _popup_result(False, error=ERRORS["google_no_account"])
            role = Role(request.session.pop("oauth_role", Role.client.value))
            user = User(
                email=email,
                name=(info.get("name") or email.split("@")[0])[:80],
                google_sub=sub,
                role=role,
                is_active=True,
                failed_logins=0,
                terms_version=settings.TERMS_VERSION,
                terms_accepted_at=datetime.now(timezone.utc),
                newsletter=bool(request.session.pop("oauth_newsletter", False)),
            )
            db.add(user)
            is_new = True
    if user.banned_at is not None:
        return _popup_result(
            False,
            error="Tu cuenta ha sido suspendida permanentemente por incumplir las normas de ObraMap.",
            status_code=403,
        )
    if not user.is_active:
        return _popup_result(False, error="Cuenta desactivada")
    if user.email_verified_at is None and user.email == email:
        user.email_verified_at = datetime.now(timezone.utc)  # Google says email_verified for this address
    await db.flush()
    await log_consent_from_cookie(db, request, user.id)
    await db.commit()
    if is_new:
        bg.add_task(notifications.welcome, user.email, user.name, user.role.value, lang=user.lang)

    resp = _popup_result(True, is_new=is_new)
    set_auth_cookie(resp, user, remember)
    resp.background = bg
    return resp


def _popup_result(ok: bool, *, is_new: bool = False, error: str = "", status_code: int | None = None) -> HTMLResponse:
    """Popup page. No inline script (CSP): the result travels as inert JSON, /js/oauth-popup.js posts it to
    the opener on our exact origin. json.dumps + "<" escaping keeps the data block unbreakable."""
    data = json.dumps(
        {
            "type": "obramap:google",
            "ok": ok,
            "isNew": is_new,
            "error": error,
            "code": error_code(error)[0] if error else None,  # the site shows errors.<code>
            "origin": settings.public_origin,
        }
    ).replace("<", "\\u003c")
    body = f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><title>ObraMap</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/css/tokens.css"><link rel="stylesheet" href="/css/base.css">
<link rel="stylesheet" href="/css/components.css"></head>
<body class="oauth-page"><div class="oauth-box">
<div class="logo">Obra<span>Map</span></div>
<p>{html.escape(error) if error else "Conectado. Puedes cerrar esta ventana."}</p>
<p><a href="/">Volver a ObraMap</a></p></div>
<script type="application/json" id="oauthResult">{data}</script>
<script src="/js/oauth-popup.js"></script></body></html>"""
    return HTMLResponse(body, status_code=status_code or (200 if ok else 400))
