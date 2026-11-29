"""Mail: Brevo provider (mocked HTTP), retries, templates (HTML + text + settings link), opt-out, deleted
accounts, rate limit of chat emails."""
import logging
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import update

from app.core.config import settings
from app.models.job import Job
from app.models.user import User
from app.services import email as em
from app.services import notifications as n
from app.services.email import OUTBOX
from tests.conftest import make_job, make_pro, make_user, quote
from tests.test_jobs import new_client
from tests.test_payments import fake_stripe, pay, scenario  # noqa: F401  (autouse Stripe mock)

KEY = "xkeysib-" + "a" * 64 + "-TESTKEY"


@pytest.fixture
def brevo(monkeypatch):
    """EMAIL_PROVIDER=brevo with a fake HTTP layer; `responses` is the status sequence to return."""
    sent, state = [], {"responses": [201]}
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "brevo")
    monkeypatch.setattr(settings, "BREVO_API_KEY", KEY)
    monkeypatch.setattr(settings, "SMTP_FROM", "ObraMap <owner@gmail.com>")
    monkeypatch.setattr(settings, "SMTP_REPLY_TO", "owner@gmail.com")
    monkeypatch.setattr(settings, "EMAIL_RETRY_PAUSE_S", 0)

    def fake_post(url, json=None, headers=None, timeout=None):
        sent.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        code = state["responses"].pop(0) if state["responses"] else 201
        if code == "timeout":
            raise httpx.ConnectTimeout("timed out")
        return httpx.Response(code, json={"messageId": "<1@brevo>"} if code < 300 else {"message": "bad"})
    monkeypatch.setattr(em.httpx, "post", fake_post)
    return sent, state


def test_brevo_payload_and_headers(brevo):
    sent, _ = brevo
    n.new_message("ana@test.es", "Ana", "Jordi", "¿Te va bien el martes?", 7)
    [req] = sent
    assert req["url"] == "https://api.brevo.com/v3/smtp/email" and req["headers"]["api-key"] == KEY
    assert req["timeout"] == settings.EMAIL_TIMEOUT_S
    p = req["json"]
    assert p["sender"] == {"name": "ObraMap", "email": "owner@gmail.com"} and p["to"] == [{"email": "ana@test.es"}]
    assert p["replyTo"]["email"] == "owner@gmail.com" and p["subject"] == "Nuevo mensaje de Jordi"
    assert "Obra<span" in p["htmlContent"] and "/messages.html?c=7" in p["htmlContent"]
    assert "¿Te va bien el martes?" in p["textContent"] and "<" not in p["textContent"]


def test_brevo_retries_temporary_errors_then_gives_up(brevo, caplog):
    sent, state = brevo
    state["responses"] = ["timeout", 503, 201]
    n.welcome("a@test.es", "Ana", "client")
    assert len(sent) == 3
    state["responses"] = [500, 500, 500]
    with caplog.at_level(logging.WARNING, logger="obramap.email"):
        n.welcome("b@test.es", "Bea", "client")
    assert len(sent) == 6 and "gave up" in caplog.text
    assert KEY not in caplog.text and KEY[:20] not in caplog.text  # the key is never logged


def test_brevo_client_error_is_not_retried(brevo, caplog):
    sent, state = brevo
    state["responses"] = [400]
    with caplog.at_level(logging.WARNING, logger="obramap.email"):
        n.welcome("a@test.es", "Ana", "client")
    assert len(sent) == 1 and "Brevo HTTP 400" in caplog.text and KEY not in caplog.text


def test_deleted_addresses_never_mailed(brevo):
    sent, _ = brevo
    n.welcome("deleted-5@deleted.invalid", "Usuario eliminado", "client")
    em.send_email("", "x", "<p>x</p>")
    assert sent == []


def test_every_template_has_text_version_and_settings_link():
    calls = [
        lambda: n.welcome("t@test.es", "Ana", "client"),
        lambda: n.new_message("t@test.es", "Ana", "Jordi", "hola", 1),
        lambda: n.new_quote("t@test.es", "Ana", "Baño", "Jordi", 25000, 3),
        lambda: n.quote_accepted("t@test.es", "Jordi", "Baño", 25000),
        lambda: n.quote_rejected("t@test.es", "Jordi", "Baño"),
        lambda: n.reminder("t@test.es", "Ana", "Baño", "Recordatorio de prueba"),
        lambda: n.payment_held("t@test.es", "Jordi", "Baño", 25000),
        lambda: n.payment_held_client("t@test.es", "Ana", "Baño", 25000),
        lambda: n.work_done("t@test.es", "Ana", "Baño", "Jordi", 7),
        lambda: n.payout_sent("t@test.es", "Jordi", "Baño", 22500),
        lambda: n.refunded("t@test.es", "Ana", "Baño", 25000),
        lambda: n.refund_failed("t@test.es", "Ana", "Baño"),
        lambda: n.job_cancelled("t@test.es", "Jordi", "Baño"),
        lambda: n.dispute_opened("t@test.es", "Ana", "Baño", "No terminó", for_client=True),
        lambda: n.dispute_resolved("t@test.es", "Ana", "Baño", "refund"),
    ]
    for call in calls:
        OUTBOX.clear()
        call()
        [m] = OUTBOX
        text = m.get_body(("plain",)).get_content()
        html = m.get_body(("html",)).get_content()
        assert "/dashboard.html#cuenta" in text and "/dashboard.html#cuenta" in html, m["Subject"]
        assert "<p" not in text and "Obra<span" in html


def test_html_escapes_user_text():
    OUTBOX.clear()
    n.new_message("t@test.es", "Ana", "<b>Eve</b>", "<script>alert(1)</script>", 1)
    html = OUTBOX[0].get_body(("html",)).get_content()
    assert "<script>" not in html and "&lt;script&gt;" in html


# ── who gets mail ──
async def test_new_quote_mail_respects_opt_out(client, db):
    me = await make_user(client)
    job = await make_job(client)
    pro = new_client()
    await make_pro(pro)
    await client.patch("/api/auth/me", json={"notify_messages": False})
    OUTBOX.clear()
    await quote(pro, job["id"])
    assert me and not [m for m in OUTBOX if m["To"] == "ana@test.es"]
    await pro.aclose()


async def test_chat_mail_throttled_and_respects_opt_out(client):
    await make_user(client)
    pro = new_client()
    pro_me = await make_pro(pro)
    cid = (await client.post("/api/conversations", json={"contractor_id": pro_me["id"]})).json()["id"]
    OUTBOX.clear()
    for i in range(3):
        await client.post(f"/api/conversations/{cid}/messages", json={"text": f"Hola {i}"})
    assert len([m for m in OUTBOX if m["To"] == "pro@test.es"]) == 1  # one mail per 15 min per conversation
    OUTBOX.clear()
    await client.patch("/api/auth/me", json={"notify_messages": False})
    await pro.post(f"/api/conversations/{cid}/messages", json={"text": "Respuesta"})
    assert not [m for m in OUTBOX if m["To"] == "ana@test.es"]
    await pro.aclose()


async def test_work_done_and_dispute_mails(client, db):
    job, pro = await scenario(client, db)
    await pay(client, job)
    assert any("Pago reservado" in m["Subject"] and m["To"] == "ana@test.es" for m in OUTBOX)
    OUTBOX.clear()
    assert (await pro.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 200
    assert [m["Subject"] for m in OUTBOX if m["To"] == "ana@test.es"] == [
        f"Obra marcada como «Hecho»: «{job['title']}»"]
    OUTBOX.clear()
    await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "Faltan azulejos"})
    assert sorted(m["To"] for m in OUTBOX if "Disputa abierta" in m["Subject"]) == ["ana@test.es", "pro@test.es"]
    await pro.aclose()


async def test_reminder_mail_respects_opt_out(client, db):
    from app.services import chat
    await make_user(client)
    job = await make_job(client)
    pro = new_client()
    await make_pro(pro)
    await quote(pro, job["id"])
    await client.patch("/api/auth/me", json={"notify_reminders": False})
    await db.execute(update(Job).values(created_at=Job.created_at - timedelta(days=5)))
    from app.models.quote import Quote
    await db.execute(update(Quote).values(created_at=Quote.created_at - timedelta(hours=settings.REMIND_QUOTE_HOURS + 1)))
    await db.commit()
    OUTBOX.clear()
    assert await chat.run_reminders() == 1  # the chat reminder is still posted
    assert not [m for m in OUTBOX if "Recordatorio" in m["Subject"]]
    await pro.aclose()


async def test_deleted_user_gets_no_mail(client, db):
    me = await make_user(client)
    pro = new_client()
    pro_me = await make_pro(pro)
    cid = (await client.post("/api/conversations", json={"contractor_id": pro_me["id"]})).json()["id"]
    await client.post(f"/api/conversations/{cid}/messages", json={"text": "Hola"})
    await client.post("/api/account/delete", json={"password": "Secret123"})
    await db.execute(update(User).where(User.id == me["id"]).values(notify_messages=True))  # even if re-enabled
    await db.commit()
    OUTBOX.clear()
    from app.models.conversation import Conversation
    await db.execute(update(Conversation).values(client_emailed_at=None))
    await db.commit()
    await pro.post(f"/api/conversations/{cid}/messages", json={"text": "¿Sigues ahí?"})
    assert OUTBOX == []
    await pro.aclose()
