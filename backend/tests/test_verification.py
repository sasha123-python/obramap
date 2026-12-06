"""Email confirmation: one-time hashed tokens (24 h), resend limits, what an unconfirmed account may not do
(HTTP and WebSocket), Google accounts, «Cambiar email», existing accounts (migration 0014)."""

import hashlib
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.main import app
from app.models.user import EmailToken, User
from app.services.email import OUTBOX
from tests.conftest import job_body, mailed_token, make_job, make_pro, make_user, profile_body
from tests.test_jobs import new_client
from tests.test_messages import ORIGIN, _register


async def token_rows(db, email):
    uid = await db.scalar(select(User.id).where(User.email == email))
    return (await db.scalars(select(EmailToken).where(EmailToken.user_id == uid).order_by(EmailToken.id))).all()


async def age_tokens(db, minutes):
    """Pretend every link was sent `minutes` ago (resend gap / expiry)."""
    past = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    await db.execute(update(EmailToken).values(created_at=past, expires_at=past + timedelta(hours=24)))
    await db.commit()


async def test_register_mails_link_and_stores_only_hash(client, db):
    me = await make_user(client, verified=False)
    assert me["email_verified"] is False
    [mail] = [m for m in OUTBOX if m["To"] == "ana@test.es"]
    assert mail["Subject"] == "Confirma tu email en ObraMap"
    html = mail.get_body(("html",)).get_content()
    assert "Confirmar mi email" in html and "#f5a623" in html and "24 horas" in html
    token = mailed_token("ana@test.es")
    [row] = await token_rows(db, "ana@test.es")
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest() and token not in row.token_hash
    assert row.purpose == "verify" and row.used_at is None
    assert timedelta(hours=23) < row.expires_at - row.created_at <= timedelta(hours=24, seconds=5)
    assert not any("cuenta de ObraMap está lista" in m["Subject"] for m in OUTBOX)  # one mail, not two


async def test_unverified_can_browse_but_not_act(client, db, monkeypatch):
    await make_user(client, verified=False)
    assert (await client.get("/api/jobs")).status_code == 200
    assert (await client.get("/api/contractors")).status_code == 200
    r = await client.post("/api/jobs", json=job_body())
    assert r.status_code == 403 and "Confirma tu email" in r.json()["detail"]

    pro = new_client()
    await make_pro(pro)  # verified contractor
    pro_id = (await pro.get("/api/auth/me")).json()["id"]
    assert (await client.post("/api/conversations", json={"contractor_id": pro_id, "text": "Hola"})).status_code == 403

    # a verified client publishes; an unverified contractor cannot quote, chat or activate payouts
    other = new_client()
    await make_user(other, email="bea@test.es", name="Bea")
    job = await make_job(other)
    lazy = new_client()
    await make_user(lazy, email="lazy@test.es", role="contractor", name="Lazy Pro", verified=False)
    assert (await lazy.put("/api/contractors/me", json=profile_body())).status_code == 200  # own profile: ok
    assert (
        await lazy.post(
            f"/api/jobs/{job['id']}/quotes", json={"price_cents": 5000, "days": 2, "message": "Lo hago esta semana"}
        )
    ).status_code == 403
    assert (await lazy.post("/api/conversations", json={"job_id": job["id"], "text": "Hola"})).status_code == 403
    assert (
        await lazy.post(
            "/api/reports",
            json={
                "target_type": "job",
                "target_id": job["id"],
                "reason": "other",
                "comment": "Sin verificar",
            },
        )
    ).status_code == 403

    # quotes: accept needs a confirmed email too
    r = await pro.post(
        f"/api/jobs/{job['id']}/quotes", json={"price_cents": 5000, "days": 2, "message": "Hecho en 2 días"}
    )
    qid = r.json()["id"]
    await db.execute(update(User).where(User.email == "bea@test.es").values(email_verified_at=None))
    await db.commit()
    assert (await other.post(f"/api/quotes/{qid}/accept")).status_code == 403
    for c in (pro, other, lazy):
        await c.aclose()


def test_ws_refused_until_verified():
    tc = TestClient(app)
    _register(tc, "wsu@test.es", verified=False)
    with tc.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
    assert e.value.code == 4403
    assert tc.post("/api/auth/verify-email", json={"token": mailed_token("wsu@test.es")}).status_code == 200
    with tc.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "hello"


async def test_token_works_once(client, db):
    await make_user(client, verified=False)
    token = mailed_token("ana@test.es")
    anon = new_client()  # the link works on any device, without a session, and signs the user in right away
    r = await anon.post("/api/auth/verify-email", json={"token": token})
    assert r.status_code == 200 and r.json() == {"purpose": "verify", "email": "ana@test.es"}
    anon_me = await anon.get("/api/auth/me")
    assert (
        anon_me.status_code == 200
        and anon_me.json()["email"] == "ana@test.es"
        and anon_me.json()["email_verified"] is True
    )
    assert (await client.get("/api/auth/me")).json()["email_verified"] is True
    r = await anon.post("/api/auth/verify-email", json={"token": token})
    assert r.status_code == 400 and "ya se ha usado" in r.json()["detail"]
    assert (await anon.post("/api/auth/verify-email", json={"token": "x" * 43})).status_code == 400
    assert (await anon.post("/api/auth/verify-email", json={"token": token[:-1] + "A"})).status_code == 400
    await anon.aclose()


async def test_verify_email_signs_in_automatically(client, db):
    """After sign-up (202 without cookie), clicking the emailed verification link signs the user in directly."""
    r = await client.post(
        "/api/auth/register",
        json={
            "email": "auto@test.es",
            "password": "Password123",
            "name": "Auto User",
            "accept_terms": True,
        },
    )
    assert r.status_code == 202 and "set-cookie" not in r.headers
    assert (await client.get("/api/auth/me")).status_code == 401

    token = mailed_token("auto@test.es")
    bad = await client.post("/api/auth/verify-email", json={"token": "x" * 43})
    assert bad.status_code == 400 and "set-cookie" not in bad.headers

    ok_r = await client.post("/api/auth/verify-email", json={"token": token})
    assert ok_r.status_code == 200 and "set-cookie" in ok_r.headers
    me = (await client.get("/api/auth/me")).json()
    assert me["email"] == "auto@test.es" and me["email_verified"] is True
    assert (await client.post("/api/jobs", json=job_body())).status_code == 201


async def test_cross_device_verify_poll_signs_in_pc_once(client, db):
    """Register on PC, confirm link on phone → PC polls /auth/register/poll and signs in automatically once.
    Duplicate/unknown pending tokens always return {status: 'pending'} (no email-existence leak)."""
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": "pc@test.es",
            "password": "Password123",
            "name": "PC User",
            "accept_terms": True,
        },
    )
    assert reg.status_code == 202 and "set-cookie" not in reg.headers
    pending = reg.json()["pending_token"]

    # Before confirmation on phone: poll stays pending and sets no cookie
    p1 = await client.post("/api/auth/register/poll", json={"pending_token": pending, "remember": True})
    assert p1.status_code == 200 and p1.json() == {"status": "pending"} and "set-cookie" not in p1.headers

    # Duplicate sign-up gets a dummy pending_token that never authenticates
    dup = await new_client().post(
        "/api/auth/register",
        json={
            "email": "pc@test.es",
            "password": "OtherPassword1",
            "name": "Other",
            "accept_terms": True,
        },
    )
    dup_pending = dup.json()["pending_token"]

    # User clicks confirmation link on their PHONE (separate client)
    phone = new_client()
    token = mailed_token("pc@test.es")
    v = await phone.post("/api/auth/verify-email", json={"token": token})
    assert v.status_code == 200 and "set-cookie" in v.headers

    # Duplicate dummy token STILL stays pending even after real owner verified
    p_dup = await client.post("/api/auth/register/poll", json={"pending_token": dup_pending})
    assert p_dup.status_code == 200 and p_dup.json() == {"status": "pending"} and "set-cookie" not in p_dup.headers

    # PC polls and is immediately signed in with httpOnly cookie
    p2 = await client.post("/api/auth/register/poll", json={"pending_token": pending, "remember": True})
    assert p2.status_code == 200 and p2.json()["status"] == "authenticated"
    assert p2.json()["user"]["email"] == "pc@test.es" and "set-cookie" in p2.headers
    assert (await client.get("/api/auth/me")).json()["email"] == "pc@test.es"

    # One-time claim: polling again with the same pending_token returns pending and sets no cookie
    other = new_client()
    p3 = await other.post("/api/auth/register/poll", json={"pending_token": pending})
    assert p3.status_code == 200 and p3.json() == {"status": "pending"} and "set-cookie" not in p3.headers
    await phone.aclose()
    await other.aclose()


async def test_expired_link_then_new_one_from_the_page(client, db):
    await make_user(client, verified=False)
    old = mailed_token("ana@test.es")
    await age_tokens(db, 25 * 60)  # 25 h ago → expired
    anon = new_client()
    r = await anon.post("/api/auth/verify-email", json={"token": old})
    assert r.status_code == 410 and "set-cookie" not in r.headers
    assert (await client.get("/api/auth/me")).json()["email_verified"] is False
    r = await anon.post("/api/auth/verify-email/resend", json={"token": old})  # «Enviar un enlace nuevo»
    assert r.status_code == 202 and "sent_to" not in r.json() and "ana@test.es" not in r.text
    new = mailed_token("ana@test.es")
    assert new != old
    assert (await anon.post("/api/auth/verify-email", json={"token": new})).status_code == 200
    # neutral 202 for used/bogus tokens and already-confirmed accounts, with no extra mail sent
    OUTBOX.clear()
    guest = new_client()
    used_r = await guest.post("/api/auth/verify-email/resend", json={"token": new})
    bogus_r = await guest.post("/api/auth/verify-email/resend", json={"token": "x" * 43})
    done_r = await client.post("/api/auth/verify-email/resend")
    assert used_r.status_code == bogus_r.status_code == done_r.status_code == 202
    assert used_r.json() == bogus_r.json() == done_r.json() == r.json()
    assert OUTBOX == []
    assert (await guest.post("/api/auth/verify-email/resend", json={})).status_code == 401
    await guest.aclose()
    await anon.aclose()


async def test_resend_limits(client, db):
    await make_user(client, verified=False)
    r = await client.post("/api/auth/verify-email/resend")
    assert r.status_code == 429 and "Espera" in r.json()["detail"] and int(r.headers["retry-after"]) <= 120
    for _ in range(4):  # sign-up mail + 4 resends = 5 a day
        await age_tokens(db, 3)
        assert (await client.post("/api/auth/verify-email/resend")).status_code == 202
    await age_tokens(db, 3)
    r = await client.post("/api/auth/verify-email/resend")
    assert r.status_code == 429 and "hoy" in r.json()["detail"]
    assert len(await token_rows(db, "ana@test.es")) == 5
    await age_tokens(db, 25 * 60)  # a day later
    assert (await client.post("/api/auth/verify-email/resend")).status_code == 202


async def test_google_accounts_are_verified(client, monkeypatch):
    from app.api import google as g

    async def fake_token(request):
        return {"userinfo": {"sub": "g-1", "email": "gina@test.es", "email_verified": True, "name": "Gina"}}

    monkeypatch.setattr(g.oauth.google, "authorize_access_token", fake_token)
    await client.get("/api/auth/google/login", params={"terms": "1"})  # session: terms accepted
    monkeypatch.setattr(g.oauth.google, "authorize_redirect", None, raising=False)
    r = await client.get("/api/auth/google/callback")
    assert r.status_code == 200, r.text
    me = (await client.get("/api/auth/me")).json()
    assert me["email_verified"] is True and me["has_google"]
    assert not any(m["Subject"] == "Confirma tu email en ObraMap" for m in OUTBOX)
    assert (await client.post("/api/jobs", json=job_body())).status_code == 201


async def test_change_email_needs_confirmation(client, db):
    await make_user(client)
    await age_tokens(db, 3)  # the sign-up link counts for the 2-minute gap
    body = {"email": "ana.nueva@test.es", "password": "wrong-pass"}
    assert (await client.post("/api/account/email", json=body)).status_code == 403
    other = new_client()
    await make_user(other, email="bea@test.es", name="Bea")
    assert (
        await client.post("/api/account/email", json={"email": "BEA@test.es", "password": "Secret123"})
    ).status_code == 409
    assert (
        await client.post("/api/account/email", json={"email": "ana@test.es", "password": "Secret123"})
    ).status_code == 409
    OUTBOX.clear()
    r = await client.post("/api/account/email", json={"email": "Ana.Nueva@Test.es", "password": "Secret123"})
    assert r.status_code == 200 and r.json()["pending_email"] == "ana.nueva@test.es"
    assert r.json()["email"] == "ana@test.es" and r.json()["email_verified"] is True
    assert {m["To"] for m in OUTBOX} == {"ana.nueva@test.es", "ana@test.es"}  # link to the new, notice to the old
    assert any(m["Subject"] == "Cambio de email solicitado en ObraMap" and m["To"] == "ana@test.es" for m in OUTBOX)
    # until confirmed the old address works and nothing is blocked
    assert (await client.post("/api/jobs", json=job_body())).status_code == 201
    anon = new_client()
    assert (
        await anon.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    ).status_code == 200

    token = mailed_token("ana.nueva@test.es")
    r = await anon.post("/api/auth/verify-email", json={"token": token})
    assert r.status_code == 200 and r.json() == {"purpose": "change", "email": "ana.nueva@test.es"}
    me = (await client.get("/api/auth/me")).json()
    assert me["email"] == "ana.nueva@test.es" and me["pending_email"] is None and me["email_verified"]
    assert any(
        m["Subject"] == "El email de tu cuenta de ObraMap ha cambiado" and m["To"] == "ana@test.es" for m in OUTBOX
    )
    fresh = new_client()
    assert (
        await fresh.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    ).status_code == 401
    assert (
        await fresh.post("/api/auth/login", json={"email": "ana.nueva@test.es", "password": "Secret123"})
    ).status_code == 200
    for c in (other, anon, fresh):
        await c.aclose()


async def test_cancelled_or_replaced_change_link_is_dead(client, db):
    await make_user(client)
    await age_tokens(db, 3)
    await client.post("/api/account/email", json={"email": "uno@test.es", "password": "Secret123"})
    first = mailed_token("uno@test.es")
    assert (await client.delete("/api/account/email")).json()["pending_email"] is None
    assert (await client.post("/api/auth/verify-email", json={"token": first})).status_code == 400
    await age_tokens(db, 3)
    await client.post("/api/account/email", json={"email": "dos@test.es", "password": "Secret123"})
    await age_tokens(db, 3)
    await client.post("/api/account/email", json={"email": "tres@test.es", "password": "Secret123"})
    assert (await client.post("/api/auth/verify-email", json={"token": mailed_token("dos@test.es")})).status_code == 400
    assert (
        await client.post("/api/auth/verify-email", json={"token": mailed_token("tres@test.es")})
    ).status_code == 200
    assert (await client.get("/api/auth/me")).json()["email"] == "tres@test.es"


async def test_typo_at_sign_up_fixed_by_changing_email(client, db):
    """Unconfirmed account with a mistyped address: «Cambiar email» → confirming the new one unlocks it."""
    await make_user(client, email="ana@tset.es", verified=False)
    OUTBOX.clear()
    await age_tokens(db, 3)
    r = await client.post("/api/account/email", json={"email": "ana@test.es", "password": "Secret123"})
    assert r.status_code == 200
    assert {m["To"] for m in OUTBOX} == {"ana@test.es"}  # nothing to the unproven (mistyped) address
    assert (await client.post("/api/auth/verify-email", json={"token": mailed_token("ana@test.es")})).status_code == 200
    me = (await client.get("/api/auth/me")).json()
    assert me["email"] == "ana@test.es" and me["email_verified"] is True


async def test_unverified_admin_email_is_not_admin(client, monkeypatch):
    """Someone registering the admin's address before the admin does gets nothing."""
    monkeypatch.setattr(settings, "ADMIN_EMAILS", ["boss@test.es"])
    await make_user(client, email="boss@test.es", verified=False)
    assert (await client.get("/api/auth/me")).json()["is_admin"] is False
    assert (await client.get("/api/admin/reports")).status_code == 403
    await client.post("/api/auth/verify-email", json={"token": mailed_token("boss@test.es")})
    assert (await client.get("/api/auth/me")).json()["is_admin"] is True
    assert (await client.get("/api/admin/reports")).status_code == 200


async def test_migration_marks_existing_accounts_verified():
    from pathlib import Path

    src = (Path(__file__).parents[1] / "alembic" / "versions" / "0014_email_verification_admin.py").read_text("utf-8")
    assert "UPDATE users SET email_verified_at = COALESCE(created_at, now()) WHERE deleted_at IS NULL" in src


async def test_unverified_account_reclaimed_after_24h(client, db):
    """Squatter registers victim's email and never confirms: within 24 h a second sign-up notifies the owner
    by email; after 24 h the real owner can overwrite the unverified account and the squatter's session dies."""
    squatter = new_client()
    await make_user(squatter, email="victim@test.es", name="Squatter", password="BadPassword1", verified=False)
    old_token = mailed_token("victim@test.es")
    OUTBOX.clear()

    # within 24 h: identical neutral 202 (no email-existence leak) + notification email to the real address
    r = await client.post(
        "/api/auth/register",
        json={"email": "victim@test.es", "password": "RealPassword1", "name": "Real Owner", "accept_terms": True},
    )
    assert r.status_code == 202 and "Te hemos enviado un email" in r.json()["message"]
    assert "set-cookie" not in r.headers
    assert any(
        "Alguien intentó registrarse con tu email" in m["Subject"] and m["To"] == "victim@test.es" for m in OUTBOX
    )

    # 25 h later: unconfirmed account is overwritten cleanly
    await db.execute(
        update(User)
        .where(User.email == "victim@test.es")
        .values(created_at=datetime.now(timezone.utc) - timedelta(hours=25))
    )
    await db.commit()
    OUTBOX.clear()

    r = await client.post(
        "/api/auth/register",
        json={"email": "victim@test.es", "password": "RealPassword1", "name": "Real Owner", "accept_terms": True},
    )
    assert r.status_code == 202
    assert (await squatter.get("/api/auth/me")).status_code == 401  # squatter's old session is dead
    assert (await squatter.post("/api/auth/verify-email", json={"token": old_token})).status_code == 400
    assert (
        await client.post("/api/auth/verify-email", json={"token": mailed_token("victim@test.es")})
    ).status_code == 200
    assert (
        await client.post("/api/auth/login", json={"email": "victim@test.es", "password": "RealPassword1"})
    ).status_code == 200
    me = (await client.get("/api/auth/me")).json()
    assert me["name"] == "Real Owner" and me["email_verified"] is True
    await squatter.aclose()


async def test_verified_account_never_overwritten_after_24h(client, db):
    await make_user(client, email="real@test.es", name="Real", verified=True)
    await db.execute(
        update(User)
        .where(User.email == "real@test.es")
        .values(created_at=datetime.now(timezone.utc) - timedelta(hours=48))
    )
    await db.commit()
    OUTBOX.clear()

    other = new_client()
    r = await other.post(
        "/api/auth/register",
        json={"email": "real@test.es", "password": "OtherPassword1", "name": "Attacker", "accept_terms": True},
    )
    assert r.status_code == 202 and "set-cookie" not in r.headers
    assert any("Alguien intentó registrarse con tu email" in m["Subject"] and m["To"] == "real@test.es" for m in OUTBOX)
    assert (await client.get("/api/auth/me")).json()["name"] == "Real"
    await other.aclose()


async def test_google_reclaims_unverified_account_after_24h(client, db, monkeypatch):
    from tests.test_auth import fake_google

    squatter = new_client()
    await make_user(squatter, email="gvictim@test.es", name="Squatter", verified=False)
    await db.execute(
        update(User)
        .where(User.email == "gvictim@test.es")
        .values(created_at=datetime.now(timezone.utc) - timedelta(hours=25))
    )
    await db.commit()

    fake_google(monkeypatch, {"sub": "g-reclaim", "email": "gvictim@test.es", "email_verified": True, "name": "Gina"})
    await client.get("/api/auth/google/login", params={"role": "client", "terms": 1})
    r = await client.get("/api/auth/google/callback")
    assert r.status_code == 200
    me = (await client.get("/api/auth/me")).json()
    assert me["name"] == "Gina" and me["has_google"] and not me["has_password"] and me["email_verified"]
    assert (await squatter.get("/api/auth/me")).status_code == 401
    await squatter.aclose()
