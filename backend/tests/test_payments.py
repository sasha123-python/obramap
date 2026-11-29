import hashlib
import hmac
import json
import time
from itertools import count

import pytest
from sqlalchemy import select, update

from app.core.config import settings
from app.models.contractor_profile import ContractorProfile
from app.models.payment import Payment
from app.services import stripe_service as ss
from app.services.email import OUTBOX
from tests.conftest import make_job, make_pro, make_user, quote
from tests.test_jobs import new_client

SECRET = "whsec_test_secret"
_ev = count(1)


@pytest.fixture(autouse=True)
def fake_stripe(monkeypatch):
    calls = []
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_dummy")
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(settings, "PLATFORM_FEE_PERCENT", 10)

    def rec(name, ret):
        def f(*a, **k):
            calls.append((name, a, k))
            return ret
        return f

    monkeypatch.setattr(ss, "create_connected_account", rec("account", "acct_123"))
    monkeypatch.setattr(ss, "onboarding_link", rec("link", "https://connect.stripe.test/onb"))
    monkeypatch.setattr(ss, "account_ready", rec("ready", True))
    monkeypatch.setattr(ss, "create_checkout", rec("checkout", ("cs_test_1", "https://checkout.stripe.test/cs_test_1")))
    monkeypatch.setattr(ss, "expire_checkout", rec("expire", None))
    monkeypatch.setattr(ss, "checkout_state", rec("state", ("expired", None)))  # tests that need "open" override it
    monkeypatch.setattr(ss, "charge_of", rec("charge_of", "ch_1"))
    monkeypatch.setattr(ss, "intent_metadata", rec("intent_md", {}))  # tests that need ours override it
    monkeypatch.setattr(ss, "create_transfer", rec("transfer", "tr_1"))
    monkeypatch.setattr(ss, "create_refund", rec("refund", "re_1"))
    monkeypatch.setattr(ss, "reverse_transfer", rec("reversal", "trr_1"))
    monkeypatch.setattr(ss, "charge_fee", rec("charge_fee", 210))           # Stripe's card fee on the charge
    monkeypatch.setattr(ss, "transfer_reversed", rec("reversed", (0, 0)))  # tests that need a reversal override it
    return calls


def signed(event: dict, secret=SECRET):
    body = json.dumps(event)
    t = int(time.time())
    sig = hmac.new(secret.encode(), f"{t}.{body}".encode(), hashlib.sha256).hexdigest()
    return body, {"stripe-signature": f"t={t},v1={sig}", "content-type": "application/json"}


async def send_event(client, type_, obj, event_id=None):
    ev = {"id": event_id or f"evt_{next(_ev)}", "object": "event", "type": type_,
          "api_version": "2026-11-18.endive", "created": int(time.time()), "data": {"object": obj}}
    body, headers = signed(ev)
    return await client.post("/api/stripe/webhook", content=body, headers=headers)


async def scenario(client, db, ready=True, price=123456):
    """Client job + accepted quote from a contractor (onboarded to Stripe if ready)."""
    await make_user(client, name="Ana López")
    job = await make_job(client)
    pro = new_client()
    me = await make_pro(pro)
    q = await quote(pro, job["id"], price=price)
    assert (await client.post(f"/api/quotes/{q['id']}/accept")).status_code == 200
    if ready:
        await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == me["id"])
                         .values(stripe_account_id="acct_123", payouts_enabled=True))
        await db.commit()
    return job, pro


async def pay(client, job):
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.status_code == 200, r.text
    p = (await client.get("/api/payments/mine")).json()[0]
    sess = {"id": "cs_test_1", "object": "checkout.session", "payment_status": "paid",
            "payment_intent": "pi_1", "metadata": {"payment_id": str(p["id"]), "job_id": str(job["id"])}}
    assert (await send_event(client, "checkout.session.completed", sess)).status_code == 200
    return p


def test_fee_integer_math():
    assert ss.fee_for(123456) == 12346 and ss.fee_for(1000) == 100 and ss.fee_for(5) == 1
    assert isinstance(ss.fee_for(999), int)


def test_only_test_keys_accepted(monkeypatch):
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_live_xxx")
    ss.client.cache_clear()
    with pytest.raises(ss.StripeNotConfigured):
        ss.client()
    ss.client.cache_clear()


async def test_contractor_onboarding(client, fake_stripe):
    await make_pro(client)
    assert (await client.get("/api/payments/connect/status")).json() == {"has_account": False, "ready": False}
    r = await client.post("/api/payments/connect/onboard")
    assert r.json()["url"].startswith("https://connect.stripe.test")
    assert (await client.get("/api/payments/connect/status")).json() == {"has_account": True, "ready": True}
    await client.post("/api/payments/connect/onboard")
    assert [c[0] for c in fake_stripe].count("account") == 1  # account reused


async def test_checkout_requires_onboarded_contractor(client, db):
    job, pro = await scenario(client, db, ready=False)
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.status_code == 409 and "cobros" in r.json()["detail"]
    await pro.aclose()


async def test_event_from_other_deployment_ignored(client, db):
    """Dev and prod share the Stripe test account: an event tagged by another env never touches our payment."""
    job, pro = await scenario(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = (await client.get("/api/payments/mine")).json()[0]
    sess = {"id": "cs_test_1", "object": "checkout.session", "payment_status": "paid", "payment_intent": "pi_x",
            "metadata": {"payment_id": str(p["id"]), "job_id": str(job["id"]), "env": "otherenv00"}}
    assert (await send_event(client, "checkout.session.completed", sess)).status_code == 200
    assert (await client.get("/api/payments/mine")).json()[0]["status"] == "pending"
    sess["metadata"]["env"] = ss.env_tag()
    assert (await send_event(client, "checkout.session.completed", sess)).status_code == 200
    assert (await client.get("/api/payments/mine")).json()[0]["status"] == "held"
    await pro.aclose()


async def test_checkout_rechecks_stripe_when_webhook_missed(client, db, monkeypatch, fake_stripe):
    """Onboarding unfinished in Stripe → clear 409; finished but account.updated never arrived → checkout works."""
    job, pro = await scenario(client, db, ready=False)
    me = (await pro.get("/api/auth/me")).json()
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == me["id"])
                     .values(stripe_account_id="acct_7", payouts_enabled=False))
    await db.commit()
    monkeypatch.setattr(ss, "account_ready", lambda acct: False)
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.status_code == 409 and "completado sus datos en Stripe" in r.json()["detail"]
    monkeypatch.setattr(ss, "account_ready", lambda acct: True)
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout?conversation_id=999")
    assert r.status_code == 200 and r.json()["url"].startswith("https://checkout.stripe.test")
    assert [c[0] for c in fake_stripe].count("checkout") == 1
    await pro.aclose()


async def test_checkout_amount_and_fee_in_cents(client, db, fake_stripe):
    job, pro = await scenario(client, db, price=123456)
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.json()["url"].startswith("https://checkout.stripe.test")
    p = (await client.get("/api/payments/mine")).json()[0]
    assert p["status"] == "pending" and p["amount_cents"] == 123456
    assert p["fee_cents"] == 12346 and p["payout_cents"] == 111110
    kw = [c for c in fake_stripe if c[0] == "checkout"][0][2]
    assert kw["amount_cents"] == 123456
    assert (await pro.post(f"/api/payments/jobs/{job['id']}/checkout")).status_code == 403
    await pro.aclose()


async def test_full_flow_hold_release(client, db, fake_stripe):
    job, pro = await scenario(client, db)
    await pay(client, job)
    p = (await client.get("/api/payments/mine")).json()[0]
    assert p["status"] == "held"
    assert any("Pago reservado" in m["Subject"] for m in OUTBOX)
    r = await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    assert r.json()["status"] == "held" and r.json()["releasing"] is True  # webhook decides
    tkw = [c for c in fake_stripe if c[0] == "transfer"][0][2]
    assert tkw == {"payment_id": p["id"], "job_id": job["id"], "amount_cents": p["payout_cents"],
                   "destination": "acct_123", "charge_id": "ch_1", "attempt": 0}
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 409
    tr = {"id": "tr_1", "object": "transfer", "metadata": {"payment_id": str(p["id"])}}
    assert (await send_event(client, "transfer.created", tr)).status_code == 200
    p = (await client.get("/api/payments/mine")).json()[0]
    assert p["status"] == "released" and p["job_status"] == "completed"
    assert (await pro.get("/api/contractors/me")).json()["jobs_completed"] == 1
    assert any("Has cobrado" in m["Subject"] for m in OUTBOX)
    await pro.aclose()


async def test_webhook_rejects_bad_signature(client):
    ev = {"id": "evt_x", "object": "event", "type": "checkout.session.completed", "data": {"object": {}}}
    body, headers = signed(ev, secret="whsec_wrong")
    assert (await client.post("/api/stripe/webhook", content=body, headers=headers)).status_code == 400
    assert (await client.post("/api/stripe/webhook", content=body)).status_code == 400
    body2, headers2 = signed(ev)
    tampered = body2.replace("evt_x", "evt_y")
    assert (await client.post("/api/stripe/webhook", content=tampered, headers=headers2)).status_code == 400


async def test_webhook_idempotent(client, db):
    job, pro = await scenario(client, db)
    p = await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    tr = {"id": "tr_1", "object": "transfer", "metadata": {"payment_id": str(p["id"])}}
    r1 = await send_event(client, "transfer.created", tr, event_id="evt_same")
    r2 = await send_event(client, "transfer.created", tr, event_id="evt_same")
    assert r1.json() == {"received": True} and r2.json()["duplicate"] is True
    assert (await pro.get("/api/contractors/me")).json()["jobs_completed"] == 1
    await pro.aclose()


async def test_status_not_changed_without_webhook(client, db):
    job, pro = await scenario(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert (await client.get("/api/payments/mine")).json()[0]["status"] == "pending"
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 409
    await pro.aclose()


async def test_cancel_refunds_held_payment(client, db, fake_stripe):
    job, pro = await scenario(client, db)
    p = await pay(client, job)
    r = await client.post(f"/api/payments/jobs/{job['id']}/cancel")
    assert r.status_code == 200 and r.json()["refunding"] is True
    refund_kw = [c for c in fake_stripe if c[0] == "refund"][0][2]
    assert refund_kw == {"payment_id": p["id"], "payment_intent_id": "pi_1", "attempt": "1"}
    await send_event(client, "charge.refunded",
                     {"id": "ch_1", "object": "charge", "refunded": True, "payment_intent": "pi_1"})
    p = (await client.get("/api/payments/mine")).json()[0]
    assert p["status"] == "refunded" and p["job_status"] == "cancelled"
    assert any("Reembolso" in m["Subject"] for m in OUTBOX)
    assert any("cancelada" in m["Subject"] for m in OUTBOX)
    assert (await client.post(f"/api/payments/jobs/{job['id']}/confirm")).status_code == 409
    await pro.aclose()


async def test_cancel_after_release_refused(client, db):
    job, pro = await scenario(client, db)
    await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    assert (await client.post(f"/api/payments/jobs/{job['id']}/cancel")).status_code == 409
    await pro.aclose()


async def test_cancel_unpaid_then_late_payment_is_refunded(client, db, fake_stripe):
    job, pro = await scenario(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    await client.post(f"/api/payments/jobs/{job['id']}/cancel")
    assert any(c[0] == "expire" for c in fake_stripe)
    p = (await client.get("/api/payments/mine")).json()[0]
    sess = {"id": "cs_test_1", "payment_status": "paid", "payment_intent": "pi_1",
            "metadata": {"payment_id": str(p["id"]), "env": ss.env_tag()}}
    await send_event(client, "checkout.session.completed", sess)
    assert any(c[0] == "refund" for c in fake_stripe)
    await pro.aclose()


async def test_async_payment_failed(client, db):
    job, pro = await scenario(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    p = (await client.get("/api/payments/mine")).json()[0]
    meta = {"payment_id": str(p["id"])}
    await send_event(client, "checkout.session.completed",
                     {"id": "cs_test_1", "payment_status": "unpaid", "payment_intent": "pi_1", "metadata": meta})
    assert (await client.get("/api/payments/mine")).json()[0]["status"] == "pending"
    await send_event(client, "checkout.session.async_payment_failed", {"id": "cs_test_1", "metadata": meta})
    assert (await client.get("/api/payments/mine")).json()[0]["status"] == "failed"
    await pro.aclose()


async def test_account_updated_webhook(client, db):
    me = await make_pro(client)
    await db.execute(update(ContractorProfile).where(ContractorProfile.user_id == me["id"])
                     .values(stripe_account_id="acct_9", payouts_enabled=False))
    await db.commit()
    acct = {"id": "acct_9", "object": "account", "details_submitted": True, "capabilities": {"transfers": "active"}}
    await send_event(client, "account.updated", acct)
    prof = await db.scalar(select(ContractorProfile).where(ContractorProfile.user_id == me["id"])
                           .execution_options(populate_existing=True))
    assert prof.payouts_enabled is True


async def test_no_second_checkout_while_first_is_complete(client, db, monkeypatch, fake_stripe):
    job, pro = await scenario(client, db)
    await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    monkeypatch.setattr(ss, "checkout_state", lambda sid: ("complete", None))  # paid, webhook not here yet
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.status_code == 409
    assert [c[0] for c in fake_stripe].count("checkout") == 1
    await pro.aclose()


async def test_duplicate_paid_session_is_refunded(client, db, fake_stripe):
    job, pro = await scenario(client, db)
    p = await pay(client, job)  # pi_1 held
    dup = {"id": "cs_test_2", "payment_status": "paid", "payment_intent": "pi_2",
           "metadata": {"payment_id": str(p["id"]), "env": ss.env_tag()}}
    await send_event(client, "checkout.session.completed", dup)
    refunds = [c[2] for c in fake_stripe if c[0] == "refund"]
    assert refunds == [{"payment_id": p["id"], "payment_intent_id": "pi_2"}]
    assert (await client.get("/api/payments/mine")).json()[0]["status"] == "held"
    await pro.aclose()


async def test_untagged_paid_session_never_refunded(client, db, fake_stripe):
    """Incident 28.11: an old dev build refunded a prod charge it took for a duplicate of its own payment."""
    job, pro = await scenario(client, db)
    p = await pay(client, job)  # pi_1 held
    alien = {"id": "cs_other", "payment_status": "paid", "payment_intent": "pi_other",
             "metadata": {"payment_id": str(p["id"])}}  # same id, no env tag: not provably ours
    await send_event(client, "checkout.session.completed", alien)
    assert not [c for c in fake_stripe if c[0] == "refund"]
    assert (await client.get("/api/payments/mine")).json()[0]["status"] == "held"
    await pro.aclose()


async def test_refund_failed_allows_retry(client, db, fake_stripe):
    job, pro = await scenario(client, db)
    await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/cancel")
    await send_event(client, "refund.failed", {"id": "re_1", "object": "refund", "payment_intent": "pi_1",
                                               "status": "failed"})
    p = (await client.get("/api/payments/mine")).json()[0]
    assert p["status"] == "held" and p["refunding"] is False and p["job_status"] == "cancelled"
    assert any("No se pudo completar el reembolso" in m["Subject"] for m in OUTBOX)
    r = await client.post(f"/api/payments/jobs/{job['id']}/cancel")  # retry
    assert r.status_code == 200 and r.json()["refunding"] is True
    attempts = [c[2]["attempt"] for c in fake_stripe if c[0] == "refund"]
    assert attempts[0] == "1" and attempts[1].startswith("retry-")
    await pro.aclose()


async def test_stripe_error_is_502(client, db, monkeypatch):
    import stripe
    job, pro = await scenario(client, db)

    def boom(**kw):
        raise stripe.APIConnectionError("network down")
    monkeypatch.setattr(ss, "create_checkout", boom)
    r = await client.post(f"/api/payments/jobs/{job['id']}/checkout")
    assert r.status_code == 502
    await pro.aclose()


def test_fee_never_reaches_amount(monkeypatch):
    monkeypatch.setattr(settings, "PLATFORM_FEE_PERCENT", 50)
    assert ss.fee_for(1) == 0 and ss.fee_for(3) == 2


def test_money_columns_are_integers():
    cols = Payment.__table__.c
    assert all(str(cols[c].type) == "INTEGER" for c in ("amount_cents", "fee_cents"))
