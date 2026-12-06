"""Block 4 tests: favorites (stars), IDOR protection, role enforcement, banned/deleted filtering."""

from app.core.config import settings
from tests.conftest import SAGRADA, make_job, make_user


def _prof_body():
    return {
        "headline": "Electricista",
        "bio": "Rápido y limpio",
        "categories": ["electrical"],
        "base_address": "Carrer de Mallorca 401",
        "district": "Eixample",
        "lat": SAGRADA[0],
        "lng": SAGRADA[1],
        "service_radius_km": 10,
    }


async def test_favorites_client_contractor_idor_and_ban_delete(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", ["admin@test.es"])

    # Anonymous cannot access favorites
    assert (await client.get("/api/favorites")).status_code == 401
    assert (await client.post("/api/favorites", json={"target_type": "job", "target_id": 1})).status_code == 401

    # Setup contractor + client1 + client2
    pro = await make_user(client, "pro_fav@test.es", role="contractor", name="Pro Fav")
    assert (await client.put("/api/contractors/me", json=_prof_body())).status_code == 200

    c1 = await make_user(client, "c1_fav@test.es", role="client", name="Client 1")
    job = await make_job(client, title="Instalar enchufes en Gracia")

    # Client1 can star contractor, cannot star job
    assert (await client.post("/api/favorites", json={"target_type": "job", "target_id": job["id"]})).status_code == 403
    add = await client.post("/api/favorites", json={"target_type": "contractor", "target_id": pro["id"]})
    assert add.status_code == 201
    favs = (await client.get("/api/favorites")).json()
    assert [x["id"] for x in favs["contractors"]] == [pro["id"]]
    assert (await client.get("/api/favorites/ids")).json()["contractor"] == [pro["id"]]

    # IDOR: Client2 does not see Client1's favorites and deleting does not affect Client1
    await make_user(client, "c2_fav@test.es", role="client", name="Client 2")
    assert (await client.get("/api/favorites")).json()["contractors"] == []
    assert (await client.delete(f"/api/favorites/contractor/{pro['id']}")).status_code == 204

    # Client1 still has their favorite
    await client.post("/api/auth/login", json={"email": "c1_fav@test.es", "password": "Secret123"})
    assert [x["id"] for x in (await client.get("/api/favorites")).json()["contractors"]] == [pro["id"]]

    # Contractor can star job, cannot star contractor
    await client.post("/api/auth/login", json={"email": "pro_fav@test.es", "password": "Secret123"})
    assert (
        await client.post("/api/favorites", json={"target_type": "contractor", "target_id": pro["id"]})
    ).status_code == 403
    assert (await client.post("/api/favorites", json={"target_type": "job", "target_id": job["id"]})).status_code == 201
    assert [x["id"] for x in (await client.get("/api/favorites")).json()["jobs"]] == [job["id"]]

    # Deleted job disappears from contractor's favorites
    await client.post("/api/auth/login", json={"email": "c1_fav@test.es", "password": "Secret123"})
    assert (await client.delete(f"/api/jobs/{job['id']}")).status_code == 204
    await client.post("/api/auth/login", json={"email": "pro_fav@test.es", "password": "Secret123"})
    assert (await client.get("/api/favorites")).json()["jobs"] == []

    # Banned contractor disappears from client1's favorites
    await make_user(client, "admin@test.es", role="client", name="Admin")
    ban = await client.post(
        f"/api/admin/users/{pro['id']}/ban",
        json={
            "reason": "spam_scam",
            "comment": "Perfil fraudulento",
            "password": "Secret123",
        },
    )
    assert ban.status_code == 200
    await client.post("/api/auth/login", json={"email": "c1_fav@test.es", "password": "Secret123"})
    assert (await client.get("/api/favorites")).json()["contractors"] == []
