from tests.test_payments import pay, scenario, send_event  # noqa: F401  (fake_stripe fixture below)
from tests.test_payments import fake_stripe  # noqa: F401
from tests.test_jobs import new_client


async def completed_job(client, db):
    job, pro = await scenario(client, db)
    p = await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    await send_event(client, "transfer.created", {"id": "tr_1", "metadata": {"payment_id": str(p["id"])}})
    return job, pro


async def test_review_only_after_completion(client, db):
    job, pro = await scenario(client, db)
    r = await client.post(f"/api/jobs/{job['id']}/review", json={"rating": 5, "comment": "Genial"})
    assert r.status_code == 409
    await pro.aclose()


async def test_review_updates_rating(client, db):
    job, pro = await completed_job(client, db)
    me = (await pro.get("/api/contractors/me")).json()
    assert (await pro.post(f"/api/jobs/{job['id']}/review", json={"rating": 1})).status_code == 403
    r = await client.post(f"/api/jobs/{job['id']}/review", json={"rating": 4, "comment": "Muy limpio y puntual"})
    assert r.status_code == 201 and r.json()["client_name"] == "Ana"
    assert (await client.post(f"/api/jobs/{job['id']}/review", json={"rating": 5})).status_code == 409
    prof = (await pro.get("/api/contractors/me")).json()
    assert prof["rating_avg"] == 4.0 and prof["rating_count"] == 1
    async with new_client() as anon:
        lst = (await anon.get(f"/api/contractors/{me['id']}/reviews")).json()
        assert len(lst) == 1 and lst[0]["comment"] == "Muy limpio y puntual" and "email" not in lst[0]
    await pro.aclose()


async def test_review_validation(client, db):
    job, pro = await completed_job(client, db)
    for bad in ({"rating": 0}, {"rating": 6}, {"rating": 3, "comment": "x" * 2001}):
        assert (await client.post(f"/api/jobs/{job['id']}/review", json=bad)).status_code == 422
    await pro.aclose()
