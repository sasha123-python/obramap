from tests.conftest import make_job, make_pro, make_user, quote
from tests.test_jobs import new_client


async def scenario(client):
    """client owns a job, pro sends a quote, client accepts it (in_progress)."""
    await make_user(client)
    job = await make_job(client)
    pro = new_client()
    await make_pro(pro)
    q = await quote(pro, job["id"], price=123456)
    assert (await client.post(f"/api/quotes/{q['id']}/accept")).status_code == 200
    return job, pro


async def completed_job(client):
    job, pro = await scenario(client)
    assert (await pro.post(f"/api/jobs/{job['id']}/done")).status_code == 200
    assert (await client.post(f"/api/jobs/{job['id']}/confirm")).status_code == 200
    return job, pro


async def test_review_only_after_completion(client):
    job, pro = await scenario(client)
    r = await client.post(f"/api/jobs/{job['id']}/review", json={"rating": 5, "comment": "Genial"})
    assert r.status_code == 409
    await pro.aclose()


async def test_review_updates_rating(client):
    job, pro = await completed_job(client)
    me = (await pro.get("/api/contractors/me")).json()
    assert (await pro.post(f"/api/jobs/{job['id']}/review", json={"rating": 1})).status_code == 403
    r = await client.post(f"/api/jobs/{job['id']}/review", json={"rating": 4, "comment": "Muy limpio y puntual"})
    assert r.status_code == 201 and r.json()["client_name"] == "Ana"
    assert (await client.post(f"/api/jobs/{job['id']}/review", json={"rating": 5})).status_code == 409
    prof = (await pro.get("/api/contractors/me")).json()
    assert prof["rating_avg"] == 4.0 and prof["rating_count"] == 1 and prof["jobs_completed"] == 1
    async with new_client() as anon:
        lst = (await anon.get(f"/api/contractors/{me['id']}/reviews")).json()
        assert len(lst) == 1 and lst[0]["comment"] == "Muy limpio y puntual" and "email" not in lst[0]
    await pro.aclose()


async def test_review_validation(client):
    job, pro = await completed_job(client)
    for bad in ({"rating": 0}, {"rating": 6}, {"rating": 3, "comment": "x" * 2001}):
        assert (await client.post(f"/api/jobs/{job['id']}/review", json=bad)).status_code == 422
    await pro.aclose()
