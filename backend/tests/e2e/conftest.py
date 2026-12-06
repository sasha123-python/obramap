"""Browser E2E against a LIVE local server (headless Chromium, no Stripe).

Skipped unless E2E=1 (the default `pytest -q` skips E2E).
Uses demo accounts from seed.py (cliente@demo.es, pro1@demo.es, admin@demo.es)."""

import os
import re
import time
from urllib.parse import urlparse

import httpx
import pytest

BASE = os.environ.get("E2E_BASE_URL", "http://localhost:8000").rstrip("/")
PWD = os.environ.get("E2E_PASSWORD", "Demo1234")
CLIENT_EMAIL = os.environ.get("E2E_CLIENT", "cliente@demo.es")
PRO_EMAIL = os.environ.get("E2E_PRO", "pro1@demo.es")
ADMIN_EMAIL = os.environ.get("E2E_ADMIN", "admin@demo.es")
ENABLED = os.environ.get("E2E") == "1"


def pytest_collection_modifyitems(config, items):
    skip = pytest.mark.skip(reason="E2E: needs a live local server (set E2E=1)")
    for it in items:
        if "e2e" in it.keywords and not ENABLED:
            it.add_marker(skip)


def pytest_configure(config):
    config.addinivalue_line("markers", "e2e: live local server browser test (run with E2E=1 -m e2e)")


@pytest.fixture(scope="session", autouse=True)
def _schema():
    yield


@pytest.fixture(autouse=True)
def _clean():
    yield


@pytest.fixture(scope="session")
def local_only():
    if urlparse(BASE).hostname not in ("localhost", "127.0.0.1"):
        pytest.exit("E2E runs only against a local server (never production)")


def _dev_sql(sql: str, **params) -> None:
    """Direct write to the dev DB the live server uses."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.core.config import settings

    async def run():
        engine = create_async_engine(settings.DATABASE_URL)
        async with engine.begin() as conn:
            res = await conn.execute(text(sql), params)
            assert res.rowcount <= 1, sql
        await engine.dispose()

    with ThreadPoolExecutor(1) as ex:
        ex.submit(asyncio.run, run()).result()


def mark_verified(email: str) -> None:
    _dev_sql("UPDATE users SET email_verified_at = now() WHERE email = :e AND email_verified_at IS NULL", e=email)


class Api:
    """One logged-in user talking to the live server (httpx, cookie auth)."""

    def __init__(self, email: str, register_as: str | None = None, name: str = "Usuario E2E"):
        self.http = httpx.Client(base_url=f"{BASE}/api", timeout=60, headers={"Origin": BASE})
        r = self.http.post("/auth/login", json={"email": email, "password": PWD})
        if r.status_code == 401 and register_as:
            reg = self.http.post(
                "/auth/register",
                json={"email": email, "password": PWD, "name": name, "role": register_as, "accept_terms": True},
            )
            assert reg.status_code == 202, f"register {email}: {reg.status_code} {reg.text}"
            mark_verified(email)
            r = self.http.post("/auth/login", json={"email": email, "password": PWD})
        assert r.status_code == 200, f"login {email}: {r.status_code} {r.text}"
        self.me = r.json()
        if not self.me.get("email_verified"):
            mark_verified(email)
            self.me = self.get("/auth/me")

    def post(self, path, json=None, ok=(200, 201, 204)):
        r = self.http.post(path, json=json)
        assert r.status_code in ok, f"POST {path}: {r.status_code} {r.text}"
        return r.json() if r.content else None

    def get(self, path):
        r = self.http.get(path)
        assert r.status_code == 200, f"GET {path}: {r.status_code} {r.text}"
        return r.json()

    def cookies_for_browser(self):
        host = urlparse(BASE).hostname
        return [{"name": c.name, "value": c.value, "domain": host, "path": "/"} for c in self.http.cookies.jar]

    def job(self, job_id):
        return next(j for j in self.get("/jobs/mine") if j["id"] == job_id)


@pytest.fixture(scope="session")
def client_api(local_only):
    return Api(CLIENT_EMAIL)


@pytest.fixture(scope="session")
def pro_api(local_only):
    return Api(PRO_EMAIL)


@pytest.fixture(scope="session")
def admin_api(local_only):
    a = Api(ADMIN_EMAIL, register_as="client", name="Admin E2E")
    r = a.http.get("/admin/reports")
    if r.status_code != 200:
        pytest.exit(f"start the server with ADMIN_EMAILS={ADMIN_EMAIL} (got {r.status_code})")
    return a


@pytest.fixture
def deal(client_api, pro_api):
    """Factory: new job (client) → optional chat → quote (pro1) → accepted."""

    def make(price_cents=12300, chat=False, title="E2E obra"):
        job = client_api.post(
            "/jobs",
            {
                "title": f"{title} {int(time.time() * 1000) % 10**8}",
                "description": "Prueba automática E2E.",
                "category": "renovation",
                "budget_cents": price_cents,
                "address": "Carrer de Mallorca 401",
                "district": "Eixample",
                "lat": 41.4036,
                "lng": 2.1744,
            },
        )
        conv_id = None
        if chat:
            conv_id = pro_api.post("/conversations", {"job_id": job["id"]})["id"]
        q = pro_api.post(
            f"/jobs/{job['id']}/quotes", {"price_cents": price_cents, "days": 3, "message": "Presupuesto de prueba E2E"}
        )
        client_api.post(f"/quotes/{q['id']}/accept")
        return {"job_id": job["id"], "price": price_cents, "conv_id": conv_id}

    return make


# ── browser ──
def consent_cookie(categories="", version=None):
    from urllib.parse import quote
    from app.core.config import settings

    v = version or settings.COOKIE_POLICY_VERSION
    return {
        "name": "obramap_consent",
        "value": quote(f"v={v}&t={int(time.time())}&c={categories}"),
        "domain": urlparse(BASE).hostname,
        "path": "/",
    }


@pytest.fixture
def console_errors():
    return []


def _ctx(browser, api, errors, label, viewport=None):
    ctx = browser.new_context(
        locale="es-ES",
        viewport=viewport or {"width": 1280, "height": 900},
        is_mobile=bool(viewport and viewport["width"] < 768),
        has_touch=bool(viewport),
    )
    ctx.add_cookies(api.cookies_for_browser() + [consent_cookie()])

    def hook(page):
        page.on("dialog", lambda d: d.accept())
        page.on("console", lambda m: m.type == "error" and errors.append(f"[{label}] {page.url}: {m.text}"))
        page.on("pageerror", lambda e: errors.append(f"[{label}] {page.url}: {e}"))

    ctx.on("page", hook)
    return ctx


@pytest.fixture
def client_ctx(browser, client_api, console_errors):
    ctx = _ctx(browser, client_api, console_errors, "client")
    yield ctx
    ctx.close()


@pytest.fixture
def admin_phone_ctx(browser, admin_api, console_errors):
    """The admin moderating reports from a phone (375 px)."""
    ctx = _ctx(browser, admin_api, console_errors, "admin", viewport={"width": 375, "height": 812})
    ctx.add_init_script(f"localStorage.setItem('obramap_tour_done:{admin_api.me['id']}:admin', '1');")
    yield ctx
    ctx.close()


@pytest.fixture
def pro_ctx(browser, pro_api, console_errors):
    ctx = _ctx(browser, pro_api, console_errors, "pro")
    yield ctx
    ctx.close()


def own_errors(errors):
    return [e for e in errors if re.search(rf"\] {re.escape(BASE)}/", e)]
