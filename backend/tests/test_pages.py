"""Served HTML pages: link-preview tags (generic + per-job /?job=<id>), SEO meta/canonical/JSON-LD,
robots.txt, dynamic sitemap.xml, owner placeholders, ETag/304, text limits for the character counters."""

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from sqlalchemy import update

from app.core.config import FRONTEND_DIR, settings
from app.api.seo import clear_sitemap_cache
from app.models.job import Job, JobStatus
from app.models.user import User
from tests.conftest import make_job, make_pro, make_user
from tests.test_jobs import new_client

PAGES = [p.name for p in FRONTEND_DIR.glob("*.html")]
PUBLIC_PAGES = ("index.html", "contractor.html", "aviso-legal.html", "privacidad.html", "cookies.html", "terminos.html")
PRIVATE_PAGES = (
    "admin.html",
    "dashboard.html",
    "messages.html",
    "verificar.html",
    "restablecer.html",
    "404.html",
    "500.html",
)


def meta(html: str, key: str) -> str | None:
    m = re.search(rf'<meta (?:property|name)="{re.escape(key)}"[^>]*\bcontent="([^"]*)"', html)
    return m and m.group(1)


def page_title(html: str) -> str | None:
    m = re.search(r"<title[^>]*>([^<]*)</title>", html)
    return m and m.group(1)


def canonical(html: str) -> str | None:
    m = re.search(r'<link rel="canonical" href="([^"]*)"', html)
    return m and m.group(1)


async def test_every_page_has_preview_tags_with_absolute_urls(client):
    origin = settings.public_origin
    for name in PAGES:
        r = await client.get(f"/{name}")
        assert r.status_code == 200, name
        for k in ("og:title", "og:description", "og:image", "twitter:card", "twitter:image"):
            assert meta(r.text, k), f"{name}: {k}"
        assert meta(r.text, "og:image") == f"{origin}/og-image.png", name
        assert "%ORIGIN%" not in r.text and "%OWNER_NAME%" not in r.text and "%CONTACT_EMAIL%" not in r.text, name


async def test_og_image_is_1200x630():
    from PIL import Image

    with Image.open(FRONTEND_DIR / "og-image.png") as im:
        assert im.size == (1200, 630)


async def test_unknown_page_is_styled_404_with_home_button(client):
    r = await client.get("/no/existe.html")
    assert r.status_code == 404 and 'href="/"' in r.text and "err-code" in r.text


async def test_shared_job_link_gets_job_tags_escaped(client):
    await make_user(client)
    job = await make_job(client, title='Baño <script>"x"</script>', district="Gràcia")
    r = await client.get(f"/?job={job['id']}")
    assert r.status_code == 200
    title = meta(r.text, "og:title")
    assert title.startswith("Baño &lt;script&gt;&quot;x&quot;") and '<script>"x"' not in r.text
    assert page_title(r.text).startswith("ObraMap — Baño &lt;script&gt;")
    assert "Gràcia" in meta(r.text, "og:description")
    assert "Gràcia" in meta(r.text, "description")
    assert canonical(r.text) == f"{settings.public_origin}/?job={job['id']}"
    assert meta(r.text, "og:url") == f"{settings.public_origin}/?job={job['id']}"
    assert meta(r.text, "og:image").endswith("/og-image.png")  # no photo → generic image
    # Server-side fallback content inside #detailBody (crawlers see job text without JS, safely escaped)
    assert '<div id="detailBody"><article><h1>Baño &lt;script&gt;&quot;x&quot;&lt;/script&gt;</h1>' in r.text
    assert "Reformas · Gràcia, Barcelona" in r.text


async def test_contractor_page_gets_ssr_content_and_meta(client):
    pro = await make_pro(client, email="ssr-pro@test.es", name="Carlos <b>Pro</b>")
    r = await client.get(f"/contractor.html?id={pro['id']}")
    assert r.status_code == 200
    assert canonical(r.text) == f"{settings.public_origin}/contractor.html?id={pro['id']}"
    assert page_title(r.text).startswith("ObraMap — Carlos &lt;b&gt;Pro&lt;/b&gt;")
    assert '<div class="wrap" id="content"><article><h1>Carlos &lt;b&gt;Pro&lt;/b&gt;</h1>' in r.text
    assert "<b>Pro</b>" not in r.text


async def test_shared_link_of_missing_job_or_contractor_returns_404(client):
    for q in ("999999", "abc", "1" * 30):
        r = await client.get(f"/?job={q}")
        assert r.status_code == 404 and 'name="robots" content="noindex"' in r.text and "err-code" in r.text
        r2 = await client.get(f"/contractor.html?id={q}")
        assert r2.status_code == 404 and 'name="robots" content="noindex"' in r2.text and "err-code" in r2.text


async def test_public_pages_seo_meta_canonical_and_noindex_split(client):
    origin = settings.public_origin
    seen_titles = set()
    for name in PUBLIC_PAGES:
        url = "/" if name == "index.html" else f"/{name}"
        r = await client.get(url)
        assert r.status_code == 200, name
        assert "noindex" not in r.text.lower() and "x-robots-tag" not in {k.lower() for k in r.headers}, name
        t = page_title(r.text)
        assert t and t.startswith("ObraMap") and t not in seen_titles, (name, t)
        seen_titles.add(t)
        desc = meta(r.text, "description")
        assert desc and 140 <= len(desc) <= 160, (name, len(desc or ""), desc)
        assert canonical(r.text) == f"{origin}{url}", name
    for name in PRIVATE_PAGES:
        r = await client.get(f"/{name}")
        assert r.status_code == 200 and 'name="robots" content="noindex"' in r.text, name


async def test_homepage_json_ld(client):
    r = await client.get("/")
    assert r.status_code == 200
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', r.text, re.S)
    assert m, "JSON-LD missing on homepage"
    data = json.loads(m.group(1))
    by_type = {node["@type"]: node for node in data["@graph"]}
    origin = settings.public_origin
    assert by_type["WebSite"]["name"] == "ObraMap"
    assert by_type["WebSite"]["alternateName"] == "ObraMap Barcelona"
    assert by_type["WebSite"]["url"] == f"{origin}/"
    assert by_type["Organization"]["name"] == "ObraMap"
    assert by_type["Organization"]["url"] == f"{origin}/"
    assert by_type["Organization"]["logo"] == f"{origin}/og-image.png"
    assert by_type["Organization"]["email"] == "info@obramap.eu"


async def test_robots_txt(client):
    r = await client.get("/robots.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert "max-age=3600" in r.headers["cache-control"]
    body = r.text
    assert "User-agent: *" in body and "Allow: /" in body
    for allowed in ("/api/jobs", "/api/contractors", "/api/config"):
        assert f"Allow: {allowed}" in body
    for path in ("/admin", "/api/", "/dashboard", "/messages", "/verificar", "/restablecer"):
        assert f"Disallow: {path}" in body
    assert f"Sitemap: {settings.public_origin}/sitemap.xml" in body


async def test_sitemap_xml_valid_and_filters_banned_deleted_private(client, db):
    clear_sitemap_cache()
    origin = settings.public_origin
    # Active client with 1 open job, 1 cancelled job, 1 expired job
    await make_user(client, email="ok@test.es", name="Ok Client")
    open_job = await make_job(client, title="Reforma cocina abierta")
    cancelled_job = await make_job(client, title="Obra cancelada")
    await db.execute(update(Job).where(Job.id == cancelled_job["id"]).values(status=JobStatus.cancelled))
    expired_job = await make_job(client, title="Obra caducada")
    await db.execute(
        update(Job)
        .where(Job.id == expired_job["id"])
        .values(expires_at=datetime.now(timezone.utc) - timedelta(hours=1))
    )

    # Banned client's job must NOT appear
    banned_c = new_client()
    banned_u = await make_user(banned_c, email="banned@test.es", name="Banned")
    banned_job = await make_job(banned_c, title="Obra de baneado")
    await db.execute(
        update(User).where(User.id == banned_u["id"]).values(is_active=False, banned_at=datetime.now(timezone.utc))
    )

    # Deleted client's job must NOT appear
    del_c = new_client()
    del_u = await make_user(del_c, email="del@test.es", name="Deleted")
    del_job = await make_job(del_c, title="Obra de eliminado")
    await db.execute(
        update(User).where(User.id == del_u["id"]).values(is_active=False, deleted_at=datetime.now(timezone.utc))
    )

    # Active contractor & banned contractor
    pro_c = new_client()
    pro_u = await make_pro(pro_c, email="pro-ok@test.es", name="Pro Activo")
    bad_pro_c = new_client()
    bad_pro_u = await make_pro(bad_pro_c, email="pro-ban@test.es", name="Pro Baneado")
    await db.execute(
        update(User).where(User.id == bad_pro_u["id"]).values(is_active=False, banned_at=datetime.now(timezone.utc))
    )
    await db.commit()

    r = await client.get("/sitemap.xml")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert "max-age=3600" in r.headers["cache-control"]

    root = ET.fromstring(r.text)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = {u.find("s:loc", ns).text: u.find("s:lastmod", ns).text for u in root.findall("s:url", ns)}
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", d or "") for d in locs.values())

    # Public pages & active entities present
    for expected in (
        f"{origin}/",
        f"{origin}/aviso-legal.html",
        f"{origin}/privacidad.html",
        f"{origin}/cookies.html",
        f"{origin}/terminos.html",
        f"{origin}/?job={open_job['id']}",
        f"{origin}/contractor.html?id={pro_u['id']}",
    ):
        assert expected in locs, expected

    # Private / banned / deleted / non-open entities absent
    for forbidden in (
        f"{origin}/?job={cancelled_job['id']}",
        f"{origin}/?job={expired_job['id']}",
        f"{origin}/?job={banned_job['id']}",
        f"{origin}/?job={del_job['id']}",
        f"{origin}/contractor.html?id={bad_pro_u['id']}",
    ):
        assert forbidden not in locs, forbidden
    for loc in locs:
        for priv in ("/admin", "/dashboard", "/messages", "/verificar", "/restablecer", "/api/"):
            assert priv not in loc, loc

    # 1-hour cache returns same payload until cleared
    extra_job = await make_job(client, title="Obra nueva tras cache")
    r_cached = await client.get("/sitemap.xml")
    assert f"/?job={extra_job['id']}" not in r_cached.text
    clear_sitemap_cache()
    r_fresh = await client.get("/sitemap.xml")
    assert f"/?job={extra_job['id']}" in r_fresh.text

    for c in (banned_c, del_c, pro_c, bad_pro_c):
        await c.aclose()


async def test_html_etag_304(client):
    r = await client.get("/aviso-legal.html")
    etag = r.headers["etag"]
    assert r.headers["cache-control"] == "no-cache"
    r2 = await client.get("/aviso-legal.html", headers={"If-None-Match": etag})
    assert r2.status_code == 304


async def test_owner_name_filled_on_legal_pages(client):
    for name in ("aviso-legal.html", "privacidad.html"):
        r = await client.get(f"/{name}")
        assert settings.OWNER_NAME in r.text and settings.CONTACT_EMAIL in r.text, name


async def test_every_page_has_the_legal_footer():
    """ui.js fills [data-site-footer] with links to the 4 legal pages."""
    for name in PAGES:
        assert "data-site-footer" in (FRONTEND_DIR / name).read_text("utf-8"), name
    ui = (FRONTEND_DIR / "js" / "ui.js").read_text("utf-8")
    for page in ("aviso-legal", "privacidad", "cookies", "terminos"):
        assert f'"/{page}.html"' in ui


async def test_register_requires_adult_and_terms(client):
    body = {"email": "kid@test.es", "password": "Secret123", "name": "Kid"}
    for extra in ({}, {"accept_terms": False}):
        r = await client.post("/api/auth/register", json={**body, **extra})
        assert r.status_code == 422 and r.json()["detail"][0]["code"] == "terms_required"
        assert "18" in r.json()["detail"][0]["msg"]


async def test_config_exposes_text_limits(client):
    lim = (await client.get("/api/config")).json()["limits"]
    assert lim == {"job_description": 4000, "quote_message": 2000, "review_comment": 2000, "pro_bio": 3000}
