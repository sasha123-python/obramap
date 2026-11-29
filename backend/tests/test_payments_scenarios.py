"""Payment edge cases: failures, retries, double clicks, cancellations, disputes, auto-confirm, tampering.
Stripe is mocked (fake_stripe from test_payments); webhooks are signed with the real algorithm."""
import asyncio
from datetime import datetime, timedelta, timezone
from itertools import count

import pytest
import stripe
from sqlalchemy import func, select, update

from app.core.config import settings
from app.models.conversation import Conversation, Message, MessageKind, OfferTemplate
from app.models.job import Job
from app.models.payment import Payment
from app.models.quote import Quote, QuoteStatus
from app.services import chat
from app.services import stripe_service as ss
from tests.conftest import make_job, make_pro, make_user, quote
from tests.test_jobs import new_client
from tests.test_payments import fake_stripe, pay, scenario, send_event  # noqa: F401  (autouse mock)

ADMIN = "boss@test.es"


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", [ADMIN])
    chat.hub.reset()


def calls(fake, name):
    return [c[2] for c in fake if c[0] == name]


async def deal(client, db, price=123456):
    """Accepted quote + a chat between client and the hired contractor (system messages land there)."""
    job, pro = await scenario(client, db, price=price)
    me = (await pro.get("/api/auth/me")).json()
    r = await client.post("/api/conversations", json={"contractor_id": me["id"], "job_id": job["id"],
                                                       "text": "Hola, ¿empezamos el lunes?"})
    assert r.status_code == 200, r.text
    return job, pro


async def mine(c):
    return (await c.get("/api/payments/mine")).json()[0]


async def system_texts(db, job_id):
    rows = await db.scalars(select(Message.body).join(Conversation, Conversation.id == Message.conversation_id)
                            .where(Conversation.job_id == job_id, Message.kind == MessageKind.system)
                            .order_by(Message.id))
    return list(rows)


async def set_done_ago(db, job_id, ago: timedelta):
    await db.execute(update(Job).where(Job.id == job_id).values(work_done_at=datetime.now(timezone.utc) - ago))
    await db.commit()


def session(sid, pid, intent="pi_1", status="paid"):
    return {"id": sid, "object": "checkout.session", "payment_status": status, "payment_intent": intent,
            "metadata": {"payment_id": str(pid), "env": ss.env_tag()}}


def counting_checkout(monkeypatch, fake):
    n = count(1)

    def create(**kw):
        sid = f"cs_test_{next(n)}"
        fake.append(("checkout", (), kw))
        return sid, f"https://checkout.stripe.test/{sid}"
    monkeypatch.setattr(ss, "create_checkout", create)


async def admin_client():
    a = new_client()
    await make_user(a, email=ADMIN, name="Admin ObraMap")
    return a


def resolve(adm, pid, action, comment="Revisadas las fotos y el chat con las dos partes.", password="Secret123"):
    return adm.post(f"/api/admin/disputes/{pid}/resolve",
                    json={"action": action, "comment": comment, "password": password})


async def open_ids(adm):
    return [d["payment_id"] for d in (await adm.get("/api/admin/disputes")).json()["items"]]


# ── 1. success, fee rounding, Stripe minimum ──
def test_fee_rounding_rule():
    """fee = amount × PLATFORM_FEE_PERCENT / 100 rounded half-up to whole cents; payout = amount − fee."""
    assert ss.fee_for(3333) == 333     # 33,33 € → 3,33 € fee (333,3), payout 30,00 €
    assert ss.fee_for(2000) == 200     # 20,00 € (platform minimum) → 2,00 €, above Stripe's ~0,55 € card fee
    assert ss.fee_for(2005) == 201     # 200,5 cents → 201 (half-up)
    assert ss.fee_for(2004) == 200
    assert ss.fee_for(12345) == 1235 and ss.fee_for(12344) == 1234
    assert settings.MIN_PAYMENT_CENTS == 2000 and ss.MIN_CHARGE_CENTS == 50


async def test_quote_below_platform_minimum_rejected(client):
    """Minimum 20 € so the 10 % fee always covers Stripe's card fee (the platform never goes negative).
    Both ways to send a proposal: the form on the map and the proposal card in the chat."""
    await make_user(client)
    job = await make_job(client)
    pro = new_client()
    await make_pro(pro)
    low = {"price_cents": 1999, "message": "Precio muy bajo de prueba"}
    r = await pro.post(f"/api/jobs/{job['id']}/quotes", json=low)
    assert r.status_code == 422 and "20,00 €" in r.text
    me = (await pro.get("/api/auth/me")).json()
    cid = (await client.post("/api/conversations", json={"contractor_id": me["id"], "job_id": job["id"],
                                                         "text": "Hola, ¿cuánto costaría?"})).json()["id"]
    assert (await pro.post(f"/api/conversations/{cid}/quote", json=low)).status_code == 422
    await quote(pro, job["id"], price=2000)
    await pro.aclose()


async def test_chat_template_below_minimum_rejected(client, db):
    pro = new_client()
    await make_pro(pro)
    body = {"title": "Baño", "price_cents": 1999, "message": "Incluye material y mano de obra"}
    assert (await pro.post("/api/chat/offer-templates", json=body)).status_code == 422
    body["price_cents"] = 2000
    assert (await pro.post("/api/chat/offer-templates", json=body)).status_code == 201
    # a template saved before the rule (e.g. 0,50 €) must still list, not crash the response
    await pro.post("/api/chat/offer-templates", json={**body, "title": "Viejo"})
    await db.execute(update(OfferTemplate).where(OfferTemplate.title == "Viejo").values(price_cents=50))
    await db.commit()
    r = await pro.get("/api/chat/offer-templates")
    assert r.status_code == 200 and sorted(t["price_cents"] for t in r.json()) == [50, 2000]
    await pro.aclose()


async def test_checkout_below_minimum_rejected(client, db, fake_stripe):
    """A legacy quote under 20 € (created before the rule) never reaches Stripe."""
    job, pro = await scenario(client, db, price=5000)
    await db.execute(update(Quote).where(Quote.job_id == job["id"]).values(price_cents=1500))
    await db.commit()
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.status_code == 409 and "20,00" in r.json()["detail"]
    assert not calls(fake_stripe, "checkout")
    await pro.aclose()


async def test_success_33_33_transfer_from_source_charge(client, db, fake_stripe):
    job, pro = await deal(client, db, price=3333)
    p = await pay(client, job)
    assert (p["amount_cents"], p["fee_cents"], p["payout_cents"]) == (3333, 333, 3000)
    assert (await client.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 403  # client is not the pro
    assert (await pro.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 200
    r = await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    assert r.status_code == 200 and r.json()["releasing"] is True
    t = calls(fake_stripe, "transfer")[0]
    assert t["amount_cents"] == 3000 and t["charge_id"] == "ch_1" and t["destination"] == "acct_123"
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    assert (await mine(client))["status"] == "released"
    await pro.aclose()


# ── 2. declined / failed payment: the deal never hangs ──
async def test_async_failure_then_pay_again(client, db, monkeypatch, fake_stripe):
    counting_checkout(monkeypatch, fake_stripe)
    job, pro = await deal(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = await mine(client)
    await send_event(client, "checkout.session.completed", session("cs_test_1", p["id"], status="unpaid"))
    await send_event(client, "checkout.session.async_payment_failed", session("cs_test_1", p["id"], status="unpaid"))
    assert (await mine(client))["status"] == "failed"
    # Stripe reports a failed async session as "complete": it must not block a new attempt
    monkeypatch.setattr(ss, "checkout_state", lambda sid: ("complete", None))
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.status_code == 200 and r.json()["url"].endswith("cs_test_2")
    assert calls(fake_stripe, "checkout")[1]["attempt"] == "cs_test_1"
    await send_event(client, "checkout.session.completed", session("cs_test_2", p["id"], intent="pi_2"))
    p2 = await mine(client)
    assert p2["status"] == "held" and p2["id"] == p["id"]  # same row reused (job_id is unique)
    await pro.aclose()


async def test_failure_of_a_retry_after_expiry_is_recorded(client, db, monkeypatch, fake_stripe):
    counting_checkout(monkeypatch, fake_stripe)
    job, pro = await deal(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = await mine(client)
    await send_event(client, "checkout.session.expired", session("cs_test_1", p["id"], status="unpaid"))
    assert (await mine(client))["status"] == "cancelled"
    monkeypatch.setattr(ss, "checkout_state", lambda sid: ("expired", None))
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    await send_event(client, "checkout.session.async_payment_failed", session("cs_test_2", p["id"], status="unpaid"))
    assert (await mine(client))["status"] == "failed"
    # a stale failure of the old session does not touch anything
    await send_event(client, "checkout.session.async_payment_failed", session("cs_test_1", p["id"], status="unpaid"))
    assert (await mine(client))["status"] == "failed"
    await pro.aclose()


async def test_cancel_expires_retry_session_after_failure(client, db, monkeypatch, fake_stripe):
    """Status stays 'failed' while the retry session is open: cancelling must still close that session."""
    counting_checkout(monkeypatch, fake_stripe)
    job, pro = await deal(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = await mine(client)
    await send_event(client, "checkout.session.async_payment_failed", session("cs_test_1", p["id"], status="unpaid"))
    monkeypatch.setattr(ss, "checkout_state", lambda sid: ("complete", None))
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert (await client.post(f"/api/payments/jobs/{job['id']}/cancel")).status_code == 200
    assert [c[0] for c in fake_stripe if c[0] == "expire"] and fake_stripe[-1][1] == ("cs_test_2",)
    await pro.aclose()


# ── 3. Checkout closed / expired ──
async def test_expired_then_pay_again_and_late_expiry_ignored(client, db, monkeypatch, fake_stripe):
    counting_checkout(monkeypatch, fake_stripe)
    job, pro = await deal(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = await mine(client)
    await send_event(client, "checkout.session.expired", session("cs_test_1", p["id"], status="unpaid"))
    assert (await mine(client))["status"] == "cancelled"
    monkeypatch.setattr(ss, "checkout_state", lambda sid: ("expired", None))
    assert (await client.post(f"/api/payments/jobs/{job['id']}/checkout")).json()["url"].endswith("cs_test_2")
    await send_event(client, "checkout.session.completed", session("cs_test_2", p["id"], intent="pi_2"))
    assert (await mine(client))["status"] == "held"
    await send_event(client, "checkout.session.expired", session("cs_test_2", p["id"]))  # out of order
    assert (await mine(client))["status"] == "held"
    await pro.aclose()


# ── 4. double click / two tabs ──
async def test_double_click_reuses_open_session(client, db, monkeypatch, fake_stripe):
    job, pro = await deal(client, db)
    u1 = (await client.post(f"/api/payments/jobs/{job['id']}/checkout")).json()["url"]
    monkeypatch.setattr(ss, "checkout_state", lambda sid: ("open", u1))
    u2 = (await client.post(f"/api/payments/jobs/{job['id']}/checkout")).json()["url"]
    assert u1 == u2
    assert len(calls(fake_stripe, "checkout")) == 1 and not calls(fake_stripe, "expire")
    await pro.aclose()


async def test_concurrent_checkout_creates_one_session(client, db, monkeypatch, fake_stripe):
    job, pro = await deal(client, db)
    monkeypatch.setattr(ss, "checkout_state", lambda sid: ("open", "https://checkout.stripe.test/cs_test_1"))
    r1, r2 = await asyncio.gather(client.post(f"/api/payments/jobs/{job['id']}/checkout"),
                                  client.post(f"/api/payments/jobs/{job['id']}/checkout"))
    assert r1.status_code == r2.status_code == 200 and r1.json() == r2.json()
    assert len(calls(fake_stripe, "checkout")) == 1
    await pro.aclose()


# ── 5. cancellation and disputes ──
async def test_cancel_before_any_payment(client, db, fake_stripe):
    job, pro = await deal(client, db)
    r = await client.post(f"/api/payments/jobs/{job['id']}/cancel")
    assert r.status_code == 200 and r.json() is None
    assert (await client.get(f"/api/jobs/{job['id']}")).json()["status"] == "cancelled"
    assert not calls(fake_stripe, "refund")
    await pro.aclose()


async def test_after_done_client_opens_dispute_instead_of_refund(client, db, fake_stripe):
    job, pro = await deal(client, db)
    p = await pay(client, job)
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    r = await client.post(f"/api/payments/jobs/{job['id']}/cancel")
    assert r.status_code == 409 and "disputa" in r.json()["detail"]
    assert not calls(fake_stripe, "refund")

    assert (await pro.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "No me paga nunca"})).status_code == 403
    r = await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "Faltan los azulejos del baño"})
    assert r.status_code == 200 and r.json()["dispute_open"] is True and r.json()["status"] == "held"
    assert (await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "Otra vez lo mismo"})).status_code == 409
    assert any("disputa" in t for t in await system_texts(db, job["id"]))
    # frozen: no confirm, no cancel
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 409
    assert (await client.post(f"/api/payments/jobs/{job['id']}/cancel")).status_code == 409

    # admin API: only ADMIN_EMAILS
    assert (await client.get("/api/admin/disputes")).status_code == 403
    assert (await pro.get("/api/admin/disputes")).status_code == 403
    assert (await resolve(pro, p["id"], "release")).status_code == 403
    assert (await new_client().get("/api/admin/disputes")).status_code == 401
    adm = await admin_client()
    lst = (await adm.get("/api/admin/disputes")).json()["items"]
    assert [d["payment_id"] for d in lst] == [p["id"]] and lst[0]["reason"] == "Faltan los azulejos del baño"
    assert (await resolve(adm, p["id"], "steal")).status_code == 422
    r = await resolve(adm, p["id"], "refund")
    assert r.status_code == 200 and r.json()["row"]["refund_requested"] is True
    assert r.json()["row"]["state"] == "resolved_client" and r.json()["actions"]["refund"] is False
    assert calls(fake_stripe, "refund")[0]["payment_intent_id"] == "pi_1"
    assert (await resolve(adm, p["id"], "release")).status_code == 409
    await send_event(client, "charge.refunded", {"id": "ch_1", "object": "charge", "refunded": True,
                                                 "payment_intent": "pi_1"})
    p = await mine(client)
    assert p["status"] == "refunded" and p["job_status"] == "cancelled"
    assert await open_ids(adm) == []
    for c in (pro, adm):
        await c.aclose()


async def test_admin_releases_disputed_payment(client, db, fake_stripe):
    job, pro = await deal(client, db)
    p = await pay(client, job)
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "No estoy conforme con el acabado"})
    adm = await admin_client()
    r = await resolve(adm, p["id"], "release")
    assert r.status_code == 200 and r.json()["row"]["transfer_state"] == "requested"
    assert calls(fake_stripe, "transfer")[0]["amount_cents"] == p["payout_cents"]
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    assert (await mine(client))["status"] == "released"
    await pro.aclose()
    await adm.aclose()


async def test_admin_refund_after_transfer_reverses_it(client, db, fake_stripe):
    job, pro = await deal(client, db)
    p = await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    assert (await client.post(f"/api/payments/jobs/{job['id']}/cancel")).status_code == 409
    adm = await admin_client()
    assert (await resolve(adm, p["id"], "refund")).status_code == 404  # no dispute: not an admin case
    # support opened a dispute after the payout (e.g. the client complained by mail)
    await db.execute(update(Payment).where(Payment.id == p["id"]).values(
        dispute_opened_at=datetime.now(timezone.utc), dispute_reason="Reclamación por correo tras el pago"))
    await db.commit()
    assert (await resolve(adm, p["id"], "release")).status_code == 409
    d = (await adm.get(f"/api/admin/disputes/{p['id']}")).json()
    assert d["preview"]["refund"]["contractor_returns_cents"] == p["payout_cents"]
    r = await resolve(adm, p["id"], "refund")
    assert r.status_code == 200
    names = [c[0] for c in fake_stripe if c[0] in ("reversal", "refund")]
    assert names == ["reversal", "refund"]  # money comes back from the contractor first
    assert calls(fake_stripe, "reversal")[0]["transfer_id"] == "tr_1"
    await send_event(client, "charge.refunded", {"id": "ch_1", "object": "charge", "refunded": True,
                                                 "payment_intent": "pi_1"})
    assert (await mine(client))["status"] == "refunded"
    await pro.aclose()
    await adm.aclose()


async def test_admin_cannot_resolve_without_dispute(client, db):
    job, pro = await deal(client, db)
    p = await pay(client, job)
    adm = await admin_client()
    assert (await resolve(adm, p["id"], "refund")).status_code == 404
    assert (await resolve(adm, 9999, "refund")).status_code == 404
    await pro.aclose()
    await adm.aclose()


# ── 6. no confirmation after "done": reminders + auto-confirm ──
async def test_reminders_then_auto_confirm(client, db, fake_stripe):
    job, pro = await deal(client, db)
    p = await pay(client, job)
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    base = len(await system_texts(db, job["id"]))

    await set_done_ago(db, job["id"], timedelta(hours=settings.REMIND_CONFIRM_HOURS + 1))
    await chat.run_reminders()
    await chat.run_reminders()
    texts = (await system_texts(db, job["id"]))[base:]
    assert len(texts) == 1 and "Recordatorio" in texts[0]

    await set_done_ago(db, job["id"], timedelta(hours=settings.REMIND_CONFIRM_FINAL_HOURS + 1))
    await chat.run_reminders()
    await chat.run_reminders()
    texts = (await system_texts(db, job["id"]))[base:]
    assert len(texts) == 2 and "automáticamente" in texts[1]
    assert not calls(fake_stripe, "transfer")

    await set_done_ago(db, job["id"], timedelta(days=settings.AUTO_CONFIRM_DAYS, hours=1))
    await chat.run_reminders()
    await chat.run_reminders()
    assert len(calls(fake_stripe, "transfer")) == 1
    assert calls(fake_stripe, "transfer")[0]["amount_cents"] == p["payout_cents"]
    texts = (await system_texts(db, job["id"]))[base:]
    assert len(texts) == 3 and "confirmado automáticamente" in texts[2]
    assert (await mine(client))["releasing"] is True
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    assert (await mine(client))["status"] == "released"
    await pro.aclose()


async def test_no_auto_confirm_while_dispute_open(client, db, fake_stripe):
    job, pro = await deal(client, db)
    await pay(client, job)
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "La ducha pierde agua"})
    base = len(await system_texts(db, job["id"]))
    await set_done_ago(db, job["id"], timedelta(days=settings.AUTO_CONFIRM_DAYS + 3))
    await chat.run_reminders()
    assert not calls(fake_stripe, "transfer")
    assert len(await system_texts(db, job["id"])) == base  # no reminders either
    await pro.aclose()


async def test_auto_confirm_transfer_error_is_retried(client, db, monkeypatch, fake_stripe):
    job, pro = await deal(client, db)
    await pay(client, job)
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    await set_done_ago(db, job["id"], timedelta(days=settings.AUTO_CONFIRM_DAYS + 1))

    def broken(**kw):
        fake_stripe.append(("transfer", (), kw))
        raise stripe.InvalidRequestError("Destination account is restricted", param="destination")
    monkeypatch.setattr(ss, "create_transfer", broken)
    await chat.run_reminders()
    p = await mine(client)
    assert p["status"] == "held" and p["releasing"] is False and p["transfer_error"]
    monkeypatch.setattr(ss, "create_transfer", lambda **kw: fake_stripe.append(("transfer", (), kw)) or "tr_9")
    await chat.run_reminders()
    attempts = [c["attempt"] for c in calls(fake_stripe, "transfer")]
    assert attempts == [0, 1]  # a definitive Stripe error needs a new idempotency key
    p = await mine(client)
    assert p["releasing"] is True and p["transfer_error"] is None
    await pro.aclose()


# ── 7. bank dispute / chargeback ──
def dispute(status="needs_response", intent="pi_1"):
    return {"id": "du_1", "object": "dispute", "charge": "ch_1", "payment_intent": intent, "amount": 123456,
            "status": status, "reason": "fraudulent", "metadata": {}}


async def test_chargeback_freezes_then_won(client, db, fake_stripe):
    job, pro = await deal(client, db)
    await pay(client, job)
    await send_event(client, "charge.dispute.created", dispute(intent=None))  # found through the charge id
    p = await mine(client)
    assert p["status"] == "disputed"
    assert any("banco" in t for t in await system_texts(db, job["id"]))
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 409
    assert (await client.post(f"/api/payments/jobs/{job['id']}/cancel")).status_code == 409
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    await set_done_ago(db, job["id"], timedelta(days=settings.AUTO_CONFIRM_DAYS + 1))
    await chat.run_reminders()
    assert not calls(fake_stripe, "transfer")
    await send_event(client, "charge.dispute.closed", dispute(status="won"))
    assert (await mine(client))["status"] == "held"
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 200
    await pro.aclose()


async def test_chargeback_lost(client, db):
    job, pro = await deal(client, db)
    await pay(client, job)
    await send_event(client, "charge.dispute.created", dispute())
    await send_event(client, "charge.dispute.closed", dispute(status="lost"))
    p = await mine(client)
    assert p["status"] == "refunded" and p["job_status"] == "cancelled"
    await pro.aclose()


async def test_chargeback_after_release(client, db):
    job, pro = await deal(client, db)
    p = await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    await send_event(client, "charge.dispute.created", dispute())
    assert (await mine(client))["status"] == "disputed"
    adm = await admin_client()
    assert await open_ids(adm) == [p["id"]]
    await send_event(client, "charge.dispute.closed", dispute(status="won"))
    p = await mine(client)
    assert p["status"] == "released" and p["job_status"] == "completed"
    await pro.aclose()
    await adm.aclose()


async def chargeback_lost_after_transfer(client, db):
    job, pro = await deal(client, db)
    p = await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    await send_event(client, "charge.dispute.created", dispute())
    await send_event(client, "charge.dispute.closed", dispute(status="lost"))
    return job, pro


async def test_chargeback_lost_after_transfer_reverses_it(client, db, fake_stripe):
    job, pro = await chargeback_lost_after_transfer(client, db)
    assert [c["transfer_id"] for c in calls(fake_stripe, "reversal")] == ["tr_1"]
    assert (await mine(client))["status"] == "refunded"
    assert any("recuperado la transferencia" in t for t in await system_texts(db, job["id"]))
    # a replayed event does not reverse twice
    await send_event(client, "charge.dispute.closed", dispute(status="lost"))
    assert len(calls(fake_stripe, "reversal")) == 1
    await pro.aclose()


async def test_chargeback_lost_reversal_failure_is_logged(client, db, monkeypatch, caplog):
    import stripe

    def boom(**kw):
        raise stripe.InvalidRequestError("Insufficient funds in the connected account", None)
    monkeypatch.setattr(ss, "reverse_transfer", boom)
    job, pro = await chargeback_lost_after_transfer(client, db)
    assert (await mine(client))["status"] == "refunded"  # the webhook itself still succeeds
    assert "Recover it manually" in caplog.text
    await pro.aclose()


async def test_transfer_created_during_chargeback(client, db):
    """Transfer requested, then the bank dispute arrives before transfer.created: nothing gets lost."""
    job, pro = await deal(client, db)
    p = await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    await send_event(client, "charge.dispute.created", dispute())
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    assert (await mine(client))["status"] == "disputed"
    await send_event(client, "charge.dispute.closed", dispute(status="won"))
    p = await mine(client)
    assert p["status"] == "released" and p["job_status"] == "completed"
    assert (await pro.get("/api/contractors/me")).json()["jobs_completed"] == 1
    await pro.aclose()


# ── 8. contractor account problems / Stripe errors ──
async def test_contractor_disabled_after_payment(client, db, monkeypatch, fake_stripe):
    job, pro = await deal(client, db)
    await pay(client, job)
    await send_event(client, "account.updated", {"id": "acct_123", "object": "account", "details_submitted": True,
                                                 "capabilities": {"transfers": "inactive"}})
    monkeypatch.setattr(ss, "account_ready", lambda acct: False)
    r = await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    assert r.status_code == 409 and "profesional" in r.json()["detail"]
    p = await mine(client)
    assert p["status"] == "held" and p["releasing"] is False and not calls(fake_stripe, "transfer")
    # the account is fine again but account.updated was missed: confirm asks Stripe directly
    monkeypatch.setattr(ss, "account_ready", lambda acct: True)
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 200
    await pro.aclose()


async def test_transfer_error_keeps_payment_held_and_retry(client, db, monkeypatch, fake_stripe):
    job, pro = await deal(client, db)
    await pay(client, job)

    def broken(**kw):
        fake_stripe.append(("transfer", (), kw))
        raise stripe.InvalidRequestError("Insufficient capabilities for transfer", param="destination")
    monkeypatch.setattr(ss, "create_transfer", broken)
    r = await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    assert r.status_code == 502 and "Stripe" in r.json()["detail"]
    p = await mine(client)
    assert p["status"] == "held" and p["releasing"] is False and p["transfer_error"]
    monkeypatch.setattr(ss, "create_transfer", lambda **kw: fake_stripe.append(("transfer", (), kw)) or "tr_2")
    r = await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    assert r.status_code == 200 and r.json()["releasing"] is True and r.json()["transfer_error"] is None
    assert [c["attempt"] for c in calls(fake_stripe, "transfer")] == [0, 1]
    await pro.aclose()


async def test_transfer_network_error_keeps_idempotency_key(client, db, monkeypatch, fake_stripe):
    """Unknown outcome (network): the retry must reuse the key so Stripe cannot transfer twice."""
    job, pro = await deal(client, db)
    await pay(client, job)

    def down(**kw):
        fake_stripe.append(("transfer", (), kw))
        raise stripe.APIConnectionError("network down")
    monkeypatch.setattr(ss, "create_transfer", down)
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 502
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 502
    assert [c["attempt"] for c in calls(fake_stripe, "transfer")] == [0, 0]
    await pro.aclose()


# ── 9. webhooks ──
async def test_unknown_event_type_is_acknowledged(client):
    r = await send_event(client, "customer.created", {"id": "cus_1", "object": "customer"})
    assert r.status_code == 200 and r.json() == {"received": True}


async def test_refund_event_before_completion(client, db, fake_stripe):
    """charge.refunded can be processed before checkout.session.completed (e.g. a refund made at once)."""
    job, pro = await deal(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = await mine(client)
    meta = {"payment_id": str(p["id"]), "env": ss.env_tag()}
    await send_event(client, "charge.refunded", {"id": "ch_1", "object": "charge", "refunded": True,
                                                 "payment_intent": "pi_1", "metadata": meta})
    assert (await mine(client))["status"] == "refunded"
    await send_event(client, "checkout.session.completed", session("cs_test_1", p["id"]))
    p = await mine(client)
    assert p["status"] == "refunded" and p["job_status"] == "cancelled"
    assert not calls(fake_stripe, "refund")
    await pro.aclose()


async def test_refund_of_duplicate_charge_does_not_touch_payment(client, db):
    job, pro = await deal(client, db)
    p = await pay(client, job)  # pi_1 held
    await send_event(client, "charge.refunded", {"id": "ch_2", "object": "charge", "refunded": True,
                                                 "payment_intent": "pi_2",
                                                 "metadata": {"payment_id": str(p["id"]), "env": ss.env_tag()}})
    assert (await mine(client))["status"] == "held"
    await pro.aclose()


# ── 10. tampering / permissions ──
async def test_amount_from_browser_ignored(client, db, fake_stripe):
    job, pro = await deal(client, db, price=5000)
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout", json={"amount_cents": 1, "quote_id": 999})
    assert r.status_code == 200
    assert calls(fake_stripe, "checkout")[0]["amount_cents"] == 5000
    await pro.aclose()


async def test_concurrent_accepts_only_one_wins(client, db):
    await make_user(client)
    job = await make_job(client)
    pros = [new_client(), new_client()]
    ids = []
    for i, pc in enumerate(pros):
        await make_pro(pc, email=f"pro{i}@test.es")
        ids.append((await quote(pc, job["id"], price=10000 + i))["id"])
    r = await asyncio.gather(*(client.post(f"/api/quotes/{q}/accept") for q in ids))
    assert sorted(x.status_code for x in r) == [200, 409]
    n = await db.scalar(select(func.count(Quote.id)).where(Quote.job_id == job["id"],
                                                           Quote.status == QuoteStatus.accepted))
    assert n == 1
    for pc in pros:
        await pc.aclose()


async def test_price_cannot_change_after_acceptance(client, db):
    job, pro = await deal(client, db, price=5000)
    r = await pro.post(f"/api/jobs/{job['id']}/quotes", json={"price_cents": 999999, "message": "Ahora cuesta más"})
    assert r.status_code == 409
    me = (await pro.get("/api/auth/me")).json()
    cid = (await client.get("/api/conversations")).json()[0]["id"]
    r = await pro.post(f"/api/conversations/{cid}/quote", json={"price_cents": 999999, "message": "Ahora cuesta más"})
    assert r.status_code >= 400
    assert (await db.scalar(select(Quote.price_cents).where(Quote.job_id == job["id"],
                                                            Quote.contractor_id == me["id"]))) == 5000
    await pro.aclose()


async def test_job_with_payment_cannot_be_deleted(client, db):
    job, pro = await deal(client, db)
    await pay(client, job)
    assert (await client.delete(f"/api/jobs/{job['id']}")).status_code == 409
    await pro.aclose()


async def test_only_owner_pays_confirms_cancels_disputes(client, db):
    job, pro = await deal(client, db)
    await pay(client, job)
    eve = new_client()
    await make_user(eve, email="eve@test.es", name="Eve")
    for act in ("checkout", "confirm", "cancel"):
        assert (await eve.post(f"/api/payments/jobs/{job['id']}/{act}")).status_code == 403
    assert (await eve.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "No es mi obra pero..."})).status_code == 403
    other = new_client()
    await make_pro(other, email="other@test.es")
    assert (await other.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 404
    assert (await eve.post(f"/api/payments/jobs/{job['id']}/done")).status_code == 403
    for c in (pro, eve, other):
        await c.aclose()


# ── coordinator follow-ups ──
async def test_disputed_payment_still_protects_chat(client, db, fake_stripe):
    """A bank dispute must not bring back the 'pay inside ObraMap' contact warning."""
    job, pro = await deal(client, db)
    await pay(client, job)
    await send_event(client, "charge.dispute.created", dispute())
    assert (await mine(client))["status"] == "disputed"
    assert await chat.payment_protected(db, job["id"]) is True
    cid = (await client.get("/api/conversations")).json()[0]["id"]
    assert (await client.get(f"/api/conversations/{cid}")).json()["protected"] is True
    await pro.aclose()


async def test_quote_form_is_rate_limited(client):
    """POST /jobs/{id}/quotes had no limit (the chat proposal card already used message_limiter)."""
    await make_user(client)
    job = await make_job(client)
    pro = new_client()
    await make_pro(pro)
    codes = [(await pro.post(f"/api/jobs/{job['id']}/quotes",
                             json={"price_cents": 200000 + i, "days": 7, "message": "Lo hago en una semana"})).status_code
             for i in range(21)]
    assert codes[0] == 201 and 429 not in codes[:20] and codes[20] == 429  # re-quotes are 409, the 21st is limited
    await pro.aclose()


async def test_chat_detail_knows_about_open_dispute(client, db, fake_stripe):
    """The chat deal bar must stop offering «Confirmar» once the client opened a dispute."""
    job, pro = await deal(client, db)
    await pay(client, job)
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    cid = (await client.get("/api/conversations")).json()[0]["id"]
    assert (await client.get(f"/api/conversations/{cid}")).json()["dispute_open"] is False
    await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": "Faltan los azulejos del baño"})
    assert (await client.get(f"/api/conversations/{cid}")).json()["dispute_open"] is True
    assert (await pro.get(f"/api/conversations/{cid}")).json()["dispute_open"] is True
    await pro.aclose()


async def test_chargeback_before_checkout_completed(client, db, monkeypatch, fake_stripe):
    """Seen in E2E (card 0259): charge.dispute.created arrived before checkout.session.completed.
    The payment had no intent/charge yet → the dispute was dropped and the money could be transferred."""
    job, pro = await deal(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = await mine(client)
    monkeypatch.setattr(ss, "intent_metadata",
                        lambda pi: {"payment_id": str(p["id"]), "env": ss.env_tag()} if pi == "pi_1" else {})
    await send_event(client, "charge.dispute.created", dispute())          # early: found through the intent
    assert (await mine(client))["status"] == "disputed"
    sess = {"id": "cs_test_1", "object": "checkout.session", "payment_status": "paid", "payment_intent": "pi_1",
            "metadata": {"payment_id": str(p["id"]), "job_id": str(job["id"]), "env": ss.env_tag()}}
    await send_event(client, "checkout.session.completed", sess)          # late: must not undo the dispute
    assert (await mine(client))["status"] == "disputed"
    assert not calls(fake_stripe, "refund")                               # not mistaken for a duplicate charge
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 409
    assert not calls(fake_stripe, "transfer")
    assert any("banco" in t for t in await system_texts(db, job["id"]))
    await pro.aclose()


async def test_early_chargeback_of_foreign_intent_ignored(client, db, monkeypatch, fake_stripe):
    """Same account, other deployment: an unknown intent tagged by another env must not touch our payments."""
    job, pro = await deal(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = await mine(client)
    monkeypatch.setattr(ss, "intent_metadata", lambda pi: {"payment_id": str(p["id"]), "env": "someoneelse"})
    assert (await send_event(client, "charge.dispute.created", dispute())).status_code == 200
    assert (await mine(client))["status"] == "pending"
    await pro.aclose()
