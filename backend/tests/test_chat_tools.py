"""Messenger tools: quick replies, proposal templates, auto-reply, response stats, filters/archive,
reminders, info request, typing + presence over WebSocket."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import update
from starlette.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.models.contractor_profile import ContractorProfile
from app.models.job import Job
from app.models.quote import Quote
from app.services import chat
from app.services.email import OUTBOX
from tests.conftest import job_body, make_job, make_pro, make_user, profile_body
from tests.test_jobs import new_client
from tests.test_messages import ORIGIN, _register, setup_pair, start
from tests.test_payments import fake_stripe, send_event  # noqa: F401


@pytest.fixture(autouse=True)
def _hub():
    chat.hub.reset()
    yield
    chat.hub.reset()


# ── 1. quick replies ──
async def test_quick_replies_are_private(client):
    await make_user(client)
    r = (await client.get("/api/chat/replies")).json()
    assert r["items"] == [] and len(r["suggestions"]) >= 3
    mine = (await client.post("/api/chat/replies", json={"text": "  Hola, ¿cuándo puedes venir?  "})).json()
    assert mine["text"] == "Hola, ¿cuándo puedes venir?"
    other = new_client()
    await make_user(other, email="otro@test.es")
    assert (await other.get("/api/chat/replies")).json()["items"] == []
    assert (await other.delete(f"/api/chat/replies/{mine['id']}")).status_code == 404
    assert (await client.delete(f"/api/chat/replies/{mine['id']}")).status_code == 204
    assert (await client.post("/api/chat/replies", json={"text": "   "})).status_code == 422
    await other.aclose()


# ── 3. proposal templates ──
async def test_offer_templates_contractor_only(client):
    await make_user(client)
    body = {"title": "Cambio de grifo", "price_cents": 8000, "days": 1, "message": "Grifo + mano de obra"}
    assert (await client.post("/api/chat/offer-templates", json=body)).status_code == 403
    pro = new_client()
    await make_pro(pro)
    t = (await pro.post("/api/chat/offer-templates", json=body)).json()
    assert t["price_cents"] == 8000
    assert [x["title"] for x in (await pro.get("/api/chat/offer-templates")).json()] == ["Cambio de grifo"]
    assert (await pro.post("/api/chat/offer-templates", json={**body, "price_cents": 10})).status_code == 422
    assert (await pro.delete(f"/api/chat/offer-templates/{t['id']}")).status_code == 204
    await pro.aclose()


# ── 4. auto-reply ──
async def test_auto_reply_once_and_not_counted(client):
    pro, me, job = await setup_pair(client)
    r = await pro.put("/api/chat/auto-reply", json={"text": "Gracias, respondo en menos de 2 h."})
    assert r.json()["text"] == "Gracias, respondo en menos de 2 h."
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola"))["id"]
    await client.post(f"/api/conversations/{cid}/messages", json={"text": "¿Sigues ahí?"})
    msgs = (await client.get(f"/api/conversations/{cid}/messages")).json()
    autos = [m for m in msgs if m["is_auto"]]
    assert len(autos) == 1 and autos[0]["sender_id"] == me["id"] and msgs[1]["is_auto"]
    # an auto-reply is not an answer: no response stats yet
    assert (await client.get(f"/api/contractors/{me['id']}")).json()["response_hours"] is None
    await pro.put("/api/chat/auto-reply", json={"text": ""})
    assert (await pro.get("/api/chat/auto-reply")).json()["text"] is None
    await pro.aclose()


# ── 2. response time on the profile ──
async def test_response_stats(client, db):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola"))["id"]
    await pro.post(f"/api/conversations/{cid}/messages", json={"text": "¡Hola!"})
    # pretend the client wrote 3 hours before the answer
    from app.models.conversation import Message
    await db.execute(update(Message).where(Message.conversation_id == cid, Message.sender_id != me["id"])
                     .values(created_at=datetime.now(timezone.utc) - timedelta(hours=3)))
    await db.commit()
    p = (await client.get(f"/api/contractors/{me['id']}")).json()
    assert p["response_rate"] == 100 and 2.9 <= p["response_hours"] <= 3.1
    listed = [x for x in (await client.get("/api/contractors")).json() if x["id"] == me["id"]][0]
    assert listed["response_rate"] == 100
    await pro.aclose()


# ── 5. filters + archive ──
async def test_list_filters_and_archive(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola"))["id"]
    pc = (await pro.get("/api/conversations")).json()[0]
    assert pc["needs_action"] is True  # request waiting for the contractor
    await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 5000, "message": "Precio cerrado"})
    c = (await client.get("/api/conversations")).json()[0]
    assert c["has_offer"] is True and c["needs_action"] is True
    assert (await client.get("/api/conversations", params={"job_id": job["id"] + 99})).json() == []
    assert len((await client.get("/api/conversations", params={"job_id": job["id"]})).json()) == 1
    assert (await client.post(f"/api/conversations/{cid}/archive", json={"archived": True})).status_code == 204
    assert (await client.get("/api/conversations")).json()[0]["archived"] is True
    assert (await pro.get("/api/conversations")).json()[0]["archived"] is False  # per side
    await pro.post(f"/api/conversations/{cid}/messages", json={"text": "¿Lo has visto?"})
    assert (await client.get("/api/conversations")).json()[0]["archived"] is False  # back to inbox
    eve = new_client()
    await make_user(eve, email="eve@test.es")
    assert (await eve.post(f"/api/conversations/{cid}/archive", json={"archived": True})).status_code == 404
    for x in (pro, eve):
        await x.aclose()


# ── 6. reminders ──
async def test_reminders_once(client, db, monkeypatch):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola"))["id"]
    card = (await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 5000, "message": "Precio cerrado"})).json()
    assert await chat.run_reminders() == 0  # too early
    await db.execute(update(Quote).where(Quote.id == card["quote"]["id"])
                     .values(created_at=datetime.now(timezone.utc) - timedelta(hours=settings.REMIND_QUOTE_HOURS + 1)))
    await db.commit()
    OUTBOX.clear()
    assert await chat.run_reminders() == 1
    assert await chat.run_reminders() == 0  # idempotent
    last = (await client.get(f"/api/conversations/{cid}/messages")).json()[-1]
    assert last["kind"] == "system" and "Recordatorio" in last["text"]
    assert any("Recordatorio" in m["Subject"] and m["To"] == "ana@test.es" for m in OUTBOX)
    await pro.aclose()


async def test_reminders_concurrent_no_duplicates(client, db):
    """Two processes running the loop at once (web + worker, or 2 workers) → one reminder."""
    import asyncio
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola"))["id"]
    card = (await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 5000, "message": "Precio cerrado"})).json()
    await db.execute(update(Quote).where(Quote.id == card["quote"]["id"])
                     .values(created_at=datetime.now(timezone.utc) - timedelta(hours=settings.REMIND_QUOTE_HOURS + 1)))
    await db.commit()
    assert sum(await asyncio.gather(*(chat.run_reminders() for _ in range(4)))) == 1
    msgs = (await client.get(f"/api/conversations/{cid}/messages")).json()
    assert sum("Recordatorio" in (m.get("text") or "") for m in msgs) == 1
    await pro.aclose()


def test_email_retries_then_465(monkeypatch):
    from app.services import email as em
    ports = []
    monkeypatch.setattr(em.settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(em.settings, "SMTP_USER", "a@gmail.com")
    monkeypatch.setattr(em.settings, "SMTP_PASSWORD", "secretpassword16")
    monkeypatch.setattr(em.settings, "SMTP_REPLY_TO", "a@gmail.com")
    monkeypatch.setattr(em.settings, "EMAIL_RETRY_PAUSE_S", 0)
    sent = []

    def fake_send(msg, port):
        ports.append(port)
        if len(ports) < 3:
            raise OSError("timed out")
        sent.append(msg)
    monkeypatch.setattr(em, "_send_smtp", fake_send)
    em.send_email("b@test.es", "Nuevo mensaje de José 💬", "<p>Hola, ¿qué tal?</p>")
    assert ports == [587, 587, 465]
    m = sent[0]
    assert m["Reply-To"] == "a@gmail.com" and m["Subject"] == "Nuevo mensaje de José 💬"
    assert "=?utf-8?" in m.as_string().lower()  # RFC 2047-encoded subject


async def test_confirm_reminder(client, db, fake_stripe):  # noqa: F811
    pro, me, job = await setup_pair(client)
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == me["id"])
                     .values(stripe_account_id="acct_123", payouts_enabled=True))
    await db.commit()
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"]))["id"]
    card = (await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 9000, "message": "Precio final"})).json()
    await client.post(f"/api/quotes/{card['quote']['id']}/accept")
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = (await client.get("/api/payments/mine")).json()[0]
    await send_event(client, "checkout.session.completed", {"id": "cs_test_1", "payment_status": "paid",
                     "payment_intent": "pi_1", "metadata": {"payment_id": str(p["id"])}})
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    assert (await client.get("/api/conversations")).json()[0]["needs_action"] is True  # confirm
    await db.execute(update(Job).where(Job.id == job["id"]).values(
        work_done_at=datetime.now(timezone.utc) - timedelta(hours=settings.REMIND_CONFIRM_HOURS + 1)))
    await db.commit()
    assert await chat.run_reminders() == 1
    await pro.aclose()


# ── 8. info request ──
async def test_info_request(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola"))["id"]
    r = await pro.post(f"/api/conversations/{cid}/info-request", json={"items": ["photos", "size"], "note": "Gracias"})
    assert r.status_code == 201 and r.json()["kind"] == "info_request"
    assert "Fotos" in r.json()["text"] and "Metros" in r.json()["text"] and r.json()["text"].endswith("Gracias")
    assert (await client.post(f"/api/conversations/{cid}/info-request", json={"items": ["photos"]})).status_code == 403
    assert (await pro.post(f"/api/conversations/{cid}/info-request", json={"items": ["hack"]})).status_code == 422
    await pro.aclose()


async def test_info_request_answered_in_chat(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola"))["id"]
    mid = (await pro.post(f"/api/conversations/{cid}/info-request",
                          json={"items": ["size", "floor", "size"], "note": "Gracias"})).json()["id"]
    card = [m for m in (await client.get(f"/api/conversations/{cid}/messages")).json() if m["id"] == mid][0]["info"]
    assert card == {"items": [{"key": "size", "label": "📐 Metros cuadrados aproximados"},
                              {"key": "floor", "label": "🏢 Planta y si hay ascensor"}],
                    "note": "Gracias", "answered": False, "answers": None}
    assert (await client.get("/api/conversations")).json()[0]["needs_action"] is True
    assert (await client.get(f"/api/conversations/{cid}")).json()["needs_action"] is True
    url = f"/api/conversations/{cid}/info-request/{mid}/answer"
    assert (await pro.post(url, json={"size_m2": 45})).status_code == 403
    assert (await client.post(url, json={})).status_code == 422
    assert (await client.post(url, json={"floor": 999})).status_code == 422
    assert (await client.post(f"/api/conversations/{cid}/info-request/{mid + 99}/answer",
                              json={"size_m2": 45})).status_code == 404
    r = await client.post(url, json={"size_m2": 45, "floor": 3, "elevator": True, "budget_cents": 150000})
    assert r.status_code == 200, r.text
    info = r.json()["info"]
    assert info["answered"] is True and info["answers"] == {"size_m2": 45, "floor": 3, "elevator": True,
                                                            "budget_cents": 150000}
    assert (await client.post(url, json={"size_m2": 50})).status_code == 409
    last = (await pro.get(f"/api/conversations/{cid}/messages")).json()[-1]
    assert last["kind"] == "text" and last["sender_id"] != me["id"]
    assert last["text"].startswith("📋 Detalles de la obra") and "📐 45 m²" in last["text"]
    assert "🏢 Planta 3 · con ascensor" in last["text"]
    assert (await client.get("/api/conversations")).json()[0]["needs_action"] is False
    await pro.aclose()


# ── 7. typing + presence ──
async def test_ws_typing_and_presence():
    cl, pro, eve = TestClient(app), TestClient(app), TestClient(app)
    _register(cl, "tc@test.es")
    me = _register(pro, "tp@test.es", role="contractor", name="Jordi Pro")
    _register(eve, "te@test.es", name="Eve")
    assert pro.put("/api/contractors/me", json=profile_body()).status_code == 200
    job = cl.post("/api/jobs", json=job_body()).json()
    cid = cl.post("/api/conversations", json={"contractor_id": me["id"], "job_id": job["id"]}).json()["id"]
    with cl.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as wc:
        wc.receive_json()
        with pro.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as wp:
            wp.receive_json()
            assert wc.receive_json() == {"type": "presence", "user_id": me["id"], "online": True, "last_seen": None}
            assert cl.get(f"/api/conversations/{cid}").json()["other_online"] is True
            # Each TestClient runs its own event loop, so a push from pro's loop cannot wake a receive
            # already waiting in cl's loop: make the server finish handling first (ping is answered in order).
            wp.send_json({"type": "typing", "conversation_id": cid})
            wp.send_json({"type": "ping"})
            assert wp.receive_json() == {"type": "pong"}
            assert wc.receive_json() == {"type": "typing", "conversation_id": cid, "user_id": me["id"]}
            # a stranger cannot fake typing into someone else's chat
            with eve.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as we:
                we.receive_json()
                we.send_json({"type": "typing", "conversation_id": cid})
                we.send_json({"type": "ping"})
                assert we.receive_json() == {"type": "pong"}
        # TestClient cancels the server task on close, so the handler's `finally` push never runs here
        # (uvicorn delivers a normal disconnect). Check the socket is gone and the offline payload itself.
        assert me["id"] not in chat.hub.sockets
        await chat.broadcast_presence(me["id"], False)
        ev = wc.receive_json()
        assert ev["type"] == "presence" and ev["online"] is False and ev["last_seen"]
