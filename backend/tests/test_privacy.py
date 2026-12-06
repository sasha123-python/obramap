"""Cookie consent (banner + log), static pages without third-party resources or inline scripts."""

import re
from pathlib import Path

from sqlalchemy import select

from app.api.account import truncate_ip
from app.core.config import FRONTEND_DIR, settings
from app.models.user import ConsentLog
from tests.conftest import make_user

V = settings.COOKIE_POLICY_VERSION


def consent_cookie(cats="analytics", ts=1795900000, v=V):
    from urllib.parse import quote

    return quote(f"v={v}&t={ts}&c={cats}")


async def logs(db):
    return (await db.scalars(select(ConsentLog).order_by(ConsentLog.id))).all()


async def test_js_policy_version_matches_backend():
    js = (FRONTEND_DIR / "js" / "consent.js").read_text(encoding="utf-8")
    assert re.search(r'POLICY_VERSION = "([^"]+)"', js).group(1) == V


async def test_anonymous_consent_is_not_stored(client, db):
    r = await client.post("/api/consent", json={"version": V, "categories": ["analytics"]})
    assert r.status_code == 204
    assert await logs(db) == []


async def test_logged_in_consent_is_logged_with_truncated_ip(client, db):
    me = await make_user(client)
    r = await client.post(
        "/api/consent",
        json={"version": V, "categories": ["marketing", "analytics"]},
        headers={"User-Agent": "TestUA/1.0"},
    )
    assert r.status_code == 204
    [row] = await logs(db)
    assert row.user_id == me["id"] and row.policy_version == V
    assert row.categories == ["analytics", "marketing"]
    assert row.user_agent == "TestUA/1.0" and row.ip_truncated == "127.0.0.0"


async def test_consent_rejects_old_version_and_unknown_category(client):
    await make_user(client)
    assert (await client.post("/api/consent", json={"version": "1999-01-01", "categories": []})).status_code == 409
    assert (await client.post("/api/consent", json={"version": V, "categories": ["necessary"]})).status_code == 422


async def test_reject_all_is_logged_too_and_same_choice_not_duplicated(client, db):
    await make_user(client)
    import time

    ts = int(time.time())
    for _ in range(2):
        await client.post("/api/consent", json={"version": V, "categories": [], "ts": ts})
    rows = await logs(db)
    assert len(rows) == 1 and rows[0].categories == []


async def test_choice_made_before_login_is_logged_at_login(client, db):
    await make_user(client, email="c@test.es")
    await client.post("/api/auth/logout")
    client.cookies.set("obramap_consent", consent_cookie("preferences.analytics"))
    r = await client.post("/api/auth/login", json={"email": "c@test.es", "password": "Secret123"})
    assert r.status_code == 200
    rows = await logs(db)
    assert [r.categories for r in rows][-1] == ["analytics", "preferences"]
    # a stale policy version in the cookie is not proof of anything
    client.cookies.set("obramap_consent", consent_cookie("marketing", v="1999-01-01"))
    await client.post("/api/auth/login", json={"email": "c@test.es", "password": "Secret123"})
    assert len(await logs(db)) == len(rows)


async def test_truncate_ip():
    assert truncate_ip("83.45.120.77") == "83.45.120.0"
    assert truncate_ip("2a02:9130:abcd:1234::1") == "2a02:9130:abcd::"
    assert truncate_ip("garbage") is None


PAGES = sorted(Path(FRONTEND_DIR).glob("*.html"))


async def test_pages_load_nothing_from_third_parties_and_have_no_inline_code():
    assert PAGES
    for p in PAGES:
        html = p.read_text(encoding="utf-8")
        for tag in re.findall(r"<(?:script|link)\b[^>]*>", html):
            src = re.search(r'(?:src|href)="([^"]+)"', tag)
            assert not (src and re.match(r"(https?:)?//", src.group(1))), f"{p.name}: external {tag}"
        # CSP script-src 'self': no inline <script> bodies (inert JSON-LD data blocks are ok) and no on*= handlers
        assert not re.search(r'<script(?![^>]*\b(?:src=|type="application/ld\+json"))[^>]*>\s*\S', html), (
            f"{p.name}: inline script"
        )
        assert not re.search(r"\son[a-z]+\s*=", html), f"{p.name}: inline handler"
        assert "fonts.googleapis" not in html and "unpkg.com" not in html


async def test_every_page_has_footer_with_cookie_settings():
    for p in PAGES:
        assert "data-site-footer" in p.read_text(encoding="utf-8"), p.name
    js = (FRONTEND_DIR / "js" / "ui.js").read_text(encoding="utf-8")
    assert 'data-consent="settings"' in js and 't("footer.cookie_settings")' in js
    es = (FRONTEND_DIR / "i18n" / "es.json").read_text(encoding="utf-8")
    assert '"cookie_settings": "Configurar cookies"' in es


# ── security headers + CSP ──
async def test_csp_and_security_headers_on_pages_and_api(client):
    for url in ("/", "/dashboard.html", "/cookies.html", "/api/health", "/no-existe"):
        r = await client.get(url)
        h = r.headers
        csp = h["content-security-policy"]
        directives = dict(d.strip().split(" ", 1) for d in csp.split(";"))
        assert directives["default-src"] == "'self'" and directives["script-src"] == "'self'", url
        assert directives["frame-ancestors"] == "'none'" and directives["object-src"] == "'none'"
        assert "https://tile.openstreetmap.org" in directives["img-src"]
        assert "stripe.com" not in csp and "accounts.google.com" in directives["form-action"]
        assert "unsafe-eval" not in csp and "fonts.g" not in csp
        assert h["x-content-type-options"] == "nosniff" and h["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "camera=()" in h["permissions-policy"] and "geolocation=(self)" in h["permissions-policy"]


async def test_static_cache_headers(client):
    assert (await client.get("/js/auth.js")).headers["cache-control"] == "no-cache"
    assert "max-age" in (await client.get("/fonts/inter-latin.woff2")).headers["cache-control"]


async def test_csp_report_endpoint(client, caplog):
    body = {
        "csp-report": {
            "violated-directive": "img-src",
            "blocked-uri": "https://evil.example/x.png",
            "document-uri": "http://localhost:8000/",
        }
    }
    r = await client.post("/api/csp-report", json=body, headers={"Content-Type": "application/csp-report"})
    assert r.status_code == 204 and "evil.example" in caplog.text
    assert (await client.post("/api/csp-report", content=b"not json")).status_code == 204


async def test_google_popup_page_has_no_inline_script(client, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    r = await client.get("/api/auth/google/login")
    assert "<script>" not in r.text and '<script src="/js/oauth-popup.js">' in r.text
