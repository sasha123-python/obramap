from datetime import datetime, timedelta, timezone

from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.main import app
from app.models.job import Job
from tests.conftest import BADALONA, BARCELONETA, SAGRADA, job_body, make_job, make_pro, make_user, quote


def new_client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_client_creates_job_contractor_cannot(client):
    await make_user(client, role="client")
    job = await make_job(client)
    assert job["status"] == "open" and job["budget_cents"] == 250000 and job["address"]
    async with new_client() as c2:
        await make_user(c2, email="pro@test.es", role="contractor")
        assert (await c2.post("/api/jobs", json=job_body())).status_code == 403


async def test_anonymous_cannot_create(client):
    assert (await client.post("/api/jobs", json=job_body())).status_code == 401


async def test_location_outside_barcelona_rejected(client):
    await make_user(client)
    assert (await client.post("/api/jobs", json=job_body(at=(40.4168, -3.7038)))).status_code == 422


async def test_public_view_hides_address_and_rounds_coords(client):
    await make_user(client)
    job = await make_job(client)
    async with new_client() as anon:
        pub = (await anon.get(f"/api/jobs/{job['id']}")).json()
        assert "address" not in pub and "contact_phone" not in pub
        assert pub["lat"] == round(SAGRADA[0], 3)
        lst = (await anon.get("/api/jobs")).json()
        assert len(lst) == 1 and "address" not in lst[0]


async def test_radius_search(client):
    await make_user(client)
    await make_job(client, title="Cerca de Sagrada", at=SAGRADA)
    await make_job(client, title="Barceloneta piso", at=BARCELONETA)
    await make_job(client, title="Badalona nave", at=BADALONA)
    r = await client.get("/api/jobs", params={"lat": SAGRADA[0], "lng": SAGRADA[1], "radius_km": 3})
    titles = [j["title"] for j in r.json()]
    assert titles == ["Cerca de Sagrada", "Barceloneta piso"]  # ordered by distance
    assert r.json()[0]["distance_km"] < 0.1
    r = await client.get("/api/jobs", params={"lat": SAGRADA[0], "lng": SAGRADA[1], "radius_km": 20})
    assert len(r.json()) == 3


async def test_filters_category_budget_text(client):
    await make_user(client)
    await make_job(client, category="plumbing", budget_cents=10000, title="Fuga en cocina")
    await make_job(client, category="painting", budget_cents=90000, title="Pintar salón")
    assert [j["title"] for j in (await client.get("/api/jobs?category=plumbing")).json()] == ["Fuga en cocina"]
    assert len((await client.get("/api/jobs?min_budget=50000")).json()) == 1
    assert len((await client.get("/api/jobs?q=salón")).json()) == 1


async def test_owner_update_and_delete_only(client):
    await make_user(client)
    job = await make_job(client)
    async with new_client() as other:
        await make_user(other, email="eve@test.es")
        assert (await other.patch(f"/api/jobs/{job['id']}", json={"title": "Hackeado!!"})).status_code == 403
        assert (await other.delete(f"/api/jobs/{job['id']}")).status_code == 403
    r = await client.patch(f"/api/jobs/{job['id']}", json={"budget_cents": 300000, "lat": 41.39, "lng": 2.16})
    assert r.status_code == 200 and r.json()["budget_cents"] == 300000 and r.json()["lat"] == 41.39
    assert (await client.delete(f"/api/jobs/{job['id']}")).status_code == 204
    assert (await client.get(f"/api/jobs/{job['id']}")).status_code == 404


async def test_auto_expire(client, db):
    await make_user(client)
    job = await make_job(client)
    await db.execute(
        update(Job).where(Job.id == job["id"]).values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    )
    await db.commit()
    assert (await client.get("/api/jobs")).json() == []
    assert (await client.get(f"/api/jobs/{job['id']}")).json()["status"] == "expired"
    assert len((await client.get("/api/jobs?status=expired")).json()) == 1
    assert (await client.patch(f"/api/jobs/{job['id']}", json={"title": "Otro título"})).status_code == 409


async def test_contact_only_for_contractor(client):
    await make_user(client, name="Ana López")
    job = await make_job(client, contact_phone="+34 611 222 333")
    async with new_client() as anon:
        assert (await anon.get(f"/api/jobs/{job['id']}/contact")).status_code == 401
    assert (await client.get(f"/api/jobs/{job['id']}/contact")).status_code == 403  # client role
    async with new_client() as np:  # contractor account without profile
        await make_user(np, email="np@test.es", role="contractor")
        assert (await np.get(f"/api/jobs/{job['id']}/contact")).status_code == 409
    async with new_client() as pro:
        await make_pro(pro, email="pro@test.es")
        r = await pro.get(f"/api/jobs/{job['id']}/contact")
        assert r.status_code == 200
        assert r.json() == {
            "name": "Ana López",
            "email": "ana@test.es",
            "phone": "+34 611 222 333",
            "address": "Carrer de Mallorca 401",
        }


async def test_contact_in_progress_only_for_hired_pro(client):
    await make_user(client)
    job = await make_job(client)
    hired, other = new_client(), new_client()
    await make_pro(hired, email="h@test.es")
    await make_pro(other, email="o@test.es")
    q = await quote(hired, job["id"])
    await client.post(f"/api/quotes/{q['id']}/accept")
    assert (await hired.get(f"/api/jobs/{job['id']}/contact")).status_code == 200
    assert (await other.get(f"/api/jobs/{job['id']}/contact")).status_code == 403
    await hired.aclose()
    await other.aclose()


async def test_patch_null_and_control_chars(client):
    await make_user(client)
    job = await make_job(client)
    assert (await client.patch(f"/api/jobs/{job['id']}", json={"title": None})).status_code == 422
    r = await client.patch(f"/api/jobs/{job['id']}", json={"title": "Pintar\r\nBcc: x@evil.com piso"})
    assert r.status_code == 200 and "\n" not in r.json()["title"] and "\r" not in r.json()["title"]


async def test_mine_lists_all_statuses(client):
    await make_user(client)
    await make_job(client)
    mine = (await client.get("/api/jobs/mine")).json()
    assert len(mine) == 1 and mine[0]["address"]


async def test_geocode_uses_cache(client, monkeypatch):
    from app.services import geo

    calls = []

    async def fake(q):
        calls.append(q)
        return [{"label": "Carrer de Mallorca, Barcelona", "lat": 41.4, "lng": 2.17, "district": "Eixample"}]

    monkeypatch.setattr(geo, "_fetch_nominatim", fake)
    a = await client.get("/api/geo/search", params={"q": "Carrer  de Mallorca"})
    b = await client.get("/api/geo/search", params={"q": "carrer de mallorca "})
    assert a.json() == b.json() and a.json()[0]["district"] == "Eixample"
    assert calls == ["carrer de mallorca"]  # second hit served from DB cache
