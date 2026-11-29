import asyncio

from app.services.email import OUTBOX
from tests.conftest import make_job, make_pro, make_user, quote
from tests.test_jobs import new_client


async def setup_job_with_pros(client, n=2):
    await make_user(client, name="Ana López")
    job = await make_job(client)
    pros = []
    for i in range(n):
        c = new_client()
        await make_pro(c, email=f"pro{i}@test.es", name=f"Pro Numero{i}")
        pros.append(c)
    return job, pros


async def test_send_quote_emails_client(client):
    job, (p1, p2) = await setup_job_with_pros(client)
    q = await quote(p1, job["id"])
    assert q["status"] == "pending" and q["contractor_name"] == "Pro Numero0"
    assert OUTBOX and OUTBOX[-1]["To"] == "ana@test.es" and "Nuevo presupuesto" in OUTBOX[-1]["Subject"]
    assert (await client.get(f"/api/jobs/{job['id']}")).json()["quotes_count"] == 1
    for c in (p1, p2):
        await c.aclose()


async def test_quote_rules(client):
    job, (p1, p2) = await setup_job_with_pros(client)
    await quote(p1, job["id"])
    dup = await p1.post(f"/api/jobs/{job['id']}/quotes", json={"price_cents": 2500, "message": "otra vez aquí"})
    assert dup.status_code == 409
    bad = await p2.post(f"/api/jobs/{job['id']}/quotes", json={"price_cents": 1999, "message": "casi gratis aqui"})  # < 20 € minimum
    assert bad.status_code == 422
    # client cannot quote; contractor without profile cannot quote
    assert (await client.post(f"/api/jobs/{job['id']}/quotes",
                              json={"price_cents": 2500, "message": "soy cliente"})).status_code == 403
    async with new_client() as np:
        await make_user(np, email="np@test.es", role="contractor")
        r = await np.post(f"/api/jobs/{job['id']}/quotes", json={"price_cents": 2500, "message": "sin perfil aun"})
        assert r.status_code == 409
    for c in (p1, p2):
        await c.aclose()


async def test_visibility(client):
    job, (p1, p2) = await setup_job_with_pros(client)
    await quote(p1, job["id"], price=300000)
    await quote(p2, job["id"], price=150000)
    owner_view = (await client.get(f"/api/jobs/{job['id']}/quotes")).json()
    assert [q["price_cents"] for q in owner_view] == [150000, 300000]
    assert len((await p1.get(f"/api/jobs/{job['id']}/quotes")).json()) == 1
    assert len((await p2.get("/api/quotes/mine")).json()) == 1
    for c in (p1, p2):
        await c.aclose()


async def test_accept_one_rejects_others(client):
    job, (p1, p2) = await setup_job_with_pros(client)
    q1 = await quote(p1, job["id"])
    q2 = await quote(p2, job["id"])
    assert (await p1.post(f"/api/quotes/{q1['id']}/accept")).status_code == 403  # not owner
    OUTBOX.clear()
    r = await client.post(f"/api/quotes/{q1['id']}/accept")
    assert r.status_code == 200 and r.json()["status"] == "accepted"
    assert (await client.get(f"/api/jobs/{job['id']}")).json()["status"] == "in_progress"
    statuses = {q["id"]: q["status"] for q in (await client.get(f"/api/jobs/{job['id']}/quotes")).json()}
    assert statuses == {q1["id"]: "accepted", q2["id"]: "rejected"}
    subjects = sorted(m["Subject"] for m in OUTBOX)
    assert any("aceptado" in s for s in subjects) and any("no seleccionado" in s for s in subjects)
    assert (await client.post(f"/api/quotes/{q2['id']}/accept")).status_code == 409
    # job no longer open: new quotes refused
    async with new_client() as p3:
        await make_pro(p3, email="p3@test.es")
        r = await p3.post(f"/api/jobs/{job['id']}/quotes", json={"price_cents": 2500, "message": "tarde llego yo"})
        assert r.status_code == 409
    for c in (p1, p2):
        await c.aclose()


async def test_concurrent_accept_only_one_wins(client):
    job, (p1, p2) = await setup_job_with_pros(client)
    q1 = await quote(p1, job["id"])
    q2 = await quote(p2, job["id"])
    r1, r2 = await asyncio.gather(client.post(f"/api/quotes/{q1['id']}/accept"),
                                  client.post(f"/api/quotes/{q2['id']}/accept"))
    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
    accepted = [q for q in (await client.get(f"/api/jobs/{job['id']}/quotes")).json() if q["status"] == "accepted"]
    assert len(accepted) == 1
    for c in (p1, p2):
        await c.aclose()


async def test_withdraw_and_reoffer(client):
    job, (p1,) = await setup_job_with_pros(client, n=1)
    q = await quote(p1, job["id"])
    assert (await p1.post(f"/api/quotes/{q['id']}/withdraw")).json()["status"] == "withdrawn"
    again = await quote(p1, job["id"], price=99900)
    assert again["id"] == q["id"] and again["status"] == "pending" and again["price_cents"] == 99900
    await p1.aclose()


async def test_cannot_accept_on_expired_job(client, db):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import update

    from app.models.job import Job
    job, (p1,) = await setup_job_with_pros(client, n=1)
    q = await quote(p1, job["id"])
    await db.execute(update(Job).where(Job.id == job["id"])
                     .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    await db.commit()
    assert (await client.post(f"/api/quotes/{q['id']}/accept")).status_code == 409
    await p1.aclose()


async def test_contractor_turned_client_hidden_from_search(client):
    me = await make_pro(client)
    assert (await client.patch("/api/auth/me", json={"role": "client"})).status_code == 200
    assert me["id"] not in [p["id"] for p in (await client.get("/api/contractors")).json()]
    assert (await client.get(f"/api/contractors/{me['id']}")).status_code == 404


async def test_role_change_blocked_with_activity(client):
    await make_user(client)
    await make_job(client)
    assert (await client.patch("/api/auth/me", json={"role": "contractor"})).status_code == 409


async def test_delete_job_with_accepted_quote_blocked(client):
    job, (p1,) = await setup_job_with_pros(client, n=1)
    q = await quote(p1, job["id"])
    await client.post(f"/api/quotes/{q['id']}/accept")
    assert (await client.delete(f"/api/jobs/{job['id']}")).status_code == 409
    await p1.aclose()
