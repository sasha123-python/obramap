"""Moderation & admin.html tests:
- reports from profile, chat, job (all 6 reasons, self-report blocked, IDOR on chat, rate limit)
- admin access control (only verified ADMIN_EMAILS; unverified/non-admin/anon → 401/403)
- self-warn / self-ban blocked
- read-only chat view written to append-only journal (DB trigger refuses UPDATE/DELETE)
- warnings 1 & 2 → email + active_warnings banner in /auth/me; 3rd → automatic permanent ban
- revoke warning decrements count & removes banner
- direct ban / unban require re-auth (password or CONFIRMAR for Google-only admin)
- ban enforcement: HTTP + WS sessions revoked immediately, account anonymised (only an HMAC of the e-mail kept),
  re-register / Google / e-mail change blocked, jobs hidden (404 + absent from lists) but kept in DB
- worker purge: warnings & reports older than 2 years deleted, ban and admin journal stay
- user search by name/email & filters (all / warned / banned)
"""

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import google as google_api
from app.core.config import settings
from app.core.security import ban_email_hash
from app.main import app
from app.models.job import Job
from app.models.moderation import AdminAction, Report
from app.models.user import User
from app.services.email import OUTBOX
from tests.conftest import make_job, make_pro, make_user
from tests.test_jobs import new_client
from tests.test_messages import ORIGIN, _register, start

ADMIN_EMAIL = "admin@obramap.es"


@pytest.fixture(autouse=True)
def _admin_email(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", [ADMIN_EMAIL])


async def make_admin(verified=True):
    c = new_client()
    u = await make_user(c, email=ADMIN_EMAIL, name="Admin Boss", verified=verified)
    return c, u


# ── reporting (profile / job / chat + IDOR + rate limit) ──
async def test_reports_from_profile_job_and_chat_with_idor_and_rate_limit(client, db):
    me = await make_user(client, name="Ana Cliente")
    job = await make_job(client)
    pro = new_client()
    pro_me = await make_pro(pro, email="pro@test.es", name="Jordi Pro")
    conv = await start(client, contractor_id=pro_me["id"], job_id=job["id"], text="Hola Jordi")
    await pro.post(f"/api/conversations/{conv['id']}/messages", json={"text": "Hola Ana"})

    # self-reporting is refused
    assert (
        await client.post(
            "/api/reports",
            json={
                "target_type": "job",
                "target_id": job["id"],
                "reason": "spam_scam",
                "comment": "Me denuncio solo",
            },
        )
    ).status_code == 400
    assert (
        await pro.post(
            "/api/reports",
            json={
                "target_type": "profile",
                "target_id": pro_me["id"],
                "reason": "other",
                "comment": "Me denuncio solo",
            },
        )
    ).status_code == 400

    # IDOR: outsider cannot report someone else's chat
    eve = new_client()
    await make_user(eve, email="eve@test.es", name="Eve")
    assert (
        await eve.post(
            "/api/reports",
            json={
                "target_type": "chat",
                "target_id": conv["id"],
                "reason": "abusive",
                "comment": "Chat ajeno",
            },
        )
    ).status_code == 404

    # valid reports on all 3 targets
    r1 = await client.post(
        "/api/reports",
        json={
            "target_type": "profile",
            "target_id": pro_me["id"],
            "reason": "no_show",
            "comment": "No vino a la cita",
        },
    )
    assert r1.status_code == 201
    r2 = await client.post(
        "/api/reports",
        json={
            "target_type": "chat",
            "target_id": conv["id"],
            "reason": "abusive",
            "comment": "Mensajes ofensivos",
        },
    )
    assert r2.status_code == 201
    r3 = await pro.post(
        "/api/reports",
        json={
            "target_type": "job",
            "target_id": job["id"],
            "reason": "no_payment",
            "comment": "No pagó el trabajo",
        },
    )
    assert r3.status_code == 201

    # rate limit: client already made 1 self-report + 2 valid reports = 3 hits; 2 more succeed (5/h), 6th gets 429
    for i in range(2):
        assert (
            await client.post(
                "/api/reports",
                json={
                    "target_type": "profile",
                    "target_id": pro_me["id"],
                    "reason": "other",
                    "comment": f"Motivo extra {i}",
                },
            )
        ).status_code == 201
    assert (
        await client.post(
            "/api/reports",
            json={
                "target_type": "profile",
                "target_id": pro_me["id"],
                "reason": "other",
                "comment": "Spam de denuncias",
            },
        )
    ).status_code == 429

    # admin sees them in the queue
    adm, _ = await make_admin()
    summary = (await adm.get("/api/admin/summary")).json()
    assert summary["open"] == 5
    lst = (await adm.get("/api/admin/reports", params={"filter": "open"})).json()
    assert lst["stats"]["open_reports"] == 5 and len(lst["items"]) == 5
    assert me["id"] in {x["reporter"]["id"] for x in lst["items"]}

    for c in (pro, eve, adm):
        await c.aclose()


# ── admin access control & self-sanction guard ──
async def test_admin_access_requires_verified_admin_email(client):
    await make_user(client, email="normal@test.es", name="Normal")
    unver_adm, _ = await make_admin(verified=False)
    anon = new_client()

    for c, code in ((anon, 401), (client, 403), (unver_adm, 403)):
        assert (await c.get("/api/admin/summary")).status_code == code
        assert (await c.get("/api/admin/reports")).status_code == code
        assert (await c.get("/api/admin/users")).status_code == code
        assert (await c.get("/api/admin/actions")).status_code == code
    assert (await unver_adm.get("/api/auth/me")).json()["is_admin"] is False
    await unver_adm.aclose()
    await anon.aclose()


async def test_admin_cannot_warn_or_ban_self(client):
    adm, adm_me = await make_admin()
    assert (await adm.get("/api/auth/me")).json()["is_admin"] is True
    assert (
        await adm.post(
            f"/api/admin/users/{adm_me['id']}/warn",
            json={
                "reason": "other",
                "comment": "Auto advertencia",
            },
        )
    ).status_code == 400
    assert (
        await adm.post(
            f"/api/admin/users/{adm_me['id']}/ban",
            json={
                "reason": "other",
                "comment": "Auto baneo",
                "password": "Secret123",
            },
        )
    ).status_code == 400
    await adm.aclose()


# ── warnings 1, 2, revoke, auto-ban on 3 + append-only journal ──
async def test_warnings_banner_revoke_and_autoban_on_third(client, db):
    await make_user(client, name="Ana Cliente")
    job = await make_job(client)
    pro = new_client()
    pro_me = await make_pro(pro, email="badpro@test.es", name="Mal Profesional")
    conv = await start(client, contractor_id=pro_me["id"], job_id=job["id"], text="¿Dónde estás?")
    await pro.post(f"/api/conversations/{conv['id']}/messages", json={"text": "No voy a ir"})

    rep_id = (
        await client.post(
            "/api/reports",
            json={
                "target_type": "chat",
                "target_id": conv["id"],
                "reason": "no_show",
                "comment": "No se presentó dos veces",
            },
        )
    ).json()["id"]

    adm, _ = await make_admin()

    # read-only chat inspection is logged to admin_actions
    msgs = (await adm.get(f"/api/admin/reports/{rep_id}/messages")).json()
    assert len(msgs) == 2 and msgs[1]["body"] == "No voy a ir"
    actions = (await adm.get("/api/admin/actions")).json()
    assert actions[0]["action"] == "view_chat" and actions[0]["report_id"] == rep_id

    # Warning 1 → email + banner in /auth/me
    OUTBOX.clear()
    r1 = await adm.post(
        f"/api/admin/users/{pro_me['id']}/warn",
        json={
            "reason": "no_show",
            "comment": "Primera falta grave",
            "report_id": rep_id,
        },
    )
    assert r1.status_code == 200 and r1.json()["user"]["warnings_count"] == 1 and r1.json()["user"]["banned_at"] is None
    assert any("Advertencia 1 de 3" in m["Subject"] and m["To"] == "badpro@test.es" for m in OUTBOX)
    me_pro = (await pro.get("/api/auth/me")).json()
    assert me_pro["warnings_count"] == 1 and me_pro["active_warnings"][0]["reason"] == "no_show"
    # report was marked resolved
    assert (await adm.get(f"/api/admin/reports/{rep_id}")).json()["row"]["status"] == "resolved"

    # Warning 2 → email + banner shows 2 of 3
    OUTBOX.clear()
    r2 = await adm.post(
        f"/api/admin/users/{pro_me['id']}/warn",
        json={
            "reason": "bad_work",
            "comment": "Segunda falta",
        },
    )
    assert r2.status_code == 200 and r2.json()["user"]["warnings_count"] == 2
    assert any("Advertencia 2 de 3" in m["Subject"] for m in OUTBOX)
    w2_id = r2.json()["warnings"][0]["id"]

    # Revoke warning 2 (mistake) → back to 1
    rev = await adm.post(f"/api/admin/warnings/{w2_id}/revoke", json={"comment": "Error de identificación"})
    assert rev.status_code == 200 and rev.json()["user"]["warnings_count"] == 1
    assert (await pro.get("/api/auth/me")).json()["warnings_count"] == 1
    assert (await adm.post(f"/api/admin/warnings/{w2_id}/revoke", json={"comment": "Otra vez"})).status_code == 409

    # Warning 2 again, then Warning 3 → automatic permanent ban!
    assert (
        await adm.post(
            f"/api/admin/users/{pro_me['id']}/warn",
            json={
                "reason": "abusive",
                "comment": "Insultos en el chat",
            },
        )
    ).json()["user"]["warnings_count"] == 2
    OUTBOX.clear()
    r3 = await adm.post(
        f"/api/admin/users/{pro_me['id']}/warn",
        json={
            "reason": "spam_scam",
            "comment": "Estafa reiterada",
        },
    )
    assert (
        r3.status_code == 200
        and r3.json()["user"]["warnings_count"] == 3
        and r3.json()["user"]["banned_at"] is not None
    )
    assert any("suspendida" in m["Subject"].lower() and m["To"] == "badpro@test.es" for m in OUTBOX)

    # HTTP session revoked immediately; the address is gone, so login gives the generic 401 either way
    assert (await pro.get("/api/auth/me")).status_code == 401
    for pw in ("Secret123", "wrong"):
        assert (await pro.post("/api/auth/login", json={"email": "badpro@test.es", "password": pw})).status_code == 401
    # re-registration blocked, also with other case / spaces
    for addr in ("badpro@test.es", "  BadPro@TEST.es "):
        reg_r = await pro.post(
            "/api/auth/register",
            json={
                "email": addr,
                "password": "NewPassword123",
                "name": "Clone",
                "accept_terms": True,
            },
        )
        assert reg_r.status_code == 403 and "suspendida" in reg_r.text.lower()
    # contractor profile removed; the user row keeps only the ban and the e-mail HMAC
    assert (await client.get(f"/api/contractors/{pro_me['id']}")).status_code == 404
    assert (await client.get("/api/contractors")).json() == []
    db.expire_all()
    u = await db.get(User, pro_me["id"])
    assert u.banned_at is not None and u.name == "Usuario suspendido" and u.email.endswith("@deleted.invalid")
    assert u.password_hash is None and u.phone is None and u.google_sub is None and not u.is_active
    assert u.banned_email_hash == ban_email_hash("badpro@test.es") and "badpro" not in u.banned_email_hash

    # append-only journal trigger refuses UPDATE and DELETE
    with pytest.raises(DBAPIError):
        await db.execute(delete(AdminAction))
    await db.rollback()

    for c in (pro, adm):
        await c.aclose()


# ── direct ban / unban (with re-auth), hiding client jobs, Google re-registration blocked, user search ──
async def test_direct_ban_unban_hides_jobs_blocks_google_and_search_filters(client, db, monkeypatch):
    bad = new_client()
    bad_me = await make_user(bad, email="badclient@test.es", name="Carlos Malo")
    job = await make_job(bad, title="Anuncio sospechoso")
    await db.execute(update(User).where(User.id == bad_me["id"]).values(google_sub="gsub-banned-1"))
    await db.commit()

    adm, _ = await make_admin()

    # ban requires correct password
    assert (
        await adm.post(
            f"/api/admin/users/{bad_me['id']}/ban",
            json={
                "reason": "spam_scam",
                "comment": "Estafa grave",
                "password": "wrong",
            },
        )
    ).status_code == 403

    ban_r = await adm.post(
        f"/api/admin/users/{bad_me['id']}/ban",
        json={
            "reason": "spam_scam",
            "comment": "Estafa grave confirmada",
            "password": "Secret123",
        },
    )
    assert ban_r.status_code == 200 and ban_r.json()["user"]["banned_at"] is not None

    # job is hidden from list & detail, but still exists in DB as evidence
    assert (await client.get("/api/jobs")).json() == []
    assert (await client.get(f"/api/jobs/{job['id']}")).status_code == 404
    assert await db.get(Job, job["id"]) is not None

    # personal data anonymised, Google link dropped; Google sign-in with the same e-mail is blocked (403)
    db.expire_all()
    u = await db.get(User, bad_me["id"])
    assert u.google_sub is None and u.email == f"banned-{u.id}@deleted.invalid" and u.name == "Usuario suspendido"

    async def fake_token_email(_req):
        return {
            "userinfo": {"sub": "brand-new-sub", "email": "badclient@test.es", "email_verified": True, "name": "Clone"}
        }

    monkeypatch.setattr(google_api.oauth.google, "authorize_access_token", fake_token_email)
    g2 = await client.get("/api/auth/google/callback")
    assert g2.status_code == 403 and "suspendida" in g2.text.lower()

    # admin search & filters (warned / banned)
    for q in ("BadClient@test.es", "suspendido"):  # exact address via the HMAC, or the anonymised name
        banned_list = (await adm.get("/api/admin/users", params={"filter": "banned", "q": q})).json()
        assert [u["id"] for u in banned_list] == [bad_me["id"]]
    assert (await adm.get("/api/admin/users", params={"filter": "banned", "q": "carlos"})).json() == []
    assert (await adm.get("/api/admin/users", params={"filter": "warned"})).json() == []

    # unban requires confirmation too; it drops the hash, so the person may sign up again,
    # but the anonymised account (and its hidden jobs) does not come back
    assert (
        await adm.post(
            f"/api/admin/users/{bad_me['id']}/unban",
            json={
                "comment": "Revisado y aceptado",
                "password": "wrong",
            },
        )
    ).status_code == 403
    unban_r = await adm.post(
        f"/api/admin/users/{bad_me['id']}/unban",
        json={
            "comment": "Revisado y aceptado",
            "password": "Secret123",
        },
    )
    assert unban_r.status_code == 200 and unban_r.json()["user"]["banned_at"] is None
    db.expire_all()
    assert (await db.get(User, bad_me["id"])).banned_email_hash is None
    assert (
        await bad.post("/api/auth/login", json={"email": "badclient@test.es", "password": "Secret123"})
    ).status_code == 401
    assert (await client.get(f"/api/jobs/{job['id']}")).status_code == 404
    assert (
        await bad.post(
            "/api/auth/register",
            json={
                "email": "badclient@test.es",
                "password": "NewPassword123",
                "name": "Carlos",
                "accept_terms": True,
            },
        )
    ).status_code == 202
    new_id = await db.scalar(select(User.id).where(User.email == "badclient@test.es"))
    assert new_id and new_id != bad_me["id"]

    await bad.aclose()
    await adm.aclose()


def test_ws_closed_immediately_on_ban():
    adm_tc, victim_tc = TestClient(app), TestClient(app)
    _register(adm_tc, ADMIN_EMAIL, name="Admin Boss")
    victim = _register(victim_tc, "wsban@test.es", name="WS Victim")
    with victim_tc.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "hello"
        r = adm_tc.post(
            f"/api/admin/users/{victim['id']}/ban",
            json={
                "reason": "abusive",
                "comment": "Baneo inmediato en chat",
                "password": "Secret123",
            },
        )
        assert r.status_code == 200
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401


# ── ban privacy: HMAC of the e-mail only, e-mail change blocked, messages & jobs ──
def test_ban_email_hash_is_normalised_keyed_hmac(monkeypatch):
    import hashlib

    h = ban_email_hash("  Mal@Test.ES ")
    assert h == ban_email_hash("mal@test.es") and len(h) == 64
    assert h != hashlib.sha256(b"mal@test.es").hexdigest()  # not a plain hash: needs the secret
    monkeypatch.setattr(settings, "BAN_HASH_SECRET", "x" * 40)
    assert ban_email_hash("mal@test.es") != h


async def test_ban_anonymises_messages_keeps_job_and_blocks_email_change(client, db):
    from app.models.conversation import Message

    await make_user(client, name="Ana Cliente")
    job = await make_job(client)
    pro = new_client()
    pro_me = await make_pro(pro, email="spam@test.es", name="Spam Pro", phone="+34600111222")
    conv = await start(client, contractor_id=pro_me["id"], job_id=job["id"], text="Hola")
    await pro.post(f"/api/conversations/{conv['id']}/messages", json={"text": "Págame por adelantado"})
    adm, _ = await make_admin()
    OUTBOX.clear()
    assert (
        await adm.post(
            f"/api/admin/users/{pro_me['id']}/ban",
            json={
                "reason": "spam_scam",
                "comment": "Estafa confirmada",
                "password": "Secret123",
            },
        )
    ).status_code == 200
    # the ban notice still reaches the real address, though the row no longer holds it
    assert any(m["To"] == "spam@test.es" for m in OUTBOX)
    bodies = (await db.scalars(select(Message.body).where(Message.sender_id == pro_me["id"]))).all()
    assert bodies and all("adelantado" not in b for b in bodies)
    # the client's own job is untouched
    assert (await client.get(f"/api/jobs/{job['id']}")).status_code == 200
    # nobody can move an account onto the banned address
    r = await client.post("/api/account/email", json={"email": "Spam@Test.es", "password": "Secret123"})
    assert r.status_code == 409
    for c in (pro, adm):
        await c.aclose()


async def test_worker_purges_moderation_older_than_two_years_keeps_ban_and_journal(client, db):
    from datetime import datetime, timedelta, timezone
    from app.models.moderation import UserWarning
    from app.services.chat import purge_old_moderation

    await make_user(client, name="Ana Cliente")
    job = await make_job(client)
    pro = new_client()
    pro_me = await make_pro(pro, email="old@test.es", name="Viejo Pro")
    reps = []
    for txt in ("Denuncia antigua", "Denuncia reciente"):
        reps.append(
            (
                await client.post(
                    "/api/reports",
                    json={
                        "target_type": "profile",
                        "target_id": pro_me["id"],
                        "reason": "other",
                        "comment": txt,
                    },
                )
            ).json()["id"]
        )
    adm, _ = await make_admin()
    for i, rep in enumerate(reps):
        assert (
            await adm.post(
                f"/api/admin/users/{pro_me['id']}/warn",
                json={
                    "reason": "other",
                    "comment": f"Aviso {i}",
                    "report_id": rep,
                },
            )
        ).status_code == 200
    old = datetime.now(timezone.utc) - timedelta(days=2 * 365 + 1)
    await db.execute(update(Report).where(Report.id == reps[0]).values(created_at=old))
    first_w = await db.scalar(select(func.min(UserWarning.id)).where(UserWarning.user_id == pro_me["id"]))
    await db.execute(update(UserWarning).where(UserWarning.id == first_w).values(created_at=old))
    await db.commit()
    journal_before = await db.scalar(select(func.count(AdminAction.id)))

    assert await purge_old_moderation() == (1, 1)
    db.expire_all()
    assert await db.get(Report, reps[0]) is None and await db.get(Report, reps[1]) is not None
    assert (await db.get(User, pro_me["id"])).warnings_count == 1
    assert await db.scalar(select(func.count(AdminAction.id))) == journal_before
    assert await db.scalar(select(func.count(AdminAction.id)).where(AdminAction.report_id == reps[0])) >= 1

    # a ban is its own flag: old warnings disappearing does not lift it
    assert (
        await adm.post(
            f"/api/admin/users/{pro_me['id']}/ban",
            json={
                "reason": "other",
                "comment": "Baneo definitivo",
                "password": "Secret123",
            },
        )
    ).status_code == 200
    await db.execute(update(UserWarning).values(created_at=old))
    await db.commit()
    assert (await purge_old_moderation())[0] == 1
    db.expire_all()
    u = await db.get(User, pro_me["id"])
    assert u.banned_at is not None and u.warnings_count == 0 and u.banned_email_hash
    for c in (pro, adm):
        await c.aclose()
