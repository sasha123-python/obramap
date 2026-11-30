"""Messenger: access control (IDOR), WebSocket, deal flow in the chat, payment from the chat, safety."""
import pytest
from sqlalchemy import update
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import conversations as conv_api
from app.core.config import settings
from app.main import app
from app.models.contractor_profile import ContractorProfile
from app.services import chat
from app.services.email import OUTBOX
from tests.conftest import job_body, mailed_token, make_job, make_pro, make_user, profile_body
from tests.test_jobs import new_client
from tests.test_payments import fake_stripe, send_event  # noqa: F401  (autouse: Stripe is mocked here too)

from tests.conftest import PNG  # noqa: E402


@pytest.fixture(autouse=True)
def _chat_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(conv_api, "CHAT_UPLOAD_DIR", tmp_path)
    chat.hub.reset()
    yield
    chat.hub.reset()


async def setup_pair(client, *, with_job=True):
    """client = Ana (client, owns a job); returns (pro_client, pro_profile, job)."""
    await make_user(client, name="Ana López")
    job = await make_job(client) if with_job else None
    pro = new_client()
    me = await make_pro(pro)
    return pro, me, job


async def start(c, **body):
    r = await c.post("/api/conversations", json=body)
    assert r.status_code == 200, r.text
    return r.json()


# ── access control ──
async def test_only_participants_can_read_or_write(client):
    pro, me, job = await setup_pair(client)
    conv = await start(client, contractor_id=me["id"], job_id=job["id"], text="Hola, ¿puedes venir el lunes?")
    cid = conv["id"]
    assert conv["request_status"] == "pending" and conv["unread"] == 0
    # the contractor sees it, with one unread message
    assert (await pro.get("/api/conversations/unread")).json() == {"unread": 1}
    msgs = (await pro.get(f"/api/conversations/{cid}/messages")).json()
    assert [m["text"] for m in msgs] == ["Hola, ¿puedes venir el lunes?"] and msgs[0]["mine"] is False

    intruder = new_client()
    await make_user(intruder, email="eve@test.es", name="Eve")
    for method, path, kw in [
        ("get", f"/api/conversations/{cid}", {}),
        ("get", f"/api/conversations/{cid}/messages", {}),
        ("post", f"/api/conversations/{cid}/messages", {"json": {"text": "hola"}}),
        ("post", f"/api/conversations/{cid}/read", {"json": {"last_id": 99}}),
        ("post", f"/api/conversations/{cid}/block", {}),
        ("post", f"/api/conversations/{cid}/report", {"json": {"reason": "spam spam"}}),
        ("post", f"/api/conversations/{cid}/photos", {"files": {"file": ("a.png", PNG, "image/png")}}),
    ]:
        r = await getattr(intruder, method)(path, **kw)
        assert r.status_code == 404, (path, r.status_code)
    assert (await intruder.get("/api/conversations")).json() == []
    anon = new_client()
    assert (await anon.get(f"/api/conversations/{cid}/messages")).status_code == 401
    for c in (pro, intruder, anon):
        await c.aclose()


async def test_start_rules(client):
    pro, me, job = await setup_pair(client)
    # a client cannot attach somebody else's job
    other = new_client()
    await make_user(other, email="otro@test.es", name="Otro")
    assert (await other.post("/api/conversations", json={"contractor_id": me["id"], "job_id": job["id"]})).status_code == 404
    # a client can only write to a real contractor
    assert (await other.post("/api/conversations", json={"contractor_id": 1})).status_code == 404
    # same pair + job → same conversation (no duplicates)
    a = await start(client, contractor_id=me["id"], job_id=job["id"])
    b = await start(client, contractor_id=me["id"], job_id=job["id"])
    c = await start(client, contractor_id=me["id"])  # general question, no job
    assert a["id"] == b["id"] != c["id"] and c["job"] is None
    # the contractor opens the chat from the job; reuses the client's conversation
    d = await start(pro, job_id=job["id"])
    assert d["id"] == a["id"] and d["my_role"] == "contractor"
    for x in (pro, other):
        await x.aclose()


async def test_text_is_stored_verbatim_and_validated(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"]))["id"]
    xss = '<img src=x onerror="alert(1)">'
    r = await client.post(f"/api/conversations/{cid}/messages", json={"text": xss})
    assert r.status_code == 201 and r.json()["text"] == xss  # escaped on the page with textContent
    assert (await client.post(f"/api/conversations/{cid}/messages", json={"text": "   "})).status_code == 422
    assert (await client.post(f"/api/conversations/{cid}/messages", json={"text": "x" * 2001})).status_code == 422
    await pro.aclose()


async def test_read_receipts_and_unread(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="uno"))["id"]
    m2 = (await client.post(f"/api/conversations/{cid}/messages", json={"text": "dos"})).json()
    assert m2["read"] is False
    assert (await pro.get("/api/conversations")).json()[0]["unread"] == 2
    assert (await pro.post(f"/api/conversations/{cid}/read", json={"last_id": 10**9})).status_code == 204
    assert (await pro.get("/api/conversations")).json()[0]["unread"] == 0
    mine = (await client.get(f"/api/conversations/{cid}/messages")).json()
    assert all(m["read"] for m in mine)
    # polling fallback: only newer messages
    assert (await pro.get(f"/api/conversations/{cid}/messages", params={"after": m2["id"]})).json() == []
    await pro.aclose()


async def test_photo_type_and_size(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"]))["id"]
    r = await client.post(f"/api/conversations/{cid}/photos", files={"file": ("x.png", b"GIF89a....", "image/png")})
    assert r.status_code == 415
    big = PNG + b"\0" * (5 * 1024 * 1024)
    assert (await client.post(f"/api/conversations/{cid}/photos", files={"file": ("x.png", big)})).status_code == 413
    r = await client.post(f"/api/conversations/{cid}/photos", files={"file": ("x.png", PNG)}, data={"text": "Mira"})
    assert r.status_code == 201 and r.json()["kind"] == "photo"
    url = r.json()["photo_url"]
    got = (await pro.get(url)).content
    assert got.startswith(b"\x89PNG\r\n\x1a\n") and len(got) > 20  # re-encoded copy, still a PNG
    eve = new_client()
    await make_user(eve, email="eve@test.es", name="Eve")
    assert (await eve.get(url)).status_code == 404
    assert (await client.get(f"/api/conversations/{cid}/photos/..%2F..%2F.env")).status_code == 404
    for c in (pro, eve):
        await c.aclose()


async def test_contact_warning_until_paid(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"]))["id"]
    for text in ("Llámame al 612 345 678", "mi correo: ana.lopez@gmail.com", "+34 612-34-56-78"):
        r = await client.post(f"/api/conversations/{cid}/messages", json={"text": text})
        assert r.status_code == 201 and r.json()["contact_warning"] is True  # soft: still delivered
    r = await client.post(f"/api/conversations/{cid}/messages", json={"text": "La obra son 25 m2, 3 habitaciones"})
    assert r.json()["contact_warning"] is False
    await pro.aclose()


async def test_rate_limit(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"]))["id"]
    codes = [(await client.post(f"/api/conversations/{cid}/messages", json={"text": f"m{i}"})).status_code
             for i in range(22)]
    assert codes.count(201) == 20 and codes[-1] == 429
    await pro.aclose()


async def test_block_and_report(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="hola"))["id"]
    r = await pro.post(f"/api/conversations/{cid}/block")
    assert r.json()["blocked"] is True and r.json()["blocked_by_me"] is True
    assert (await client.post(f"/api/conversations/{cid}/messages", json={"text": "?"})).status_code == 403
    assert (await pro.post(f"/api/conversations/{cid}/messages", json={"text": "?"})).status_code == 403
    # no way around it with a new conversation
    assert (await client.post("/api/conversations", json={"contractor_id": me["id"]})).status_code == 403
    assert (await client.post(f"/api/conversations/{cid}/unblock")).status_code == 403
    assert (await pro.post(f"/api/conversations/{cid}/unblock")).json()["blocked"] is False
    assert (await client.post(f"/api/conversations/{cid}/report", json={"reason": "Me pide pagar fuera"})).status_code == 204
    await pro.aclose()


async def test_offline_email_throttled(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"]))["id"]
    chat.hub.reset()  # the contractor is offline
    OUTBOX.clear()
    for t in ("uno", "dos", "tres"):
        await client.post(f"/api/conversations/{cid}/messages", json={"text": t})
    mails = [m for m in OUTBOX if m["To"] == "pro@test.es"]
    assert len(mails) == 1 and "Nuevo mensaje de Ana López" in mails[0]["Subject"]
    # online recipient → no email
    OUTBOX.clear()
    await client.post(f"/api/conversations/{cid}/messages", json={"text": "cuatro"})
    chat.hub.touch(1)  # client (id 1) is online
    await pro.post(f"/api/conversations/{cid}/messages", json={"text": "respuesta"})
    assert not [m for m in OUTBOX if m["To"] == "ana@test.es"]
    await pro.aclose()


# ── deal in the chat ──
async def test_request_accept_decline(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="¿Te interesa?"))["id"]
    assert (await client.post(f"/api/conversations/{cid}/request", json={"accept": True})).status_code == 403
    r = await pro.post(f"/api/conversations/{cid}/request", json={"accept": True})
    assert r.json()["request_status"] == "accepted"
    assert (await pro.post(f"/api/conversations/{cid}/request", json={"accept": False})).status_code == 409
    sysmsg = (await client.get(f"/api/conversations/{cid}/messages")).json()[-1]
    assert sysmsg["kind"] == "system" and sysmsg["sender_id"] is None and "aceptado el encargo" in sysmsg["text"]
    # a contractor-started chat has nothing to accept
    job2 = await make_job(client, title="Pintar salón entero")
    c2 = await start(pro, job_id=job2["id"])
    assert c2["request_status"] == "none" and c2["can_quote"] is True
    await pro.aclose()


async def test_quote_card_reject_then_reoffer(client):
    pro, me, job = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Presupuesto?"))["id"]
    assert (await client.post(f"/api/conversations/{cid}/quote",
                              json={"price_cents": 100000, "message": "No soy pro pero..."})).status_code == 403
    card = (await pro.post(f"/api/conversations/{cid}/quote",
                           json={"price_cents": 180000, "days": 5, "message": "Incluye material y limpieza"})).json()
    assert card["kind"] == "quote" and card["quote"]["price_cents"] == 180000 and card["quote"]["status"] == "pending"
    detail = (await pro.get(f"/api/conversations/{cid}")).json()
    assert detail["request_status"] == "accepted" and detail["can_quote"] is False
    # the same quote is visible in the dashboard flow
    assert (await client.get(f"/api/jobs/{job['id']}/quotes")).json()[0]["id"] == card["quote"]["id"]
    r = await client.post(f"/api/quotes/{card['quote']['id']}/reject")
    assert r.json()["status"] == "rejected"
    msgs = (await pro.get(f"/api/conversations/{cid}/messages")).json()
    assert "rechazado el presupuesto" in msgs[-1]["text"] and msgs[-2]["quote"]["status"] == "rejected"
    assert (await pro.get(f"/api/conversations/{cid}")).json()["can_quote"] is True
    again = await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 150000, "message": "Te lo dejo en 1.500"})
    assert again.status_code == 201
    await pro.aclose()


async def test_quote_needs_job_and_open_status(client):
    pro, me, _ = await setup_pair(client)
    cid = (await start(client, contractor_id=me["id"]))["id"]
    r = await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 5000, "message": "Precio cerrado"})
    assert r.status_code == 409
    await pro.aclose()


async def test_full_deal_from_chat_with_payment(client, db, fake_stripe):  # noqa: F811
    """client writes → pro sends card → client accepts & pays (webhook) → pro marks done → client confirms."""
    pro, me, job = await setup_pair(client)
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == me["id"])
                     .values(stripe_account_id="acct_123", payouts_enabled=True))
    await db.commit()
    cid = (await start(client, contractor_id=me["id"], job_id=job["id"], text="Necesito reformar el baño"))["id"]
    card = (await pro.post(f"/api/conversations/{cid}/quote",
                           json={"price_cents": 123456, "days": 7, "message": "Todo incluido, una semana"})).json()

    assert (await client.post(f"/api/quotes/{card['quote']['id']}/accept")).status_code == 200
    # the browser sends no amount: it comes from the accepted quote; the return URL points to the chat
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout", params={"conversation_id": cid})
    assert r.status_code == 200
    ck = [c for c in fake_stripe if c[0] == "checkout"][-1][2]
    assert ck["amount_cents"] == 123456 and ck["conversation_id"] == cid
    # someone else's conversation id is ignored (no open redirect into another chat)
    eve = new_client()
    await make_user(eve, email="eve@test.es", name="Eve")
    eve_conv = await start(eve, contractor_id=me["id"])
    await client.post(f"/api/payments/jobs/{job['id']}/checkout", params={"conversation_id": eve_conv["id"]})
    assert [c for c in fake_stripe if c[0] == "checkout"][-1][2]["conversation_id"] is None

    # contractor cannot mark done before the money is held
    assert (await pro.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 409
    p = (await client.get("/api/payments/mine")).json()[0]
    await send_event(client, "checkout.session.completed",
                     {"id": "cs_test_1", "payment_status": "paid", "payment_intent": "pi_1",
                      "metadata": {"payment_id": str(p["id"])}})
    d = (await client.get(f"/api/conversations/{cid}")).json()
    assert d["payment_status"] == "held" and d["protected"] is True and d["hired"] is True
    # after paying, sharing a phone is fine
    assert (await client.post(f"/api/conversations/{cid}/messages",
                              json={"text": "Mi móvil 612345678"})).json()["contact_warning"] is False

    assert (await eve.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 403  # a client
    assert (await pro.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 200
    assert (await pro.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 409
    assert (await client.get(f"/api/conversations/{cid}")).json()["work_done"] is True

    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 200
    await send_event(client, "transfer.created",
                     {"id": "tr_1", "object": "transfer", "metadata": {"payment_id": str(p["id"])}})
    texts = [m["text"] for m in (await client.get(f"/api/conversations/{cid}/messages")).json() if m["kind"] == "system"]
    assert len(texts) == 5
    assert "aceptado el presupuesto de 1.234,56 €" in texts[0]
    assert "Pago de 1.234,56 € reservado" in texts[1]
    assert "marcado la obra como terminada" in texts[2]
    assert "confirmado que la obra está terminada" in texts[3]
    assert "Obra completada" in texts[4]
    assert (await client.get(f"/api/conversations/{cid}")).json()["payment_status"] == "released"
    for c in (pro, eve):
        await c.aclose()


async def test_cancel_posts_system_message(client, db):
    pro, me, job = await setup_pair(client)
    cid = (await start(pro, job_id=job["id"], text="Hola, soy fontanero"))["id"]
    card = (await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 9000, "message": "Precio final"})).json()
    await client.post(f"/api/quotes/{card['quote']['id']}/accept")
    await client.post(f"/api/payments/jobs/{job['id']}/cancel")
    last = (await pro.get(f"/api/conversations/{cid}/messages")).json()[-1]
    assert last["kind"] == "system" and "cancelado la obra" in last["text"]
    await pro.aclose()


# ── WebSocket ──
ORIGIN = settings.CORS_ORIGINS[0]


def _register(tc: TestClient, email, role="client", name="Ana López", verified=True):
    r = tc.post("/api/auth/register", json={"email": email, "password": "Secret123", "name": name, "role": role, "accept_terms": True})
    assert r.status_code == 202, r.text
    if verified:  # chat (REST + socket) needs a confirmed email
        assert tc.post("/api/auth/verify-email", json={"token": mailed_token(email)}).status_code == 200
    login = tc.post("/api/auth/login", json={"email": email, "password": "Secret123"})
    assert login.status_code == 200, login.text
    return login.json()


async def test_ws_requires_cookie_and_origin():
    tc = TestClient(app)
    with pytest.raises(WebSocketDisconnect):
        with tc.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:  # no cookie
            ws.receive_json()
    _register(tc, "ws1@test.es")
    with pytest.raises(WebSocketDisconnect):
        with tc.websocket_connect("/api/ws", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()
    with tc.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


async def test_ws_pushes_messages_and_reads():
    cl, pro = TestClient(app), TestClient(app)
    _register(cl, "wsc@test.es")
    me = _register(pro, "wsp@test.es", role="contractor", name="Jordi Pro")
    assert pro.put("/api/contractors/me", json=profile_body()).status_code == 200
    job = cl.post("/api/jobs", json=job_body()).json()
    cid = cl.post("/api/conversations", json={"contractor_id": me["id"], "job_id": job["id"]}).json()["id"]
    with pro.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "hello"
        sent = cl.post(f"/api/conversations/{cid}/messages", json={"text": "¿Vienes mañana?"}).json()
        ev = ws.receive_json()
        assert ev["type"] == "message" and ev["conversation_id"] == cid
        assert ev["message"]["text"] == "¿Vienes mañana?" and ev["message"]["mine"] is False
        # the sender (another tab) gets it as "mine"; the reader's receipt reaches the sender
        with cl.websocket_connect("/api/ws", headers={"origin": ORIGIN}) as wc:
            wc.receive_json()
            pro.post(f"/api/conversations/{cid}/read", json={"last_id": sent["id"]})
            assert wc.receive_json() == {"type": "read", "conversation_id": cid, "reader_id": me["id"],
                                         "last_read": sent["id"]}
        # an online recipient gets no email
        assert not [m for m in OUTBOX if m["To"] == "wsp@test.es" and "mensaje" in m["Subject"]]
