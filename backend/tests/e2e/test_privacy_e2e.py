"""Privacy E2E in Chromium against the LOCAL server (no Stripe needed): cookie banner at 375 px, no third-party
requests before consent, consent cookie + DB log, CSP without violations on every page, logout revokes the
token. Run: see README → «E2E оплати» (same command; these tests also run with -k privacy)."""

import json
import re
from urllib.parse import unquote, urlparse

import httpx
import pytest

from tests.e2e.conftest import BASE, CLIENT_EMAIL, PWD, consent_cookie

pytestmark = pytest.mark.e2e
HOST = urlparse(BASE).hostname
PAGES = [
    "/",
    "/contractor.html?id=2",
    "/dashboard.html",
    "/messages.html",
    "/cookies.html",
    "/privacidad.html",
    "/terminos.html",
    "/aviso-legal.html",
    "/restablecer.html",
    "/no-existe",
]
ALLOWED_THIRD_PARTY = {"tile.openstreetmap.org"}  # map tiles: described in cookies.html, no cookies
CSP_PROBE = (
    "window.__csp = []; document.addEventListener('securitypolicyviolation', e => window.__csp.push("
    "e.violatedDirective + ' ' + e.blockedURI));"
)


def login_cookie():
    with httpx.Client(base_url=f"{BASE}/api", headers={"Origin": BASE}) as h:
        r = h.post("/auth/login", json={"email": CLIENT_EMAIL, "password": PWD})
        assert r.status_code == 200, r.text
        return {"name": "obramap_session", "value": h.cookies["obramap_session"], "domain": HOST, "path": "/"}


@pytest.fixture
def phone(browser):
    ctx = browser.new_context(locale="es-ES", viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True)
    ctx.add_init_script(CSP_PROBE)
    yield ctx
    ctx.close()


def consent_of(ctx):
    c = next((c for c in ctx.cookies() if c["name"] == "obramap_consent"), None)
    return dict(p.split("=", 1) for p in unquote(c["value"]).split("&")) if c else None


def test_privacy_banner_reject_accept_configure_375px(phone):
    pg = phone.new_page()
    pg.goto(BASE + "/")
    banner = pg.locator("#cookieBanner")
    banner.wait_for()
    btns = banner.locator("button")
    assert btns.all_inner_texts() == ["Rechazar todo", "Configurar", "Aceptar todo"]
    # «Rechazar todo» as visible as «Aceptar todo»: same class, same size
    rej, acc = banner.locator("[data-consent=reject]"), banner.locator("[data-consent=accept]")
    assert rej.get_attribute("class") == acc.get_attribute("class")
    assert rej.bounding_box()["height"] == acc.bounding_box()["height"]
    assert pg.evaluate("document.documentElement.scrollWidth") <= 375
    assert banner.bounding_box()["x"] >= 0 and banner.bounding_box()["x"] + banner.bounding_box()["width"] <= 375

    rej.click()
    assert banner.count() == 0 and consent_of(phone)["c"] == ""
    pg.reload()
    pg.wait_for_timeout(500)
    assert pg.locator("#cookieBanner").count() == 0

    # footer «Configurar cookies»: optional categories off, necessary locked
    pg.locator("[data-site-footer] [data-consent=settings]").first.click()
    ov = pg.locator("#cookieOverlay.open")
    ov.wait_for()
    assert ov.locator("[name=necessary]").is_checked() and ov.locator("[name=necessary]").is_disabled()
    for k in ("preferences", "analytics", "marketing"):
        assert not ov.locator(f"[name={k}]").is_checked()
    ov.locator("[name=analytics]").check()
    ov.locator("button[type=submit]").click()
    assert consent_of(phone)["c"] == "analytics"
    # withdrawing deletes non-necessary cookies
    pg.evaluate("document.cookie = '_ga=GA1.1.123; path=/'")
    pg.locator("[data-site-footer] [data-consent=settings]").first.click()
    pg.locator("#cookieOverlay [data-consent=reject]").click()
    names = {c["name"] for c in phone.cookies()}
    assert "_ga" not in names and consent_of(phone)["c"] == ""
    assert consent_of(phone)["v"] and int(consent_of(phone)["t"]) > 0
    exp = next(c for c in phone.cookies() if c["name"] == "obramap_consent")["expires"]
    import time

    assert 360 * 86400 < exp - time.time() <= 366 * 86400  # 12 months
    pg.locator("[data-site-footer] [data-consent=settings]").first.click()
    pg.locator("#cookieOverlay [data-consent=accept]").click()
    assert consent_of(phone)["c"] == "preferences.analytics.marketing"


def test_privacy_new_policy_version_shows_banner_again(phone):
    phone.add_cookies([consent_cookie("analytics", version="2000-01-01")])
    pg = phone.new_page()
    pg.goto(BASE + "/cookies.html")
    pg.locator("#cookieBanner").wait_for()


def test_privacy_no_third_party_requests_before_consent(phone):
    seen = set()
    phone.on("request", lambda r: seen.add(urlparse(r.url).hostname))
    pg = phone.new_page()
    for path in PAGES:
        pg.goto(BASE + path)
        pg.wait_for_timeout(800)
    assert pg.locator("#cookieBanner").count() == 1  # still no choice made
    assert seen - {HOST} <= ALLOWED_THIRD_PARTY, seen - {HOST}
    assert not any(c["name"] != "obramap_consent" for c in phone.cookies())  # nothing set before a choice


def test_privacy_csp_clean_on_every_page_logged_in(browser):
    ctx = browser.new_context(locale="es-ES", viewport={"width": 1280, "height": 900})
    ctx.add_init_script(CSP_PROBE)
    ctx.add_cookies([login_cookie(), consent_cookie()])
    errors = []
    ctx.on("page", lambda p: p.on("console", lambda m: m.type == "error" and errors.append(f"{p.url}: {m.text}")))
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(f"{pg.url}: {e}"))
    for path in PAGES:
        resp = pg.goto(BASE + path)
        assert "content-security-policy" in resp.headers, path
        pg.wait_for_timeout(1200)
        assert pg.evaluate("window.__csp") == [], (path, pg.evaluate("window.__csp"))
    # interactive bits: auth/cookie modals, map markers
    pg.goto(BASE + "/")
    pg.locator("[data-site-footer] [data-consent=settings]").first.click()
    pg.wait_for_timeout(300)
    assert pg.evaluate("window.__csp") == []
    real = [e for e in errors if "Content Security Policy" in e or "Refused" in e]
    assert real == [], real
    ctx.close()


def test_privacy_consent_logged_for_logged_in_user(browser):
    ctx = browser.new_context(locale="es-ES")
    ctx.add_cookies([login_cookie()])
    pg = ctx.new_page()
    pg.goto(BASE + "/dashboard.html")
    pg.locator("#cookieBanner [data-consent=accept]").click()
    pg.wait_for_timeout(500)
    sess = next(c for c in ctx.cookies() if c["name"] == "obramap_session")["value"]
    r = httpx.get(f"{BASE}/api/account/export", cookies={"obramap_session": sess})
    assert r.status_code == 200
    last = json.loads(r.text)["consentimientos_cookies"][-1]
    assert sorted(last["categorias"]) == ["analytics", "marketing", "preferences"]
    assert re.fullmatch(r"\d+\.\d+\.\d+\.0|[0-9a-f:]+", last["ip"])  # IPv4 without the last octet
    ctx.close()


def test_privacy_logout_in_browser_revokes_old_token(browser):
    ctx = browser.new_context(locale="es-ES")
    cookie = login_cookie()
    ctx.add_cookies([cookie, consent_cookie()])
    pg = ctx.new_page()
    pg.goto(BASE + "/dashboard.html")
    pg.locator("[data-act=logout]").click()
    pg.wait_for_timeout(800)
    r = httpx.get(f"{BASE}/api/auth/me", cookies={"obramap_session": cookie["value"]})
    assert r.status_code == 401
    ctx.close()


def test_auth_login_and_password_reset_ui(browser):
    """Login modal + «¿Olvidaste tu contraseña?» + restablecer.html work in Chromium without CSP/JS errors."""
    ctx = browser.new_context(locale="es-ES", viewport={"width": 1280, "height": 900})
    ctx.add_init_script(CSP_PROBE)
    ctx.add_cookies([consent_cookie()])
    errors = []
    ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))
    pg = ctx.new_page()
    pg.goto(BASE + "/")
    pg.locator('[data-act="login"]').click()
    pg.locator("#authOverlay.open").wait_for()
    # forgot password flow
    pg.locator('#tLogin [data-tab="forgot"]').click()
    pg.locator("#tForgot.active").wait_for()
    pg.fill("#fEmail", "ghost-e2e@test.es")
    pg.locator('#tForgot button[type="submit"]').click()
    pg.locator("#toast.show").wait_for()
    assert "enlace" in pg.locator("#toast").inner_text().lower()
    # real login
    pg.fill("#lEmail", CLIENT_EMAIL)
    pg.fill("#lPass", PWD)
    pg.locator('#tLogin button[type="submit"]').click()
    pg.locator('[data-act="logout"]').wait_for()
    # restablecer.html strips ?token=... from the URL immediately
    pg.goto(BASE + "/restablecer.html?token=fake-e2e-token-1234567890")
    pg.locator("#resetForm").wait_for()
    assert "token=" not in pg.url
    assert pg.evaluate("window.__csp") == [] and errors == []
    ctx.close()


def test_verify_email_link_signs_in_automatically(browser):
    """Opening /verificar.html?token=… in a logged-out browser confirms the email and signs the user in at once."""
    import hashlib
    import secrets
    import time
    from tests.e2e.conftest import _dev_sql

    email = f"verify-e2e-{int(time.time() * 1000)}@test.es"
    reg = httpx.post(
        f"{BASE}/api/auth/register",
        headers={"Origin": BASE},
        json={
            "email": email,
            "password": PWD,
            "name": "Verify E2E",
            "role": "client",
            "accept_terms": True,
        },
    )
    assert reg.status_code == 202, reg.text
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    _dev_sql(
        "UPDATE email_tokens SET token_hash = :h WHERE user_id = (SELECT id FROM users WHERE email = :e) AND purpose = 'verify'",
        h=token_hash,
        e=email,
    )

    ctx = browser.new_context(locale="es-ES", viewport={"width": 1280, "height": 900})
    ctx.add_init_script(CSP_PROBE)
    ctx.add_cookies([consent_cookie()])
    errors = []
    ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))
    pg = ctx.new_page()
    pg.goto(f"{BASE}/verificar.html?token={raw_token}")
    pg.locator("#verifyBox h1").wait_for()
    assert "token=" not in pg.url
    assert "confirmado" in pg.locator("#verifyBox h1").inner_text().lower()
    pg.locator('[data-act="logout"]').wait_for()
    assert "Verify E2E" in pg.locator("#topbarActions .uname").inner_text()
    pg.locator('#verifyBox a[href="./"]').click()
    pg.locator('[data-act="logout"]').wait_for()
    assert pg.locator('[data-act="login"]').count() == 0
    assert pg.evaluate("window.__csp") == [] and errors == []
    ctx.close()


def test_cross_device_phone_confirm_signs_in_pc_tab(browser):
    """Register on PC tab → confirm email on separate Phone tab → PC tab auto-logs in without typing credentials."""
    import hashlib
    import secrets
    import time
    from tests.e2e.conftest import _dev_sql

    email = f"pc-phone-{int(time.time() * 1000)}@test.es"
    pc_ctx = browser.new_context(locale="es-ES", viewport={"width": 1280, "height": 900})
    pc_ctx.add_init_script(CSP_PROBE)
    pc_ctx.add_cookies([consent_cookie()])
    errors = []
    pc_ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))
    pc = pc_ctx.new_page()
    pc.goto(BASE + "/")
    pc.locator('[data-act="login"]').click()
    pc.locator("#authOverlay.open").wait_for()
    pc.locator('#authOverlay [data-tab="register"]').click()
    pc.fill("#rName", "PC Phone User")
    pc.fill("#rEmail", email)
    pc.fill("#rPass", PWD)
    pc.locator("#rTerms").check()
    pc.locator('#tReg button[type="submit"]').click()
    pc.locator("#tVerifyWait.active").wait_for()

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    _dev_sql(
        "UPDATE email_tokens SET token_hash = :h WHERE user_id = (SELECT id FROM users WHERE email = :e) AND purpose = 'verify'",
        h=token_hash,
        e=email,
    )

    # Separate phone browser confirms the emailed link
    phone_ctx = browser.new_context(
        locale="es-ES", viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True
    )
    phone_ctx.add_cookies([consent_cookie()])
    phone = phone_ctx.new_page()
    phone.goto(f"{BASE}/verificar.html?token={raw_token}")
    phone.locator("#verifyBox h1").wait_for()
    phone.locator('[data-act="logout"]').wait_for()

    # PC tab automatically closes the modal and signs in within a few seconds
    pc.locator('[data-act="logout"]').wait_for(timeout=10000)
    assert "PC Phone User" in pc.locator("#topbarActions .uname").inner_text()
    assert pc.locator("#authOverlay.open").count() == 0
    assert pc.evaluate("window.__csp") == [] and errors == []
    phone_ctx.close()
    pc_ctx.close()
