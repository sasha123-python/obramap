"""Test setup: separate obramap_test DB, schema built from models, tables truncated per test."""
import os

os.environ.setdefault("DEBUG", "true")

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core import db as dbmod
from app.core.config import settings

dbmod.configure_engine(settings.TEST_DATABASE_URL, poolclass=NullPool)

from app.main import app  # noqa: E402


def image_bytes(fmt="PNG", size=(8, 8), exif=None) -> bytes:
    """A real, decodable image (uploads are re-encoded with Pillow, so header-only fakes are rejected)."""
    import io

    from PIL import Image
    buf = io.BytesIO()
    kw = {"exif": exif} if exif is not None else {}
    Image.new("RGB", size, (245, 166, 35)).save(buf, fmt, **kw)
    return buf.getvalue()


PNG = image_bytes()


@pytest.fixture(scope="session", autouse=True)
async def _schema():
    async with dbmod.engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        await conn.run_sync(dbmod.Base.metadata.drop_all)
        await conn.run_sync(dbmod.Base.metadata.create_all)
    yield


@pytest.fixture(autouse=True)
async def _clean():
    from app.core.security import ALL_LIMITERS
    from app.services.chat import hub
    from app.services.email import OUTBOX
    for lim in ALL_LIMITERS:
        lim.reset()
    OUTBOX.clear()
    hub.reset()  # ids restart every test: "online" state must not leak into the next one
    yield
    tables = [t.name for t in dbmod.Base.metadata.sorted_tables]
    if tables:
        async with dbmod.engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def db():
    async with dbmod.SessionLocal() as s:
        yield s


async def make_user(client, email="ana@test.es", role="client", password="Secret123", name="Ana"):
    """Registers a user; the returned client now carries the auth cookie."""
    r = await client.post("/api/auth/register",
                          json={"email": email, "password": password, "name": name, "role": role, "accept_terms": True})
    assert r.status_code == 201, r.text
    return r.json()


SAGRADA = (41.4036, 2.1744)
BARCELONETA = (41.3807, 2.1899)
BADALONA = (41.4500, 2.2474)  # ~9 km from Sagrada Família


def job_body(**kw):
    lat, lng = kw.pop("at", SAGRADA)
    body = {"title": "Reforma baño completo", "description": "Cambiar plato de ducha y azulejos",
            "category": "renovation", "budget_cents": 250000, "address": "Carrer de Mallorca 401",
            "district": "Eixample", "lat": lat, "lng": lng}
    body.update(kw)
    return body


async def make_job(client, **kw):
    r = await client.post("/api/jobs", json=job_body(**kw))
    assert r.status_code == 201, r.text
    return r.json()


def profile_body(**kw):
    lat, lng = kw.pop("at", SAGRADA)
    body = {"headline": "Fontanero con 15 años de experiencia", "bio": "Urgencias 24h.",
            "categories": ["plumbing"], "base_address": "Carrer de Provença 300", "district": "Eixample",
            "service_radius_km": 10, "hourly_rate_cents": 3500, "years_experience": 15, "lat": lat, "lng": lng}
    body.update(kw)
    return body


async def make_pro(client, email="pro@test.es", name="Jordi Pro", **kw):
    await make_user(client, email=email, role="contractor", name=name)
    r = await client.put("/api/contractors/me", json=profile_body(**kw))
    assert r.status_code == 200, r.text
    return r.json()


async def quote(client, job_id, price=200000, msg="Lo hago en una semana con material incluido"):
    r = await client.post(f"/api/jobs/{job_id}/quotes", json={"price_cents": price, "days": 7, "message": msg})
    assert r.status_code == 201, r.text
    return r.json()
