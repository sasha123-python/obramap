from sqlalchemy import update

from app.models.contractor_profile import ContractorProfile
from tests.conftest import BADALONA, BARCELONETA, SAGRADA, make_pro, make_user, profile_body
from tests.test_jobs import new_client

from tests.conftest import PNG  # noqa: E402


async def test_session_endpoint(client):
    assert (await client.get("/api/auth/session")).json() is None
    await make_user(client)
    assert (await client.get("/api/auth/session")).json()["email"] == "ana@test.es"


async def test_only_contractor_can_have_profile(client):
    await make_user(client, role="client")
    assert (await client.put("/api/contractors/me", json=profile_body())).status_code == 403


async def test_upsert_profile_and_public_view(client):
    me = await make_pro(client)
    assert me["base_address"] and me["categories"] == ["plumbing"] and me["has_stripe_account"] is False
    me2 = (await client.put("/api/contractors/me",
                            json=profile_body(categories=["plumbing", "electrical", "plumbing"]))).json()
    assert me2["categories"] == ["plumbing", "electrical"]
    async with new_client() as anon:
        pub = (await anon.get(f"/api/contractors/{me['id']}")).json()
        assert "base_address" not in pub and pub["name"] == "Jordi Pro"


async def test_search_category_radius_rating(client, db):
    a = await make_pro(client, email="a@test.es", name="Ana", at=SAGRADA, categories=["plumbing"])
    async with new_client() as c2:
        b = await make_pro(c2, email="b@test.es", name="Bea", at=BARCELONETA, categories=["painting", "plumbing"])
    async with new_client() as c3:
        await make_pro(c3, email="c@test.es", name="Carla", at=BADALONA, categories=["electrical"])
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == b["id"])
                     .values(rating_avg=4.8, rating_count=5))
    await db.commit()

    here = {"lat": SAGRADA[0], "lng": SAGRADA[1], "radius_km": 4}
    near = (await client.get("/api/contractors", params={**here, "sort": "distance"})).json()
    assert [p["name"] for p in near] == ["Ana", "Bea"]
    best = (await client.get("/api/contractors", params=here)).json()  # relevance: 4.8 ★ beats 2.8 km
    assert [p["name"] for p in best] == ["Bea", "Ana"]
    plumb = (await client.get("/api/contractors?category=plumbing")).json()
    assert [p["name"] for p in plumb] == ["Bea", "Ana"]  # ordered by rating
    assert [p["name"] for p in (await client.get("/api/contractors?min_rating=4")).json()] == ["Bea"]
    assert a["id"] in [p["id"] for p in plumb]


async def test_photo_upload_validation(client):
    await make_pro(client)
    r = await client.post("/api/contractors/me/photos", files={"file": ("x.png", PNG, "image/png")})
    assert r.status_code == 201 and r.json()["photos"][0].startswith("/uploads/")
    fake = await client.post("/api/contractors/me/photos", files={"file": ("x.png", b"<script>", "image/png")})
    assert fake.status_code == 415
    big = await client.post("/api/contractors/me/photos",
                            files={"file": ("b.png", PNG + b"0" * (5 * 1024 * 1024), "image/png")})
    assert big.status_code == 413
    name = r.json()["photos"][0].rsplit("/", 1)[1]
    assert (await client.delete("/api/contractors/me/photos/..%2F..%2Fsecret")).status_code in (404, 405)
    assert (await client.delete("/api/contractors/me/photos/other.png")).status_code == 404
    d = await client.delete(f"/api/contractors/me/photos/{name}")
    assert d.status_code == 200 and d.json()["photos"] == []


async def test_fast_responder_ranks_first(client):
    """Equal ratings: the contractor who answered a client chat fast beats a slightly closer silent one."""
    async with new_client() as slow, new_client() as fast:
        a = await make_pro(slow, email="slow@test.es", name="Lento", at=SAGRADA)
        b = await make_pro(fast, email="fast@test.es", name="Rápido", at=BARCELONETA)
        await make_user(client)
        cid = (await client.post("/api/conversations", json={"contractor_id": b["id"], "text": "Hola"})).json()["id"]
        assert (await fast.post(f"/api/conversations/{cid}/messages", json={"text": "¡Hola!"})).status_code == 201
    near = {"lat": SAGRADA[0], "lng": SAGRADA[1]}
    ids = [x["id"] for x in (await client.get("/api/contractors", params=near)).json()]
    assert ids == [b["id"], a["id"]]
    ids = [x["id"] for x in (await client.get("/api/contractors", params={**near, "sort": "distance"})).json()]
    assert ids == [a["id"], b["id"]]
    assert (await client.get("/api/contractors", params={"sort": "nope"})).status_code == 422


async def test_photo_requires_profile(client):
    await make_user(client, role="contractor")
    r = await client.post("/api/contractors/me/photos", files={"file": ("x.png", PNG, "image/png")})
    assert r.status_code == 404
