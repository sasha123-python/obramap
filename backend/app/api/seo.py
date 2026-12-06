"""SEO: robots.txt, sitemap.xml and meta tags for shared links. Crawlers and WhatsApp/Telegram previews
don't run JS, so /?job=<id> and /contractor.html?id=<id> get that listing's tags and a short HTML summary."""

import html
import re
import time
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import contractors, jobs
from app.core import db as dbmod
from app.core.config import FRONTEND_DIR, settings
from app.core.db import get_db
from app.models.contractor_profile import ContractorProfile
from app.models.job import Job, JobStatus
from app.models.user import Role, User

router = APIRouter(include_in_schema=False)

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


# ── Shared links: page HTML with the listing's title, description and canonical URL ──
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


async def render_shared_listing(file_name: str, query: dict[str, list[str]], page: str) -> str | None:
    """index.html?job=<id> and contractor.html?id=<id> get that listing's tags. Any other page comes back
    unchanged. None means the listing does not exist or is hidden: the caller serves the 404 page."""
    if file_name == "index.html" and "job" in query:
        raw_id, render = query["job"][0], _job_page
    elif file_name == "contractor.html" and "id" in query:
        raw_id, render = query["id"][0], _contractor_page
    else:
        return page
    if not (raw_id.isdigit() and len(raw_id) < 10):
        return None
    return await render(page, int(raw_id))


async def _job_page(page: str, job_id: int) -> str | None:
    """Job title, description, canonical URL, district, first photo, and an escaped HTML summary inside
    #detailBody (replaced by JS on load). None when the job does not exist or its owner is banned/deleted."""
    try:
        async with dbmod.SessionLocal() as db:
            out = jobs._out(*await jobs._get_job(db, job_id))
    except HTTPException:
        return None
    origin = settings.public_origin
    url = f"{origin}/?job={out.id}"
    og_title = f"{out.title} — ObraMap"
    place = f"{out.district}, Barcelona" if out.district else "Barcelona"
    desc = f"📍 {place} · {' '.join(out.description.split())[:140]}"
    page = _set_title(page, f"ObraMap — {out.title}")
    page = _set_canonical(page, url)
    for key, value in (
        ("og:title", og_title),
        ("twitter:title", og_title),
        ("og:description", desc),
        ("twitter:description", desc),
        ("description", desc),
        ("og:url", url),
    ):
        page = _set_meta(page, key, value)
    if out.photos:
        for key in ("og:image", "twitter:image"):
            page = _set_meta(page, key, origin + out.photos[0].url)
        page = re.sub(r'\s*<meta property="og:image:(?:width|height)"[^>]*>', "", page)  # sizes of og-image.png
    cat_name = _CAT_ES.get(out.category, out.category)
    summary = (
        f'<div id="detailBody"><article>'
        f"<h1>{html.escape(out.title)}</h1>"
        f"<p>{html.escape(cat_name)} · {html.escape(place)}</p>"
        f"<p>{html.escape(out.description)}</p>"
        f"</article></div>"
    )
    return page.replace('<div id="detailBody"></div>', summary, 1)


async def _contractor_page(page: str, user_id: int) -> str | None:
    """Contractor title, description, canonical URL and an escaped HTML summary inside #content
    (replaced by JS on load). None when the contractor does not exist or is hidden."""
    try:
        async with dbmod.SessionLocal() as db:
            p, _, _ = await contractors._load(db, user_id)
            name, headline, bio, district = p.user.name, p.headline or "", p.bio or "", p.district or "Barcelona"
            cats = ", ".join(_CAT_ES.get(c, c) for c in (p.categories or []))
    except HTTPException:
        return None
    url = f"{settings.public_origin}/contractor.html?id={user_id}"
    title = f"ObraMap — {name}, profesional en {district}"
    about = " · ".join(s for s in (headline, " ".join(bio.split())) if s)
    desc = f"{name} en {district}, Barcelona. {about}"[:158].strip()
    page = _set_title(page, title)
    page = _set_canonical(page, url)
    for key, value in (("og:title", title), ("og:description", desc), ("description", desc)):
        page = _set_meta(page, key, value)
    meta_line = " · ".join(s for s in (headline, cats, f"{district}, Barcelona") if s)
    summary = (
        f'<div class="wrap" id="content"><article>'
        f"<h1>{html.escape(name)}</h1>"
        f"<p>{html.escape(meta_line)}</p>"
        f"<p>{html.escape(bio)}</p>"
        f"</article></div>"
    )
    return page.replace('<div class="wrap" id="content"></div>', summary, 1)


# ── robots.txt ──
_ROBOTS_LINES = [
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
]


@router.get("/robots.txt")
async def robots_txt():
    body = "\n".join([*_ROBOTS_LINES, f"Sitemap: {settings.public_origin}/sitemap.xml", ""])
    return Response(body, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "public, max-age=3600"})


# ── sitemap.xml: home, legal pages, open jobs, visible contractors. Built at most once an hour. ──
_SITEMAP_TTL = 3600
_SITEMAP_CACHE: tuple[float, str, bytes] | None = None  # (expires_monotonic, origin, xml_bytes)
_LEGAL_PAGES = ("aviso-legal.html", "privacidad.html", "cookies.html", "terminos.html")


def clear_sitemap_cache() -> None:
    global _SITEMAP_CACHE
    _SITEMAP_CACHE = None


def _xml_response(body: bytes) -> Response:
    return Response(
        body, media_type="application/xml; charset=utf-8", headers={"Cache-Control": "public, max-age=3600"}
    )


def _iso_date(dt: datetime | None, fallback: str) -> str:
    if not dt:
        return fallback
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d") if dt.tzinfo else dt.strftime("%Y-%m-%d")


def _file_date(name: str, fallback: str) -> str:
    """Last change of a frontend file, as the page's lastmod."""
    path = FRONTEND_DIR / name
    if not path.is_file():
        return fallback
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d")


async def _sitemap_urls(db: AsyncSession, origin: str) -> list[tuple[str, str]]:
    """(url, lastmod) for every public page; hidden owners (inactive, banned, deleted) are left out."""
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    visible_user = (User.is_active.is_(True), User.banned_at.is_(None), User.deleted_at.is_(None))
    job_rows = (
        await db.execute(
            select(Job.id, Job.created_at)
            .join(User, User.id == Job.owner_id)
            .where(
                Job.status == JobStatus.open,
                (Job.expires_at.is_(None) | (Job.expires_at > now)),
                *visible_user,
            )
            .order_by(Job.created_at.desc())
        )
    ).all()
    pro_rows = (
        await db.execute(
            select(ContractorProfile.user_id, ContractorProfile.created_at)
            .join(User, User.id == ContractorProfile.user_id)
            .where(User.role == Role.contractor, *visible_user)
            .order_by(ContractorProfile.user_id.asc())
        )
    ).all()

    urls = [(f"{origin}/", _file_date("index.html", today))]
    for name in _LEGAL_PAGES:
        urls.append((f"{origin}/{name}", _file_date(name, today)))
    for job_id, created in job_rows:
        urls.append((f"{origin}/?job={job_id}", _iso_date(created, today)))
    for user_id, created in pro_rows:
        urls.append((f"{origin}/contractor.html?id={user_id}", _iso_date(created, today)))
    return urls


@router.get("/sitemap.xml")
async def sitemap_xml(db: AsyncSession = Depends(get_db)):
    global _SITEMAP_CACHE
    origin = settings.public_origin
    now = time.monotonic()
    if _SITEMAP_CACHE and _SITEMAP_CACHE[0] > now and _SITEMAP_CACHE[1] == origin:
        return _xml_response(_SITEMAP_CACHE[2])

    urls = await _sitemap_urls(db, origin)
    items = "".join(f"<url><loc>{xml_escape(loc)}</loc><lastmod>{lastmod}</lastmod></url>" for loc, lastmod in urls)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{items}</urlset>"
    ).encode("utf-8")
    _SITEMAP_CACHE = (now + _SITEMAP_TTL, origin, body)
    return _xml_response(body)
