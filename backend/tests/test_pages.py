"""Served HTML pages: link-preview tags (generic + per-job /?job=<id>), owner placeholders, ETag/304,
text limits for the character counters."""
import re

from app.core.config import FRONTEND_DIR, settings
from tests.conftest import make_job, make_user

PAGES = [p.name for p in FRONTEND_DIR.glob("*.html")]


def meta(html: str, key: str) -> str | None:
    m = re.search(rf'<meta (?:property|name)="{re.escape(key)}" content="([^"]*)"', html)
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
    assert title.startswith("Baño &lt;script&gt;&quot;x&quot;") and "<script>\"x\"" not in r.text
    assert "Gràcia" in meta(r.text, "og:description")
    assert meta(r.text, "og:url") == f"{settings.public_origin}/?job={job['id']}"
    assert meta(r.text, "og:image").endswith("/og-image.png")  # no photo → generic image


async def test_shared_link_of_missing_job_keeps_generic_tags(client):
    for q in ("999999", "abc", "1" * 30):
        r = await client.get(f"/?job={q}")
        assert r.status_code == 200 and meta(r.text, "og:title").startswith("ObraMap Barcelona")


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
