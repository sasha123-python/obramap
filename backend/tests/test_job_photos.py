"""Block 1 tests: job listing photos (WebP full + thumb, EXIF/GPS strip, limits, order, admin delete, ban hiding)."""

import io

from PIL import Image

from app.core.config import JOB_UPLOAD_DIR, settings
from tests.conftest import image_bytes, make_job, make_user


def _jpeg_with_exif() -> bytes:
    im = Image.new("RGB", (600, 400), (245, 166, 35))
    exif = im.getexif()
    exif[271] = "TestCamera"  # Make
    exif[34853] = {1: "N", 2: (41.0, 24.0, 0.0)}  # GPSInfo
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif.tobytes())
    return buf.getvalue()


async def test_job_photo_upload_webp_and_exif_stripped(client):
    await make_user(client, "cli1@test.es", role="client")
    job = await make_job(client)

    raw = _jpeg_with_exif()
    r = await client.post(f"/api/jobs/{job['id']}/photos", files={"file": ("photo.jpg", raw, "image/jpeg")})
    assert r.status_code == 201, r.text
    ph = r.json()
    assert ph["url"] == f"/api/jobs/photos/{ph['id']}"
    assert ph["thumb_url"] == f"/api/jobs/photos/{ph['id']}/thumb"

    # Full and thumb are valid WebP without EXIF
    full_r = await client.get(ph["url"])
    assert full_r.status_code == 200
    assert full_r.headers["content-type"] == "image/webp"
    with Image.open(io.BytesIO(full_r.content)) as im:
        assert im.format == "WEBP"
        assert not im.getexif()
        assert b"TestCamera" not in full_r.content

    thumb_r = await client.get(ph["thumb_url"])
    assert thumb_r.status_code == 200
    with Image.open(io.BytesIO(thumb_r.content)) as im:
        assert im.format == "WEBP"
        assert max(im.size) <= 480

    # Appears in GET /jobs and GET /jobs/{id}
    j_detail = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert len(j_detail["photos"]) == 1
    assert j_detail["photos"][0]["id"] == ph["id"]


async def test_job_photo_validation_type_size_and_limits(client, monkeypatch):
    await make_user(client, "cli2@test.es", role="client")
    job = await make_job(client)

    # Invalid file type
    bad = await client.post(
        f"/api/jobs/{job['id']}/photos", files={"file": ("evil.jpg", b"<html>not img</html>", "image/jpeg")}
    )
    assert bad.status_code == 415

    # Too large (> 5 MB)
    big = await client.post(
        f"/api/jobs/{job['id']}/photos",
        files={"file": ("big.png", b"\x89PNG" + b"0" * (5 * 1024 * 1024 + 10), "image/png")},
    )
    assert big.status_code == 413

    # Per-job limit (5 photos max)
    png = image_bytes("PNG", (32, 32))
    ids = []
    for i in range(5):
        r = await client.post(f"/api/jobs/{job['id']}/photos", files={"file": (f"p{i}.png", png, "image/png")})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    r6 = await client.post(f"/api/jobs/{job['id']}/photos", files={"file": ("p6.png", png, "image/png")})
    assert r6.status_code == 409

    # Reorder photos
    rev = list(reversed(ids))
    ord_r = await client.put(f"/api/jobs/{job['id']}/photos/order", json={"photo_ids": rev})
    assert ord_r.status_code == 200
    assert [p["id"] for p in ord_r.json()] == rev

    # Per-user total photo limit
    monkeypatch.setattr(settings, "MAX_USER_JOB_PHOTOS", 5)
    job2 = await make_job(client, title="Segunda obra en Gracia")
    r_lim = await client.post(f"/api/jobs/{job2['id']}/photos", files={"file": ("p.png", png, "image/png")})
    assert r_lim.status_code == 409


async def test_job_photo_access_owner_delete_admin_delete_and_ban_hiding(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", ["admin@test.es"])
    await make_user(client, "owner@test.es", role="client")
    job = await make_job(client)
    png = image_bytes("WEBP", (40, 40))
    p1 = (await client.post(f"/api/jobs/{job['id']}/photos", files={"file": ("1.webp", png, "image/webp")})).json()
    p2 = (await client.post(f"/api/jobs/{job['id']}/photos", files={"file": ("2.webp", png, "image/webp")})).json()

    # Another client cannot upload or delete someone else's job photos
    await make_user(client, "other@test.es", role="client")
    assert (
        await client.post(f"/api/jobs/{job['id']}/photos", files={"file": ("x.webp", png, "image/webp")})
    ).status_code == 403
    assert (await client.delete(f"/api/jobs/{job['id']}/photos/{p1['id']}")).status_code == 403
    assert (await client.delete(f"/api/admin/job-photos/{p1['id']}")).status_code == 403

    # Admin can delete any photo
    await make_user(client, "admin@test.es", role="client")
    d = await client.delete(f"/api/admin/job-photos/{p1['id']}")
    assert d.status_code == 204
    assert (await client.get(p1["url"])).status_code == 404

    # Banning the owner hides their remaining photo from public, but admin can still inspect
    owner_u = (await client.get("/api/admin/users", params={"q": "owner@test.es"})).json()[0]
    ban = await client.post(
        f"/api/admin/users/{owner_u['id']}/ban",
        json={
            "reason": "spam_scam",
            "comment": "Anuncio fraudulento",
            "password": "Secret123",
        },
    )
    assert ban.status_code == 200
    assert (await client.get(p2["url"])).status_code == 200  # admin sees it

    # Anonymous / other user gets 404
    await client.post("/api/auth/logout")
    assert (await client.get(p2["url"])).status_code == 404
    assert (await client.get(p2["thumb_url"])).status_code == 404
