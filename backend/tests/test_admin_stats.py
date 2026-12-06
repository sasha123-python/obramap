"""Block 5 tests: admin daily_stats pre-aggregation, worker calculation, and admin-only access."""

from datetime import datetime, timezone

from app.core.config import settings
from app.services.stats import compute_day_stats
from tests.conftest import make_job, make_user


async def test_admin_stats_only_admin_and_preaggregated_counts(client, db, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", ["admin@test.es"])

    # Anonymous and non-admin cannot access /api/admin/stats
    assert (await client.get("/api/admin/stats")).status_code == 401
    cli = await make_user(client, "cli_st@test.es", role="client", name="Cli")
    assert (await client.get("/api/admin/stats")).status_code == 403

    # Create activity today: 1 client (above) + 1 contractor + 2 jobs + 1 chat + 1 report + 1 ban
    j1 = await make_job(client, title="Pintar piso en Gracia", category="painting", district="Gràcia")
    await make_job(client, title="Reforma cocina Eixample", category="renovation", district="Eixample")

    pro = await make_user(client, "pro_st@test.es", role="contractor", name="Pro")
    await client.put(
        "/api/contractors/me",
        json={
            "headline": "Pintor",
            "bio": "10 años",
            "categories": ["painting"],
            "base_address": "Carrer de Mallorca 401",
            "district": "Eixample",
            "lat": 41.4036,
            "lng": 2.1744,
            "service_radius_km": 10,
        },
    )
    c = await client.post("/api/conversations", json={"job_id": j1["id"]})
    assert c.status_code in (200, 201), c.text

    rep = await client.post(
        "/api/reports",
        json={
            "target_type": "job",
            "target_id": j1["id"],
            "reason": "spam_scam",
            "comment": "Anuncio sospechoso",
        },
    )
    assert rep.status_code == 201

    await make_user(client, "admin@test.es", role="client", name="Admin")
    ban = await client.post(
        f"/api/admin/users/{pro['id']}/ban",
        json={
            "reason": "spam_scam",
            "comment": "Cuenta fraudulenta",
            "password": "Secret123",
        },
    )
    assert ban.status_code == 200

    # Before worker runs: /api/admin/stats does NOT compute on-the-fly (returns zeros from empty daily_stats)
    before = (await client.get("/api/admin/stats", params={"days": 7})).json()
    assert before["days"] == 7
    assert before["totals"]["new_jobs"] == 0
    assert before["last_computed_at"] is None

    # Run worker aggregation for today
    today = datetime.now(timezone.utc).date()
    await compute_day_stats(db, today)

    # Now /api/admin/stats reads accurate pre-aggregated counts
    after = (await client.get("/api/admin/stats", params={"days": 30})).json()
    assert after["days"] == 30
    assert len(after["series"]) == 30
    assert after["totals"]["new_clients"] == 2  # cli + admin
    assert after["totals"]["new_contractors"] == 1
    assert after["totals"]["new_users"] == 3
    assert after["totals"]["new_jobs"] == 2
    assert after["totals"]["new_chats"] == 1
    assert after["totals"]["new_reports"] == 1
    assert after["totals"]["new_bans"] == 1
    assert after["last_computed_at"] is not None
    cats = {x["name"]: x["count"] for x in after["top_categories"]}
    assert cats == {"painting": 1, "renovation": 1}
    dists = {x["name"]: x["count"] for x in after["top_districts"]}
    assert dists == {"Gràcia": 1, "Eixample": 1}
