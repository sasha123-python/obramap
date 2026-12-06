"""Block 3 tests: contractor availability status, 7-day auto-reset, and only_available filter."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import update

from app.models.contractor_profile import ContractorProfile
from tests.conftest import SAGRADA, make_user


def _prof_body():
    return {
        "headline": "Reformas integrales",
        "bio": "10 años",
        "categories": ["renovation"],
        "base_address": "Carrer de Mallorca 401",
        "district": "Eixample",
        "lat": SAGRADA[0],
        "lng": SAGRADA[1],
        "service_radius_km": 10,
    }


async def test_availability_toggle_filter_and_7day_auto_reset(client, db):
    u1 = await make_user(client, "pro_a@test.es", role="contractor", name="Pro A")
    assert (await client.put("/api/contractors/me", json=_prof_body())).status_code == 200

    u2 = await make_user(client, "pro_b@test.es", role="contractor", name="Pro B")
    assert (await client.put("/api/contractors/me", json=_prof_body())).status_code == 200

    # Default is busy (is_available=False)
    res_all = (await client.get("/api/contractors")).json()
    assert len(res_all) == 2
    assert all(not p["is_available"] for p in res_all)
    assert (await client.get("/api/contractors", params={"only_available": True})).json() == []

    # Pro B sets «Disponible esta semana»
    set_on = await client.patch("/api/contractors/me/availability", json={"available": True})
    assert set_on.status_code == 200
    assert set_on.json()["is_available"] is True
    assert set_on.json()["available_until"] is not None

    # Filter only_available returns only Pro B
    avail = (await client.get("/api/contractors", params={"only_available": True})).json()
    assert [p["id"] for p in avail] == [u2["id"]]

    # Simulate > 7 days elapsed → automatically resets to busy
    expired = datetime.now(timezone.utc) - timedelta(minutes=1)
    await db.execute(
        update(ContractorProfile).where(ContractorProfile.user_id == u2["id"]).values(available_until=expired)
    )
    await db.commit()

    p_b = (await client.get(f"/api/contractors/{u2['id']}")).json()
    assert p_b["is_available"] is False
    assert p_b["available_until"] is None
    assert (await client.get("/api/contractors", params={"only_available": True})).json() == []

    # Explicit switch back to busy also works
    await client.patch("/api/contractors/me/availability", json={"available": True})
    set_off = await client.patch("/api/contractors/me/availability", json={"available": False})
    assert set_off.status_code == 200
    assert set_off.json()["is_available"] is False
