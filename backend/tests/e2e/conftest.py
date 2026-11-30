"""Payment E2E: a LIVE local server + `stripe listen` + Stripe test mode + headless Chromium.

Skipped unless E2E=1 (the default `pytest -q` never touches Stripe). How to run: see test_payments_e2e.py.
Uses the demo accounts from seed.py (cliente@demo.es, pro1@demo.es with a finished Stripe test onboarding).
Every test creates its own job → quote → accept, so the suite never depends on leftover dev data."""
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
# start the local server with ADMIN_EMAILS=<this> (env overrides .env); the account is created on first run
ADMIN_EMAIL = os.environ.get("E2E_ADMIN", "admin@demo.es")
ENABLED = os.environ.get("E2E") == "1"


def pytest_collection_modifyitems(config, items):
    skip = pytest.mark.skip(reason="E2E: needs a live server + stripe listen (set E2E=1)")
    for it in items:
        if "e2e" in it.keywords and not ENABLED:
            it.add_marker(skip)


def pytest_configure(config):
    config.addinivalue_line("markers", "e2e: live server + Stripe test mode (run with E2E=1 -m e2e)")


# The unit-test conftest truncates obramap_test around every test; E2E talks to the dev server instead.
@pytest.fixture(scope="session", autouse=True)
def _schema():
    yield


@pytest.fixture(autouse=True)
def _clean():
    yield


# ── safety + Stripe (read-only checks, plus expiring our own sessions) ──
@pytest.fixture(scope="session")
def stripe_client():
    if urlparse(BASE).hostname not in ("localhost", "127.0.0.1"):
        pytest.exit("E2E runs only against a local server (never production)")
    import stripe
    from app.core.config import settings
    key = settings.STRIPE_SECRET_KEY
    if not key.startswith("sk_test_"):
        pytest.exit("E2E needs a Stripe TEST key in .env")
    return stripe.StripeClient(key)


@pytest.fixture(scope="session")
def run_started():
    return int(time.time())


@pytest.fixture(scope="session")
def env_tag():
    os.environ.setdefault("PUBLIC_URL", BASE)
    from app.services.stripe_service import env_tag as tag
    return tag()


def _dev_sql(sql: str, **params) -> None:
    """Direct write to the dev DB the live server uses (only for states no button can reach)."""
    import asyncio

    from sqlalchemy import text

    from sqlalchemy.ext.asyncio import create_async_engine

    from app.core.config import settings

    async def run():
        # own engine on the server's DB: tests/conftest.py rebinds app.core.db to obramap_test
        engine = create_async_engine(settings.DATABASE_URL)
        async with engine.begin() as conn:
            res = await conn.execute(text(sql), params)
            assert res.rowcount <= 1, sql
        await engine.dispose()
    # Playwright's sync API keeps an event loop running in this thread → a fresh loop in a worker thread
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(1) as ex:
        ex.submit(asyncio.run, run()).result()


def mark_verified(email: str) -> None:
    """E2E accounts live on fake addresses; the server would mail the link to nowhere."""
    _dev_sql("UPDATE users SET email_verified_at = now() WHERE email = :e AND email_verified_at IS NULL", e=email)


def open_dispute_in_db(payment_id: int) -> None:
    _dev_sql("UPDATE payments SET dispute_opened_at = now(), dispute_reason = 'E2E: reclamación tras el pago', "
             "dispute_resolved_at = NULL, dispute_resolution = NULL WHERE id = :p", p=payment_id)


class Api:
    """One logged-in user talking to the live server (httpx, cookie auth)."""

    def __init__(self, email: str, register_as: str | None = None):
        self.http = httpx.Client(base_url=f"{BASE}/api", timeout=60, headers={"Origin": BASE})
        r = self.http.post("/auth/login", json={"email": email, "password": PWD})
        if r.status_code == 401 and register_as:
            reg = self.http.post("/auth/register", json={"email": email, "password": PWD, "name": "Admin E2E",
                                                         "role": register_as, "accept_terms": True})
            assert reg.status_code == 202, f"register {email}: {reg.status_code} {reg.text}"
            mark_verified(email)  # the confirmation mail goes to a fake address: confirm in the dev DB
            r = self.http.post("/auth/login", json={"email": email, "password": PWD})
        assert r.status_code == 200, f"login {email}: {r.status_code} {r.text}"
        self.me = r.json()
        if not self.me.get("email_verified"):
            mark_verified(email)
            self.me = self.get("/auth/me")

    def post(self, path, json=None, ok=(200, 201)):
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

    def payment(self, job_id):
        return next((p for p in self.get("/payments/mine") if p["job_id"] == job_id), None)

    def wait_payment(self, job_id, pred, timeout=60, what=""):
        """Poll until pred(payment) — statuses only change through the Stripe webhook."""
        end, p = time.time() + timeout, None
        while time.time() < end:
            p = self.payment(job_id)
            if p and pred(p):
                return p
            time.sleep(1.5)
        raise AssertionError(f"timeout waiting for {what or 'payment state'}: last={p}")

    def job(self, job_id):
        return next(j for j in self.get("/jobs/mine") if j["id"] == job_id)


@pytest.fixture(scope="session")
def client_api(stripe_client):
    return Api(CLIENT_EMAIL)


@pytest.fixture(scope="session")
def pro_api(stripe_client):
    a = Api(PRO_EMAIL)
    st = a.get("/payments/connect/status")
    if not st["ready"]:
        pytest.exit(f"{PRO_EMAIL} has no finished Stripe test onboarding (Mi panel → Activar cobros)")
    return a


@pytest.fixture(scope="session")
def admin_api(stripe_client):
    a = Api(ADMIN_EMAIL, register_as="client")
    r = a.http.get("/admin/disputes")
    if r.status_code != 200:
        pytest.exit(f"start the server with ADMIN_EMAILS={ADMIN_EMAIL} (got {r.status_code})")
    return a


@pytest.fixture
def deal(client_api, pro_api):
    """Factory: new job (client) → quote (pro1) → accepted. Returns dict(job_id, price, conv_id?)."""
    def make(price_cents=12300, chat=False, title="E2E pago"):
        job = client_api.post("/jobs", {
            "title": f"{title} {int(time.time() * 1000) % 10**8}", "description": "Prueba automática de pagos (E2E).",
            "category": "renovation", "budget_cents": price_cents, "address": "Carrer de Mallorca 401",
            "district": "Eixample", "lat": 41.4036, "lng": 2.1744})
        conv_id = None
        if chat:  # the conversation must exist before the status changes to get the system messages
            conv_id = pro_api.post("/conversations", {"job_id": job["id"]})["id"]
        q = pro_api.post(f"/jobs/{job['id']}/quotes", {"price_cents": price_cents, "days": 3,
                                                       "message": "Presupuesto de prueba E2E"})
        client_api.post(f"/quotes/{q['id']}/accept")
        return {"job_id": job["id"], "price": price_cents, "conv_id": conv_id}
    return make


# ── browser ──
def consent_cookie(categories="", version=None):
    """The banner's choice ("necessary only" by default) as the browser would store it."""
    from urllib.parse import quote
    from app.core.config import settings
    v = version or settings.COOKIE_POLICY_VERSION
    return {"name": "obramap_consent", "value": quote(f"v={v}&t={int(time.time())}&c={categories}"),
            "domain": urlparse(BASE).hostname, "path": "/"}


@pytest.fixture
def console_errors():
    return []


def _ctx(browser, api, errors, label, viewport=None):
    ctx = browser.new_context(locale="es-ES", viewport=viewport or {"width": 1280, "height": 900},
                              is_mobile=bool(viewport and viewport["width"] < 768), has_touch=bool(viewport))
    ctx.add_cookies(api.cookies_for_browser() + [consent_cookie()])  # the cookie banner would cover buttons

    def hook(page):
        # confirm("¿Confirmas…?") in payments.js and messages.js (dispute reason uses the #askOverlay modal)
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
    """The admin deciding disputes from a phone (375 px)."""
    ctx = _ctx(browser, admin_api, console_errors, "admin", viewport={"width": 375, "height": 812})
    yield ctx
    ctx.close()


@pytest.fixture
def pro_ctx(browser, pro_api, console_errors):
    ctx = _ctx(browser, pro_api, console_errors, "pro")
    yield ctx
    ctx.close()


def own_errors(errors):
    """Console errors from OUR pages (Stripe's hosted page logs its own noise: not our bug)."""
    return [e for e in errors if re.search(rf"\] {re.escape(BASE)}/", e)]


def md(obj) -> dict:
    """Stripe SDK 17 objects are not dicts."""
    m = getattr(obj, "metadata", None)
    return m.to_dict() if m else {}


def sessions_for(stripe_client, env_tag, payment_id, since):
    """Checkout Sessions of this payment created by THIS deployment (prod shares the test account)."""
    out = []
    for s in stripe_client.v1.checkout.sessions.list({"limit": 100, "created": {"gte": since - 300}}).auto_paging_iter():
        m = md(s)
        if m.get("env") == env_tag and m.get("payment_id") == str(payment_id):
            out.append(s)
    return out
