"""Security audit regressions: auth on every route, IDOR, lockout race, limits, validation, errors, headers."""

import asyncio
import re

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.main import app
from app.models.job import Job, JobStatus
from tests.conftest import make_job, make_pro, make_user

from tests.conftest import PNG, image_bytes  # noqa: E402


def new_client(**kw):
    return AsyncClient(transport=ASGITransport(app=app, **kw), base_url="http://test")


# ── 1. every /api route needs a session unless it is explicitly public ──
PUBLIC = {
    ("GET", "/api/health"),
    ("GET", "/api/config"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/register/poll"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("GET", "/api/auth/session"),
    ("GET", "/api/auth/google/login"),
    ("GET", "/api/auth/google/callback"),
    ("GET", "/api/jobs"),
    ("GET", "/api/jobs/{job_id}"),
    ("GET", "/api/geo/search"),
    ("GET", "/api/jobs/photos/{photo_id}"),
    ("GET", "/api/jobs/photos/{photo_id}/thumb"),
    ("GET", "/api/contractors"),
    ("GET", "/api/contractors/{user_id}"),
    ("GET", "/api/contractors/{contractor_id}/reviews"),
    ("POST", "/api/stripe/webhook"),
    ("POST", "/api/csp-report"),
    ("POST", "/api/consent"),  # cookie banner: anonymous visitors get 204 and nothing is stored
    ("POST", "/api/auth/verify-email"),  # the one-time token is the credential (opened on any device)
    ("POST", "/api/auth/verify-email/resend"),  # anonymous only with an expired token, else 401
    ("POST", "/api/auth/password-reset/request"),  # neutral 202 for any email
    ("POST", "/api/auth/password-reset/confirm"),  # the one-time reset token is the credential
}


def _flat(routes):
    """FastAPI ≥0.16x keeps included routers lazily (_IncludedRouter); walk them to the real routes."""
    for r in routes:
        if hasattr(r, "effective_candidates"):
            yield from _flat(r.effective_candidates())
        else:
            yield r


def _api_routes():
    for r in _flat(app.routes):
        path, methods = getattr(r, "path", None), getattr(r, "methods", None)
        if path and methods and path.startswith("/api/") and not path.startswith(("/api/docs", "/api/openapi")):
            for m in sorted(methods - {"HEAD", "OPTIONS"}):
                yield m, path


async def test_every_private_route_requires_auth(client):
    routes = list(_api_routes())
    assert len(routes) > 40  # the enumeration really sees the app
    unexpected = []
    for method, path in routes:
        if (method, path) in PUBLIC:
            continue
        url = re.sub(r"\{[^}]+\}", "1", path)
        r = await client.request(method, url, json={} if method in ("POST", "PUT", "PATCH") else None)
        if r.status_code != 401:
            unexpected.append((method, path, r.status_code))
    assert not unexpected, unexpected  # (the /api/ws cookie + Origin check is in test_messages)


# ── IDOR: another user's job, review, templates, replies ──
async def test_job_idor(client):
    await make_user(client)
    job = await make_job(client)
    async with new_client() as eve:
        await make_user(eve, email="eve@test.es", name="Eve")
        assert (await eve.patch(f"/api/jobs/{job['id']}", json={"title": "Hackeado por Eve"})).status_code == 403
        assert (await eve.delete(f"/api/jobs/{job['id']}")).status_code == 403
        assert (await eve.post(f"/api/jobs/{job['id']}/review", json={"rating": 1})).status_code == 403
        # a client is not a contractor: no contacts
        assert (await eve.get(f"/api/jobs/{job['id']}/contact")).status_code == 403
        pub = (await eve.get(f"/api/jobs/{job['id']}")).json()
        assert "address" not in pub and "contact_phone" not in pub
    assert (await client.get(f"/api/jobs/{job['id']}")).json()["address"]


async def test_chat_tools_idor(client):
    await make_pro(client)
    rid = (await client.post("/api/chat/replies", json={"text": "Hola, ¿qué tal?"})).json()["id"]
    tid = (
        await client.post(
            "/api/chat/offer-templates",
            json={"title": "Baño", "price_cents": 100000, "days": 5, "message": "Incluye material y limpieza"},
        )
    ).json()["id"]
    async with new_client() as eve:
        await make_pro(eve, email="eve@test.es", name="Eve Pro")
        assert (await eve.delete(f"/api/chat/replies/{rid}")).status_code == 404
        assert (await eve.delete(f"/api/chat/offer-templates/{tid}")).status_code == 404
        assert (await eve.get("/api/chat/replies")).json()["items"] == []
        assert (await eve.get("/api/chat/offer-templates")).json() == []


# ── 2. lockout cannot be raced past 5 attempts ──
async def test_lockout_counter_is_atomic_under_concurrency(client):
    await make_user(client)
    async with new_client() as c2:
        bad = [c2.post("/api/auth/login", json={"email": "ana@test.es", "password": f"wrong{i}"}) for i in range(6)]
        codes = [r.status_code for r in await asyncio.gather(*bad)]
        assert set(codes) == {401}
        r = await c2.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
        assert r.status_code == 401, (codes, r.status_code)  # locked, without leaking existence via 423


async def test_photo_uploads_rate_limited_per_account(client):
    await make_pro(client)
    for _ in range(30):
        r = await client.post("/api/contractors/me/photos", files={"file": ("a.png", PNG, "image/png")})
        assert r.status_code == 201, r.text
        name = r.json()["photos"][-1].rsplit("/", 1)[-1]
        assert (await client.delete(f"/api/contractors/me/photos/{name}")).status_code == 200
    r = await client.post("/api/contractors/me/photos", files={"file": ("a.png", PNG, "image/png")})
    assert r.status_code == 429


# ── 3. validation ──
async def test_text_fields_drop_control_chars(client):
    p = await make_pro(client, name="Jordi\x00 Pro", headline="Fonta\x07nero", bio="Línea 1\nLínea\x1b 2")
    assert p["headline"] == "Fontanero" and p["bio"] == "Línea 1\nLínea 2"
    assert (await client.get("/api/auth/me")).json()["name"] == "Jordi Pro"


async def test_job_search_wildcards_are_literal(client):
    await make_user(client)
    await make_job(client)
    assert (await client.get("/api/jobs", params={"q": "%"})).json() == []
    assert (await client.get("/api/jobs", params={"q": "_"})).json() == []
    assert len((await client.get("/api/jobs", params={"q": "baño"})).json()) == 1


async def test_review_without_accepted_quote_is_409_not_500(client, db):
    await make_user(client)
    job = await make_job(client)
    await db.execute(update(Job).where(Job.id == job["id"]).values(status=JobStatus.completed))
    await db.commit()
    r = await client.post(f"/api/jobs/{job['id']}/review", json={"rating": 5, "comment": "ok"})
    assert r.status_code == 409


def test_info_answer_budget_bounded():
    from pydantic import ValidationError
    from app.schemas.conversation import InfoAnswerIn

    with pytest.raises(ValidationError):
        InfoAnswerIn(budget_cents=10**12)


async def test_email_is_normalized(client):
    u = await make_user(client, email="  Ana.Lopez@Test.ES ")
    assert u["email"] == "ana.lopez@test.es"
    async with new_client() as c2:
        r = await c2.post("/api/auth/login", json={"email": "ANA.LOPEZ@test.es", "password": "Secret123"})
        assert r.status_code == 200


# ── 6. errors: no stack traces / SQL, no echo of the submitted values ──
async def test_api_500_is_generic_json(client, monkeypatch):
    from app.api import contractors

    async def boom(*a, **k):
        raise RuntimeError("SELECT password_hash FROM users")

    monkeypatch.setattr(contractors.chat, "response_stats", boom)
    async with new_client(raise_app_exceptions=False) as c:
        r = await c.get("/api/contractors")
    assert r.status_code == 500
    assert isinstance(r.json()["detail"], str)  # generic JSON message for the frontend toast
    assert "SELECT" not in r.text and "Traceback" not in r.text


async def test_validation_error_does_not_echo_input(client):
    secret = "MySecretPassw0rd" * 10  # > 128 chars → 422
    r = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": secret})
    assert r.status_code == 422
    assert "MySecretPassw0rd" not in r.text
    assert r.json()["detail"][0]["msg"]  # the frontend still gets field + message


# ── 7. headers, cookie flags, JWT config ──
async def test_security_headers(client):
    r = await client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


async def test_auth_cookie_flags(client):
    await client.post(
        "/api/auth/register", json={"email": "c@test.es", "password": "Secret123", "name": "Cc", "accept_terms": True}
    )
    r = await client.post("/api/auth/login", json={"email": "c@test.es", "password": "Secret123"})
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=lax" in sc and "path=/" in sc


def test_https_public_url_forces_secure_cookie():
    from app.core.config import Settings

    s = Settings(
        _env_file=None,
        DEBUG=False,
        JWT_SECRET="x" * 40,
        BAN_HASH_SECRET="y" * 40,
        PUBLIC_URL="https://obramap.example",
        COOKIE_SECURE=False,
    )
    assert s.COOKIE_SECURE is True


@pytest.mark.parametrize("alg", ["none", "RS256", "ES256"])
def test_jwt_algorithm_pinned_to_hmac(alg):
    from pydantic import ValidationError
    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(_env_file=None, DEBUG=True, JWT_ALGORITHM=alg)


async def test_expired_and_unsigned_jwt_rejected(client):
    import jwt as pyjwt
    from datetime import datetime, timedelta, timezone
    from app.core.config import settings

    u = await make_user(client)
    async with new_client() as c:
        old = pyjwt.encode(
            {"sub": str(u["id"]), "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
            settings.JWT_SECRET,
            algorithm="HS256",
        )
        c.cookies.set(settings.COOKIE_NAME, old)
        assert (await c.get("/api/auth/me")).status_code == 401
        unsigned = pyjwt.encode(
            {"sub": str(u["id"]), "exp": datetime.now(timezone.utc) + timedelta(hours=1)}, None, algorithm="none"
        )
        c.cookies.set(settings.COOKIE_NAME, unsigned)
        assert (await c.get("/api/auth/me")).status_code == 401


# ── uploads are re-encoded (Pillow): no EXIF/GPS, no hidden payload after a valid header ──
def _exif_with_gps() -> bytes:
    from PIL import Image

    ex = Image.Exif()
    ex[0x8825] = {1: "N", 2: (41.0, 23.0, 0.0), 3: "E", 4: (2.0, 10.0, 0.0)}  # GPS IFD: Barcelona
    ex[0x010F] = "MiMovil"  # camera make
    return ex.tobytes()


async def test_uploaded_photo_loses_exif_gps(client):
    import io

    from PIL import Image

    await make_pro(client)
    jpg = image_bytes("JPEG", exif=_exif_with_gps())
    assert Image.open(io.BytesIO(jpg)).getexif().get(0x010F) == "MiMovil"  # the fixture really has EXIF
    r = await client.post("/api/contractors/me/photos", files={"file": ("a.jpg", jpg, "image/jpeg")})
    assert r.status_code == 201, r.text
    stored = (await client.get(r.json()["photos"][-1])).content
    img = Image.open(io.BytesIO(stored))
    assert img.format == "JPEG" and not img.getexif() and b"MiMovil" not in stored


async def test_fake_or_polyglot_image_rejected(client):
    await make_pro(client)
    fake = b"\x89PNG\r\n\x1a\n" + b"\0" * 64  # right magic bytes, not an image
    polyglot = b"\xff\xd8\xff\xe0<html><script>alert(1)</script>"  # JPEG header + HTML
    for name, data in (("a.png", fake), ("b.jpg", polyglot)):
        r = await client.post("/api/contractors/me/photos", files={"file": (name, data, "image/png")})
        assert r.status_code == 415, (name, r.text)


async def test_huge_dimensions_rejected(client):
    """Decompression bomb guard: a tiny file that decodes to an enormous bitmap."""
    await make_pro(client)
    big = image_bytes("PNG", size=(10000, 9000))  # 90 MP, compresses to a few hundred KB
    r = await client.post("/api/contractors/me/photos", files={"file": ("big.png", big, "image/png")})
    assert r.status_code == 415
