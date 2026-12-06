"""FastAPI app: CORS, routers, static frontend, lifespan."""

import hashlib
import html
import json
import logging
import asyncio
import mimetypes
import os
import re
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.core import db as dbmod
from app.core.config import FRONTEND_DIR, UPLOAD_DIR, settings
from app.core.db import get_db
from app.core.messages import ERRORS, error_code
from app.core.security import csp_limiter
from app.schemas.contractor import ProfileIn
from app.schemas.job import JobCreate
from app.schemas.quote import QuoteIn
from app.schemas.review import ReviewIn
from app.services import chat

# static icons (frontend/assets/icons): neither Windows nor the slim Docker image always know .webp
mimetypes.add_type("image/webp", ".webp")

from app.api import (
    account,
    admin,
    auth,
    chat_tools,
    contractors,
    conversations,
    favorites,
    google,
    jobs,
    quotes,
    reports,
    reviews,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    reminders = asyncio.create_task(chat.reminder_loop()) if settings.RUN_REMINDERS else None
    yield
    if reminders:
        reminders.cancel()
        with suppress(asyncio.CancelledError):
            await reminders
    await dbmod.engine.dispose()


app = FastAPI(
    title="ObraMap API",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/api/docs" if settings.DEBUG else None,
    openapi_url="/api/openapi.json" if settings.DEBUG else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)

# Short-lived signed session, only for the OAuth state/nonce during the Google redirect
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.JWT_SECRET,
    session_cookie="obramap_oauth",
    max_age=600,
    same_site="lax",
    https_only=settings.COOKIE_SECURE,
)


def content_security_policy() -> str:
    """Only our own scripts/styles/fonts (self-hosted, no inline scripts: pages load js/main.js), OSM tiles,
    the chat socket on our own host. Google sign-in is a popup on its own domain, so no third-party script or
    frame is allowed here. Inline style attributes stay allowed ('unsafe-inline' in style-src: Leaflet and
    templates set style=; no script can run from them)."""
    ws = settings.public_origin.replace("https://", "wss://").replace("http://", "ws://")
    return "; ".join(
        [
            "default-src 'self'",
            "script-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob: https://tile.openstreetmap.org",
            "font-src 'self'",
            f"connect-src 'self' {ws}",
            "frame-src 'none'",
            "frame-ancestors 'none'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self' https://accounts.google.com",
            "report-uri /api/csp-report",
        ]
    )


CSP = content_security_policy()
CSP_HEADER = "Content-Security-Policy-Report-Only" if settings.CSP_REPORT_ONLY else "Content-Security-Policy"
PERMISSIONS = "camera=(), microphone=(), geolocation=(self), payment=(), usb=(), browsing-topics=()"


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")  # uploads are never sniffed into HTML
    h.setdefault("X-Frame-Options", "DENY")  # no clickjacking of the deal buttons (old browsers)
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault(CSP_HEADER, CSP)
    h.setdefault("Permissions-Policy", PERMISSIONS)
    if settings.COOKIE_SECURE:
        h.setdefault("Strict-Transport-Security", "max-age=31536000")
    path = request.url.path
    if path.startswith(("/fonts/", "/vendor/")):
        h.setdefault("Cache-Control", "public, max-age=2592000")  # versioned third-party files, never change
    elif not path.startswith(("/api/", "/uploads/")):
        # pages, js, css: revalidate (ETag → 304) so a deploy never mixes an old auth.js with a new API
        h.setdefault("Cache-Control", "no-cache")
    return resp


def _coded(text: str) -> dict:
    """{"code", "params"} for a known Spanish message (the frontend translates it), else {}."""
    code, params = error_code(text)
    return ({"code": code, "params": params} if params else {"code": code}) if code else {}


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    headers = getattr(exc, "headers", None)
    if exc.status_code in (204, 304):
        return Response(status_code=exc.status_code, headers=headers)
    body = {"detail": exc.detail}
    if isinstance(exc.detail, str):
        body.update(_coded(exc.detail))
    return JSONResponse(body, status_code=exc.status_code, headers=headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # pydantic puts the submitted value in "input" (passwords, tokens…): never echo it back.
    # Our own rules ("Value error, <Spanish>") get a code; built-in ones keep type + numeric limits (ctx).
    errs = []
    for e in exc.errors():
        item = {k: e[k] for k in ("type", "loc", "msg") if k in e}
        ctx = {k: v for k, v in (e.get("ctx") or {}).items() if isinstance(v, (int, float, str))}
        if ctx and e.get("type") != "value_error":
            item["ctx"] = ctx
        if str(e.get("msg", "")).startswith("Value error, "):
            item.update(_coded(e["msg"][13:]))
        errs.append(item)
    return JSONResponse({"detail": jsonable_encoder(errs)}, status_code=422)


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    # Starlette logs the traceback and re-raises after this; /api keeps JSON, pages get 500.html
    if request.url.path.startswith("/api") or not (FRONTEND_DIR / "500.html").is_file():
        return JSONResponse({"detail": ERRORS["server_error"], "code": "server_error"}, status_code=500)
    return FileResponse(FRONTEND_DIR / "500.html", status_code=500)


api = APIRouter(prefix="/api")


@api.get("/health", tags=["meta"])
async def health(db: AsyncSession = Depends(get_db)):
    try:
        postgis = (await db.execute(text("SELECT postgis_version()"))).scalar_one()
    except Exception:  # DB down or PostGIS missing
        return JSONResponse({"status": "degraded", "db": "error"}, status_code=503)
    return {"status": "ok", "db": "ok", "postgis": postgis}


csp_log = logging.getLogger("obramap.csp")


@api.post("/csp-report", status_code=204, include_in_schema=False, dependencies=[Depends(csp_limiter)])
async def csp_report(request: Request):
    """Browsers POST CSP violations here (report-uri). Logged, truncated; never stored."""
    body = (await request.body())[:2000]
    try:
        rep = json.loads(body or b"{}").get("csp-report", {})
        csp_log.warning(
            "CSP %s: blocked=%s page=%s",
            rep.get("violated-directive") or rep.get("effective-directive"),
            str(rep.get("blocked-uri"))[:200],
            str(rep.get("document-uri"))[:200],
        )
    except (ValueError, AttributeError):
        pass
    return Response(status_code=204)


@api.get("/config", tags=["meta"])
async def public_config():
    """Feature flags the frontend needs before showing a control (no secrets) + text limits for the
    character counters, read from the same pydantic schemas that validate the requests."""
    return {"google_login": bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET), "limits": TEXT_LIMITS}


def _max_len(model, field: str) -> int:
    return next(m.max_length for m in model.model_fields[field].metadata if getattr(m, "max_length", None))


TEXT_LIMITS = {
    "job_description": _max_len(JobCreate, "description"),
    "quote_message": _max_len(QuoteIn, "message"),
    "review_comment": _max_len(ReviewIn, "comment"),
    "pro_bio": _max_len(ProfileIn, "bio"),
}


for r in (
    auth.router,
    account.router,
    google.router,
    jobs.router,
    jobs.geo_router,
    contractors.router,
    quotes.router,
    reviews.router,
    conversations.router,
    conversations.ws_router,
    chat_tools.router,
    reports.router,
    favorites.router,
    admin.router,
):
    api.include_router(r)
app.include_router(api)

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


_PAGES: dict[str, tuple[float, str]] = {}  # html path → (mtime, text with placeholders filled)


def _page_text(path: str) -> str:
    """Page HTML with %ORIGIN% (absolute og:url / og:image: crawlers need them), %OWNER_NAME% and
    %CONTACT_EMAIL% (legal pages) filled from settings. Cached until the file changes."""
    mtime = os.stat(path).st_mtime
    hit = _PAGES.get(path)
    if not hit or hit[0] != mtime:
        txt = Path(path).read_text("utf-8")
        for k, v in (
            ("%ORIGIN%", settings.public_origin),
            ("%OWNER_NAME%", html.escape(settings.OWNER_NAME)),
            ("%CONTACT_EMAIL%", html.escape(settings.CONTACT_EMAIL)),
        ):
            txt = txt.replace(k, v)
        hit = _PAGES[path] = (mtime, txt)
    return hit[1]


def _set_meta(page: str, key: str, value: str) -> str:
    """Replace content="…" of <meta property|name="key">; value is escaped here."""
    return re.sub(
        rf'(<meta (?:property|name)="{re.escape(key)}"[^>]*\bcontent=")[^"]*(")',
        lambda m: m.group(1) + html.escape(value, quote=True) + m.group(2),
        page,
        count=1,
    )


def _set_title(page: str, value: str) -> str:
    return re.sub(
        r"(<title[^>]*>)[^<]*(</title>)", lambda m: m.group(1) + html.escape(value) + m.group(2), page, count=1
    )


def _set_canonical(page: str, url: str) -> str:
    return re.sub(
        r'(<link rel="canonical" href=")[^"]*(")',
        lambda m: m.group(1) + html.escape(url, quote=True) + m.group(2),
        page,
        count=1,
    )


_CAT_ES = {
    "renovation": "Reformas",
    "electrical": "Electricidad",
    "plumbing": "Fontanería",
    "painting": "Pintura",
    "carpentry": "Carpintería",
    "tiling": "Suelos",
    "roofing": "Cubiertas",
    "demolition": "Demolición",
    "other": "Otros",
}


async def _job_meta(page: str, job_id: int) -> str | None:
    """/?job=<id>: crawlers and WhatsApp/Telegram previews don't run JS, so the page gets this job's title,
    description, canonical URL, district, first photo, and an escaped HTML summary inside #detailBody
    (replaced by JS on load). Returns None when the job does not exist or belongs to a banned/deleted user."""
    try:
        async with dbmod.SessionLocal() as db:
            out = jobs._out(*await jobs._get_job(db, job_id))
    except HTTPException:
        return None
    origin = settings.public_origin
    url = f"{origin}/?job={out.id}"
    og_title = f"{out.title} — ObraMap"
    page_title = f"ObraMap — {out.title}"
    place = f"{out.district}, Barcelona" if out.district else "Barcelona"
    desc = f"📍 {place} · {' '.join(out.description.split())[:140]}"
    page = _set_title(page, page_title)
    page = _set_canonical(page, url)
    for k, v in (
        ("og:title", og_title),
        ("twitter:title", og_title),
        ("og:description", desc),
        ("twitter:description", desc),
        ("description", desc),
        ("og:url", url),
    ):
        page = _set_meta(page, k, v)
    if out.photos:
        for k in ("og:image", "twitter:image"):
            page = _set_meta(page, k, origin + out.photos[0].url)
        page = re.sub(r'\s*<meta property="og:image:(?:width|height)"[^>]*>', "", page)  # sizes of og-image.png
    cat_name = _CAT_ES.get(out.category, out.category)
    ssr = (
        f'<div id="detailBody"><article>'
        f"<h1>{html.escape(out.title)}</h1>"
        f"<p>{html.escape(cat_name)} · {html.escape(place)}</p>"
        f"<p>{html.escape(out.description)}</p>"
        f"</article></div>"
    )
    return page.replace('<div id="detailBody"></div>', ssr, 1)


async def _contractor_meta(page: str, user_id: int) -> str | None:
    """/contractor.html?id=<id>: set unique title, description, canonical URL and an escaped HTML summary
    inside #content (replaced by JS on load). Returns None when the contractor does not exist or is hidden."""
    try:
        async with dbmod.SessionLocal() as db:
            p, _, _ = await contractors._load(db, user_id)
            name, headline, bio, district = p.user.name, p.headline or "", p.bio or "", p.district or "Barcelona"
            cats = ", ".join(_CAT_ES.get(c, c) for c in (p.categories or []))
    except HTTPException:
        return None
    origin = settings.public_origin
    url = f"{origin}/contractor.html?id={user_id}"
    title = f"ObraMap — {name}, profesional en {district}"
    raw_desc = " · ".join(s for s in (headline, " ".join(bio.split())) if s)
    desc = f"{name} en {district}, Barcelona. {raw_desc}"[:158].strip()
    page = _set_title(page, title)
    page = _set_canonical(page, url)
    for k, v in (("og:title", title), ("og:description", desc), ("description", desc)):
        page = _set_meta(page, k, v)
    meta_line = " · ".join(s for s in (headline, cats, f"{district}, Barcelona") if s)
    ssr = (
        f'<div class="wrap" id="content"><article>'
        f"<h1>{html.escape(name)}</h1>"
        f"<p>{html.escape(meta_line)}</p>"
        f"<p>{html.escape(bio)}</p>"
        f"</article></div>"
    )
    return page.replace('<div class="wrap" id="content"></div>', ssr, 1)


# ── SEO: robots.txt and dynamic sitemap.xml (1 h cache) ──
_SITEMAP_TTL = 3600
_SITEMAP_CACHE: tuple[float, str, bytes] | None = None  # (expires_monotonic, origin, xml_bytes)
_LEGAL_PAGES = ("aviso-legal.html", "privacidad.html", "cookies.html", "terminos.html")


def clear_sitemap_cache() -> None:
    global _SITEMAP_CACHE
    _SITEMAP_CACHE = None


def _iso_date(dt: datetime | None, fallback: str) -> str:
    if not dt:
        return fallback
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d") if dt.tzinfo else dt.strftime("%Y-%m-%d")


@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    origin = settings.public_origin
    lines = [
        "User-agent: *",
        "Allow: /",
        "Allow: /api/jobs",
        "Allow: /api/contractors",
        "Allow: /api/config",
        "Disallow: /admin",
        "Disallow: /admin.html",
        "Disallow: /api/",
        "Disallow: /dashboard",
        "Disallow: /dashboard.html",
        "Disallow: /messages",
        "Disallow: /messages.html",
        "Disallow: /verificar",
        "Disallow: /verificar.html",
        "Disallow: /restablecer",
        "Disallow: /restablecer.html",
        "Disallow: /404.html",
        "Disallow: /500.html",
        "",
        f"Sitemap: {origin}/sitemap.xml",
        "",
    ]
    return Response(
        "\n".join(lines), media_type="text/plain; charset=utf-8", headers={"Cache-Control": "public, max-age=3600"}
    )


@app.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml(db: AsyncSession = Depends(get_db)):
    global _SITEMAP_CACHE
    origin = settings.public_origin
    now_mono = time.monotonic()
    if _SITEMAP_CACHE and _SITEMAP_CACHE[0] > now_mono and _SITEMAP_CACHE[1] == origin:
        return Response(
            _SITEMAP_CACHE[2],
            media_type="application/xml; charset=utf-8",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    from app.models.contractor_profile import ContractorProfile
    from app.models.job import Job, JobStatus
    from app.models.user import Role, User

    now_utc = datetime.now(timezone.utc)
    today = now_utc.strftime("%Y-%m-%d")

    def _file_date(name: str) -> str:
        p = FRONTEND_DIR / name
        if not p.is_file():
            return today
        return datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d")

    job_rows = (
        await db.execute(
            select(Job.id, Job.created_at)
            .join(User, User.id == Job.owner_id)
            .where(
                Job.status == JobStatus.open,
                (Job.expires_at.is_(None) | (Job.expires_at > now_utc)),
                User.is_active.is_(True),
                User.banned_at.is_(None),
                User.deleted_at.is_(None),
            )
            .order_by(Job.created_at.desc())
        )
    ).all()

    pro_rows = (
        await db.execute(
            select(ContractorProfile.user_id, ContractorProfile.created_at)
            .join(User, User.id == ContractorProfile.user_id)
            .where(
                User.role == Role.contractor,
                User.is_active.is_(True),
                User.banned_at.is_(None),
                User.deleted_at.is_(None),
            )
            .order_by(ContractorProfile.user_id.asc())
        )
    ).all()

    urls: list[tuple[str, str]] = [(f"{origin}/", _file_date("index.html"))]
    for name in _LEGAL_PAGES:
        urls.append((f"{origin}/{name}", _file_date(name)))
    for jid, crt in job_rows:
        urls.append((f"{origin}/?job={jid}", _iso_date(crt, today)))
    for uid, crt in pro_rows:
        urls.append((f"{origin}/contractor.html?id={uid}", _iso_date(crt, today)))

    items = "".join(f"<url><loc>{xml_escape(loc)}</loc><lastmod>{lastmod}</lastmod></url>" for loc, lastmod in urls)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{items}</urlset>"
    ).encode("utf-8")
    _SITEMAP_CACHE = (now_mono + _SITEMAP_TTL, origin, body)
    return Response(
        body, media_type="application/xml; charset=utf-8", headers={"Cache-Control": "public, max-age=3600"}
    )


class Frontend(StaticFiles):
    """Static site; html=True serves frontend/404.html for unknown pages. Unknown /api/* paths fall
    through to this mount too, and must stay JSON errors, never the HTML page. HTML pages go through
    _page_text (placeholders) with their own ETag, so 304s keep working."""

    async def get_response(self, path: str, scope):
        # other methods keep StaticFiles' 405; path is normpath'd ("\" separators on Windows)
        if scope["method"] in ("GET", "HEAD") and path.replace("\\", "/").split("/")[0] == "api":
            raise HTTPException(404, "Not Found")
        resp = await super().get_response(path, scope)
        if not (isinstance(resp, FileResponse) and str(resp.path).endswith(".html")):
            return resp
        page = _page_text(str(resp.path))
        status_code = resp.status_code
        qs = parse_qs(scope.get("query_string", b"").decode())
        fname = Path(resp.path).name
        if fname == "index.html" and "job" in qs:
            job = qs["job"][0]
            rendered = await _job_meta(page, int(job)) if (job.isdigit() and len(job) < 10) else None
            if rendered is None:
                page = _page_text(str(FRONTEND_DIR / "404.html"))
                status_code = 404
            else:
                page = rendered
        elif fname == "contractor.html" and "id" in qs:
            pro_id = qs["id"][0]
            rendered = await _contractor_meta(page, int(pro_id)) if (pro_id.isdigit() and len(pro_id) < 10) else None
            if rendered is None:
                page = _page_text(str(FRONTEND_DIR / "404.html"))
                status_code = 404
            else:
                page = rendered
        body = page.encode()
        etag = f'"{hashlib.md5(body).hexdigest()}"'
        if status_code == 200 and etag in Headers(scope=scope).get("if-none-match", ""):
            return Response(status_code=304, headers={"etag": etag})
        return Response(body, status_code=status_code, media_type="text/html; charset=utf-8", headers={"etag": etag})


if FRONTEND_DIR.exists():
    app.mount("/", Frontend(directory=FRONTEND_DIR, html=True), name="frontend")
