"""Password reset («¿Olvidaste tu contraseña?»): one-time 1 h hashed token, neutral 202 response,
rate limit, purpose isolation, revoking all sessions via token_version, reclaiming unverified accounts."""
import hashlib
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.models.user import EmailToken, User
from app.services.email import OUTBOX
from tests.conftest import mailed_token, make_user
from tests.test_jobs import new_client


def reset_token(to: str) -> str:
    to = to.strip().lower()
    for msg in reversed(OUTBOX):
        if msg["To"] == to:
            body = msg.get_body(("plain",)).get_content()
            m = re.search(r"restablecer\.html\?token=([\w-]+)", body)
            if m:
                return m.group(1)
    raise AssertionError(f"no password reset mail to {to}")


async def _clear_cooldown(db):
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db.execute(update(EmailToken).values(created_at=past))
    await db.commit()


async def test_reset_request_neutral_for_known_and_unknown_email(client, db):
    await make_user(client, email="ana@test.es")
    await _clear_cooldown(db)
    OUTBOX.clear()

    r_known = await client.post("/api/auth/password-reset/request", json={"email": "ANA@test.es"})
    r_ghost = await client.post("/api/auth/password-reset/request", json={"email": "ghost@test.es"})
    assert r_known.status_code == r_ghost.status_code == 202
    assert r_known.json() == r_ghost.json()

    mails = [m for m in OUTBOX if m["To"] == "ana@test.es"]
    assert len(mails) == 1 and mails[0]["Subject"] == "Restablece tu contraseña en ObraMap"
    assert "1 hora" in mails[0].get_body(("plain",)).get_content()
    assert not any(m["To"] == "ghost@test.es" for m in OUTBOX)

    tok = reset_token("ana@test.es")
    row = await db.scalar(select(EmailToken).where(EmailToken.purpose == "reset"))
    assert row and row.token_hash == hashlib.sha256(tok.encode()).hexdigest() and tok not in row.token_hash
    assert timedelta(minutes=55) < row.expires_at - row.created_at <= timedelta(hours=1, seconds=5)


async def test_reset_confirm_updates_password_revokes_sessions_and_works_once(client, db):
    await make_user(client, email="ana@test.es", password="OldPassword1")
    other_session = new_client()
    assert (await other_session.post("/api/auth/login",
                                     json={"email": "ana@test.es", "password": "OldPassword1"})).status_code == 200
    await _clear_cooldown(db)
    OUTBOX.clear()

    assert (await client.post("/api/auth/password-reset/request", json={"email": "ana@test.es"})).status_code == 202
    tok = reset_token("ana@test.es")

    # purpose isolation: a reset token cannot be used on /verify-email
    assert (await client.post("/api/auth/verify-email", json={"token": tok})).status_code == 400

    anon = new_client()
    r = await anon.post("/api/auth/password-reset/confirm", json={"token": tok, "new_password": "NewPassword2"})
    assert r.status_code == 200
    assert any("contraseña de ObraMap ha cambiado" in m["Subject"] and m["To"] == "ana@test.es" for m in OUTBOX)

    # all prior sessions are dead (token_version incremented)
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await other_session.get("/api/auth/me")).status_code == 401

    # one-time: reusing the token fails
    assert (await anon.post("/api/auth/password-reset/confirm",
                            json={"token": tok, "new_password": "AnotherPass3"})).status_code == 400

    # old password fails, new password works
    assert (await anon.post("/api/auth/login",
                            json={"email": "ana@test.es", "password": "OldPassword1"})).status_code == 401
    assert (await anon.post("/api/auth/login",
                            json={"email": "ana@test.es", "password": "NewPassword2"})).status_code == 200
    await other_session.aclose()
    await anon.aclose()


async def test_reset_expired_token_returns_410_and_verify_token_rejected(client, db):
    await make_user(client, email="ana@test.es", verified=False)
    verify_tok = mailed_token("ana@test.es")
    # purpose isolation: a verify token cannot reset a password
    assert (await client.post("/api/auth/password-reset/confirm",
                              json={"token": verify_tok, "new_password": "NewPassword2"})).status_code == 400

    await _clear_cooldown(db)
    await client.post("/api/auth/password-reset/request", json={"email": "ana@test.es"})
    tok = reset_token("ana@test.es")
    await db.execute(update(EmailToken).where(EmailToken.purpose == "reset").values(
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    await db.commit()

    r = await client.post("/api/auth/password-reset/confirm", json={"token": tok, "new_password": "NewPassword2"})
    assert r.status_code == 410


async def test_reset_reclaims_unverified_and_unlocks_account(client, db):
    """If a squatter registered victim's email (<24 h) or locked it out, password reset via email proves
    ownership: confirms the address, unlocks the account, and kills the squatter's session."""
    squatter = new_client()
    await make_user(squatter, email="victim@test.es", password="BadPassword1", verified=False)
    for _ in range(5):
        await client.post("/api/auth/login", json={"email": "victim@test.es", "password": "wrong"})
    await _clear_cooldown(db)
    OUTBOX.clear()

    assert (await client.post("/api/auth/password-reset/request", json={"email": "victim@test.es"})).status_code == 202
    tok = reset_token("victim@test.es")
    assert (await client.post("/api/auth/password-reset/confirm",
                              json={"token": tok, "new_password": "OwnerPassword1"})).status_code == 200

    assert (await squatter.get("/api/auth/me")).status_code == 401
    r = await client.post("/api/auth/login", json={"email": "victim@test.es", "password": "OwnerPassword1"})
    assert r.status_code == 200 and r.json()["email_verified"] is True
    await squatter.aclose()


async def test_reset_rate_limit_per_ip(client):
    codes = [(await client.post("/api/auth/password-reset/request",
                                json={"email": f"u{i}@test.es"})).status_code
             for i in range(6)]
    assert codes == [202, 202, 202, 202, 202, 429]
