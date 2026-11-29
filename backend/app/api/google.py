"""Google OAuth (OpenID Connect) via Authlib. Runs in a popup; result goes back by postMessage
to the exact site origin. The JWT itself is only in the httpOnly cookie, never in JS."""
import html
import json

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.account import log_consent_from_cookie
from app.core.config import settings
from app.core.db import get_db
from app.core.security import set_auth_cookie
from app.models.user import Role, User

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
async def google_login(request: Request, role: Role = Query(Role.client)):
    if not (settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET):
        # opened in a popup: a readable page + postMessage (toast on the site), never raw JSON
        return _popup_result(False, error="El inicio de sesión con Google no está disponible ahora mismo. "
                                          "Entra con tu email y contraseña.", status_code=503)
    request.session["oauth_role"] = role.value
    return await oauth.google.authorize_redirect(request, settings.public_origin + CALLBACK_PATH)


@router.get("/callback")
async def google_callback(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError:
        # never echo e.error: it comes from the attacker-controllable ?error= query parameter
        return _popup_result(False, error="Google no completó el inicio de sesión")
    info = token.get("userinfo") or {}
    sub, email = info.get("sub"), (info.get("email") or "").lower()
    if not sub or not email or not info.get("email_verified"):
        return _popup_result(False, error="Email no verificado por Google")

    is_new = False
    user = await db.scalar(select(User).where(User.google_sub == sub))
    if not user:
        user = await db.scalar(select(User).where(User.email == email))
        if user and user.password_hash is not None:
            # Registration does not verify emails, so a password account with this address may have been
            # created by someone else (account pre-hijacking). Never auto-link it.
            return _popup_result(False, error="Ya existe una cuenta con este email. Entra con tu contraseña.")
        if user:
            user.google_sub = sub
        else:
            role = Role(request.session.pop("oauth_role", Role.client.value))
            user = User(email=email, name=(info.get("name") or email.split("@")[0])[:80],
                        google_sub=sub, role=role, is_active=True, failed_logins=0)
            db.add(user)
            is_new = True
    if not user.is_active:
        return _popup_result(False, error="Cuenta desactivada")
    await db.flush()
    await log_consent_from_cookie(db, request, user.id)
    await db.commit()

    resp = _popup_result(True, is_new=is_new)
    set_auth_cookie(resp, user.id, user.role.value)
    return resp


def _js(s: str) -> str:
    """Make JSON safe inside an inline <script> (no </script>, <!--, or & breakouts)."""
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _popup_result(ok: bool, *, is_new: bool = False, error: str = "", status_code: int | None = None) -> HTMLResponse:
    msg = _js(json.dumps({"type": "obramap:google", "ok": ok, "isNew": is_new, "error": error}))
    origin = _js(json.dumps(settings.public_origin))
    body = f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><title>ObraMap</title></head>
<body style="background:#0f0f0f;color:#f0ede8;font-family:Inter,sans-serif;display:grid;place-items:center;height:100vh;margin:0">
<div style="max-width:420px;padding:24px;text-align:center">
<div style="font-weight:800;font-size:20px;margin-bottom:14px">Obra<span style="color:#f5a623">Map</span></div>
<p style="line-height:1.5">{html.escape(error) if error else "Conectado. Puedes cerrar esta ventana."}</p>
<p><a href="/" style="color:#f5a623">Volver a ObraMap</a></p></div>
<script>
  if (window.opener) {{ window.opener.postMessage({msg}, {origin}); window.close(); }}
  else if ({"true" if ok else "false"}) {{ location.replace("/"); }}
</script></body></html>"""
    return HTMLResponse(body, status_code=status_code or (200 if ok else 400))
