"""«Mi cuenta»: terms consent, «Recordarme», email settings, data export, account deletion, JWT revocation
(HTTP + WebSocket), and IDOR on the new endpoints."""
import json

import jwt
import pytest
from sqlalchemy import select, update
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.main import app
from app.models.conversation import Message
from app.models.payment import Payment
from app.models.user import ConsentLog, RevokedToken, User
from tests.conftest import make_job, make_pro, make_user, quote
from tests.test_jobs import new_client
from tests.test_messages import ORIGIN, _register
from tests.test_payments import fake_stripe, pay, scenario  # noqa: F401  (autouse Stripe mock)

COOKIE = settings.COOKIE_NAME


def claims(c):
    return jwt.decode(c.cookies[COOKIE], settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])


# ── sign-up consent + «Recordarme» ──
async def test_register_requires_terms_and_records_version(client, db):
    body = {"email": "t@test.es", "password": "Secret123", "name": "Teo"}
    r = await client.post("/api/auth/register", json=body)
    assert r.status_code == 422 and "Términos" in r.text
    r = await client.post("/api/auth/register", json={**body, "accept_terms": True})
    assert r.status_code == 202
    u = await db.scalar(select(User).where(User.email == "t@test.es"))
    assert u.newsletter is False
    assert u.terms_version == settings.TERMS_VERSION and u.terms_accepted_at is not None
    assert u.notify_messages and u.notify_reminders  # on by default


async def test_newsletter_is_opt_in(client, db):
    r = await client.post("/api/auth/register", json={"email": "n@test.es", "password": "Secret123", "name": "Nn",
                                                      "accept_terms": True, "newsletter": True})
    assert r.status_code == 202
    u = await db.scalar(select(User).where(User.email == "n@test.es"))
    assert u.newsletter is True


async def test_remember_me_cookie_lifetime(client):
    r = await client.post("/api/auth/register", json={"email": "r@test.es", "password": "Secret123", "name": "Rr",
                                                      "accept_terms": True})
    assert r.status_code == 202 and "set-cookie" not in r.headers
    r = await client.post("/api/auth/login", json={"email": "r@test.es", "password": "Secret123", "remember": False})
    sc = r.headers["set-cookie"].lower()
    assert "max-age" not in sc and "expires" not in sc  # browser-session cookie
    assert claims(client)["exp"] - claims(client)["iat"] == settings.JWT_EXPIRE_MINUTES * 60
    r = await client.post("/api/auth/login", json={"email": "r@test.es", "password": "Secret123", "remember": True})
    assert f"max-age={settings.REMEMBER_DAYS * 86400}" in r.headers["set-cookie"].lower()
    assert claims(client)["exp"] - claims(client)["iat"] == settings.REMEMBER_DAYS * 86400
    # a role change re-issues the cookie with the same lifetime
    r = await client.patch("/api/auth/me", json={"role": "contractor"})
    assert f"max-age={settings.REMEMBER_DAYS * 86400}" in r.headers["set-cookie"].lower()


async def test_notification_settings(client):
    await make_user(client)
    r = await client.patch("/api/auth/me", json={"notify_messages": False})
    assert r.json()["notify_messages"] is False and r.json()["notify_reminders"] is True
    assert (await client.patch("/api/auth/me", json={"notify_reminders": None})).status_code == 422


# ── JWT revocation ──
async def test_logout_revokes_only_this_token(client, db):
    await make_user(client)
    await client.post("/api/auth/logout")  # make_user's cookie
    other = new_client()
    await other.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    stolen = client.cookies[COOKIE]
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert await db.scalar(select(RevokedToken.jti).where(RevokedToken.jti == jwt.decode(
        stolen, options={"verify_signature": False})["jti"]))
    client.cookies.set(COOKIE, stolen)  # the old token replayed after «Cerrar sesión»
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await other.get("/api/auth/me")).status_code == 200  # the other device stays logged in
    await other.aclose()


async def test_logout_all_and_password_change_kill_every_session(client):
    await make_user(client)
    other = new_client()
    await other.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    old = other.cookies[COOKIE]
    r = await client.post("/api/auth/password", json={"current_password": "Secret123", "new_password": "Nuevo1234"})
    assert r.status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 200  # this browser got a fresh cookie
    assert (await other.get("/api/auth/me")).status_code == 401
    assert (await client.post("/api/auth/password", json={"current_password": "bad", "new_password": "x" * 8})
            ).status_code == 403
    # logout-all: this device too
    await other.post("/api/auth/login", json={"email": "ana@test.es", "password": "Nuevo1234"})
    assert (await client.post("/api/auth/logout-all")).status_code == 204
    assert (await other.get("/api/auth/me")).status_code == 401
    client.cookies.set(COOKIE, old)
    assert (await client.get("/api/auth/me")).status_code == 401
    await other.aclose()


def test_ws_closed_on_logout_and_old_token_refused():
    tc = TestClient(app)
    _register(tc, "wsr@test.es")
    token = tc.cookies[COOKIE]
    with tc.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert tc.post("/api/auth/logout").status_code == 204
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401
    replay = TestClient(app)
    replay.cookies.set(COOKIE, token)
    with pytest.raises(WebSocketDisconnect):
        with replay.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
            ws.receive_json()


def test_ws_closed_on_logout_all():
    tc, phone = TestClient(app), TestClient(app)
    _register(tc, "wsa@test.es")
    assert phone.post("/api/auth/login", json={"email": "wsa@test.es", "password": "Secret123"}).status_code == 200
    with phone.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert tc.post("/api/auth/logout-all").status_code == 204
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401


# ── «Descargar mis datos» ──
async def test_export_contains_own_data_only(client, db):
    me = await make_user(client, name="Ana López")
    client.cookies.set("obramap_consent", "v%3D" + settings.COOKIE_POLICY_VERSION + "%26t%3D1795900000%26c%3D")
    await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    job = await make_job(client, contact_phone="600111222")
    pro = new_client()
    pro_me = await make_pro(pro, email="jordi@test.es", name="Jordi Secreto")
    await quote(pro, job["id"], msg="Mensaje privado del profesional 123")
    cid = (await client.post("/api/conversations", json={"contractor_id": pro_me["id"], "job_id": job["id"]})).json()["id"]
    await client.post(f"/api/conversations/{cid}/messages", json={"text": "Hola, soy Ana"})
    await pro.post(f"/api/conversations/{cid}/messages", json={"text": "Respuesta ajena de Jordi"})

    r = await client.get("/api/account/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    raw = r.text
    data = json.loads(raw)
    assert data["cuenta"]["email"] == "ana@test.es" and data["obras_publicadas"][0]["telefono_contacto"] == "600111222"
    assert data["conversaciones"][0]["con"] == "Usuario"
    assert [m["texto"] for m in data["conversaciones"][0]["mis_mensajes"]] == ["Hola, soy Ana"]
    assert data["presupuestos_recibidos"][0]["profesional"] == "Usuario"
    assert len(data["consentimientos_cookies"]) == 1
    u = await db.get(User, me["id"])
    for secret in ("password", "hash", u.password_hash, "jordi@test.es", "Jordi Secreto", "Respuesta ajena",
                   "Mensaje privado del profesional", "acct_", "cs_test", "pi_", "token", '"id"', "google_sub"):
        assert secret not in raw, secret
    await pro.aclose()


async def test_export_has_no_stripe_ids_and_is_rate_limited(client, db):
    job, pro = await scenario(client, db)
    await pay(client, job)
    raw = (await client.get("/api/account/export")).text
    assert '"pagos"' in raw and "pi_1" not in raw and "cs_test_1" not in raw and "ch_1" not in raw
    codes = [(await client.get("/api/account/export")).status_code for _ in range(5)]
    assert codes[-1] == 429
    assert (await new_client().get("/api/account/export")).status_code == 401
    await pro.aclose()


# ── «Eliminar mi cuenta» ──
async def test_delete_password_account_anonymises_and_kills_sessions(client, db):
    me = await make_user(client, name="Ana López")
    await client.post("/api/consent", json={"version": settings.COOKIE_POLICY_VERSION, "categories": []})
    job = await make_job(client)  # open job, no payment → removed
    pro = new_client()
    pro_me = await make_pro(pro)
    cid = (await client.post("/api/conversations", json={"contractor_id": pro_me["id"]})).json()["id"]
    await client.post(f"/api/conversations/{cid}/messages", json={"text": "mi teléfono es secreto"})
    other = new_client()
    await other.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})

    assert (await client.post("/api/account/delete", json={"password": "wrong"})).status_code == 403
    r = await client.post("/api/account/delete", json={"password": "Secret123"})
    assert r.status_code == 204
    u = await db.get(User, me["id"])
    await db.refresh(u)
    assert u.email == f"deleted-{me['id']}@deleted.invalid" and u.name == "Usuario eliminado"
    assert u.password_hash is None and not u.is_active and u.deleted_at and not u.notify_messages
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await other.get("/api/auth/me")).status_code == 401
    assert (await client.get(f"/api/jobs/{job['id']}")).status_code == 404
    texts = (await db.scalars(select(Message.body).where(Message.sender_id == me["id"]))).all()
    assert texts == ["Mensaje eliminado"]
    assert (await db.scalars(select(ConsentLog.user_id))).all() == [None]
    # the address can register again (new person, new account); no mail goes to the old one
    assert (await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
            ).status_code == 401
    await pro.aclose(), await other.aclose()


async def test_delete_google_account_needs_word(client, db):
    me = await make_user(client)
    await db.execute(update(User).where(User.id == me["id"]).values(password_hash=None, google_sub="g-1"))
    await db.commit()
    assert (await client.post("/api/account/delete", json={"confirm": "borrar"})).status_code == 403
    assert (await client.post("/api/account/delete", json={"confirm": "eliminar"})).status_code == 204


async def test_delete_blocked_while_money_is_held_or_disputed(client, db):
    job, pro = await scenario(client, db)
    await pay(client, job)  # held
    for c in (client, pro):
        r = await c.post("/api/account/delete", json={"password": "Secret123"})
        assert r.status_code == 409 and "obra pagada" in r.text
    # open in-app dispute after "done"
    assert (await pro.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 200
    assert (await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "No terminó el baño"})
            ).status_code == 200
    assert (await client.post("/api/account/delete", json={"password": "Secret123"})).status_code == 409
    await pro.aclose()


async def test_delete_after_finished_deal_keeps_payment_anonymous(client, db):
    job, pro = await scenario(client, db)
    p = await pay(client, job)
    await db.execute(update(Payment).where(Payment.id == p["id"]).values(status="released", transfer_id="tr_1"))
    await db.commit()
    me = (await client.get("/api/auth/me")).json()
    assert (await client.post("/api/account/delete", json={"password": "Secret123"})).status_code == 204
    row = await db.get(Payment, p["id"])
    await db.refresh(row)
    assert row.client_id == me["id"] and row.amount_cents == 123456  # accounting record kept
    from app.models.job import Job
    j = await db.get(Job, job["id"])
    await db.refresh(j)
    assert j.contact_phone is None and j.description == ""
    await pro.aclose()


async def test_deleted_contractor_disappears_from_search(client):
    pro = new_client()
    me = await make_pro(pro)
    assert (await pro.post("/api/account/delete", json={"password": "Secret123"})).status_code == 204
    assert (await client.get(f"/api/contractors/{me['id']}")).status_code == 404
    assert (await client.get("/api/contractors")).json() == []
    await pro.aclose()


async def test_new_endpoints_need_auth_and_act_only_on_self(client, db):
    for method, url in (("GET", "/api/account/export"), ("POST", "/api/account/delete"),
                        ("POST", "/api/auth/logout-all"), ("POST", "/api/auth/password")):
        assert (await new_client().request(method, url, json={} if method == "POST" else None)).status_code == 401
    victim = new_client()
    v = await make_user(victim, email="victim@test.es")
    await make_user(client, email="eve@test.es", name="Eve")
    # no id in the API: extra fields are ignored, Eve deletes/exports only herself
    raw = (await client.get("/api/account/export", params={"user_id": v["id"]})).text
    assert "victim@test.es" not in raw
    assert (await client.post("/api/account/delete", json={"password": "Secret123", "user_id": v["id"]})
            ).status_code == 204
    assert (await victim.get("/api/auth/me")).status_code == 200
    await victim.aclose()


async def test_worker_purges_expired_revocations_and_old_consents(client, db):
    from datetime import datetime, timedelta, timezone
    from app.services import chat
    now = datetime.now(timezone.utc)
    db.add_all([RevokedToken(jti="old", expires_at=now - timedelta(minutes=1)),
                RevokedToken(jti="live", expires_at=now + timedelta(hours=1)),
                ConsentLog(policy_version="x", categories=[], consented_at=now,
                           created_at=now - timedelta(days=settings.CONSENT_LOG_RETENTION_DAYS + 1))])
    await db.commit()
    await chat.purge_old_consents()
    assert (await db.scalars(select(RevokedToken.jti))).all() == ["live"]
    assert (await db.scalars(select(ConsentLog.id))).all() == []
