"""admin.html API: access, re-auth, journal (append-only), exact amounts, chargeback lock, idempotency,
chat + mail to both parties. Stripe mocked (fake_stripe), webhooks signed for real."""
import asyncio
import time

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.models.payment import AdminAction
from app.services import stripe_service as ss
from app.services.email import OUTBOX
from tests.conftest import make_user
from tests.test_jobs import new_client
from tests.test_payments import fake_stripe, pay, send_event  # noqa: F401
from tests.test_payments_scenarios import (ADMIN, _admin, admin_client, calls, deal, dispute, resolve,  # noqa: F401
                                           system_texts)

REASON = "Faltan los azulejos del baño y hay humedad"


async def disputed_deal(client, db, price=3333):
    job, pro = await deal(client, db, price=price)
    p = await pay(client, job)
    await pro.post(f"/api/payments/jobs/{job['id']}/done")
    r = await client.post(f"/api/payments/jobs/{job['id']}/dispute", json={"reason": REASON})
    assert r.status_code == 200, r.text
    return job, pro, p


async def test_access_401_403_and_admin(client, db, fake_stripe):
    job, pro, p = await disputed_deal(client, db)
    anon = new_client()
    adm = await admin_client()
    urls = ["/api/admin/summary", "/api/admin/disputes", f"/api/admin/disputes/{p['id']}",
            f"/api/admin/disputes/{p['id']}/messages", "/api/admin/actions"]
    for u in urls:
        assert (await anon.get(u)).status_code == 401, u
        assert (await client.get(u)).status_code == 403, u   # the client of this very dispute (IDOR)
        assert (await pro.get(u)).status_code == 403, u      # the contractor of this very dispute
        assert (await adm.get(u)).status_code == 200, u
    assert (await resolve(client, p["id"], "refund", password="Secret123")).status_code == 403
    assert (await resolve(anon, p["id"], "refund")).status_code == 401
    assert (await client.get("/api/auth/me")).json()["is_admin"] is False
    assert (await adm.get("/api/auth/me")).json()["is_admin"] is True
    assert (await adm.get("/api/admin/summary")).json() == {"open": 1}
    assert not calls(fake_stripe, "refund")
    for c in (anon, adm, pro):
        await c.aclose()


async def test_list_detail_and_exact_amounts(client, db, fake_stripe):
    job, pro, p = await disputed_deal(client, db, price=3333)  # fee half-up 333, payout 3000
    adm = await admin_client()
    lst = (await adm.get("/api/admin/disputes")).json()
    assert lst["stats"] == {"open": 1, "blocked_cents": 3333, "resolved_30d": 0}
    [row] = lst["items"]
    assert row["kind"] == "internal" and row["state"] == "open" and row["reason"] == REASON
    assert (row["amount_cents"], row["fee_cents"], row["payout_cents"]) == (3333, 333, 3000)
    assert row["client"]["name"] == "Ana López" and row["contractor"]["email"] == "pro@test.es"
    assert (await adm.get("/api/admin/disputes", params={"q": "azulejos"})).json()["items"]
    assert not (await adm.get("/api/admin/disputes", params={"q": "nada-que-ver"})).json()["items"]
    assert not (await adm.get("/api/admin/disputes", params={"filter": "resolved"})).json()["items"]
    assert (await adm.get("/api/admin/disputes", params={"filter": "hack"})).status_code == 422

    d = (await adm.get(f"/api/admin/disputes/{p['id']}")).json()
    assert d["actions"] == {"refund": True, "release": True, "blocked_reason": None}
    assert d["preview"]["release"] == {"client_gets_cents": 0, "contractor_gets_cents": 3000,
                                       "contractor_returns_cents": 0, "platform_keeps_cents": 333 - 210,
                                       "stripe_fee_cents": 210, "stripe_fee_payer": "ObraMap"}
    assert d["preview"]["refund"] == {"client_gets_cents": 3333, "contractor_gets_cents": 0,
                                      "contractor_returns_cents": 0, "platform_keeps_cents": -210,
                                      "stripe_fee_cents": 210, "stripe_fee_payer": "ObraMap"}
    kinds = [t["kind"] for t in d["timeline"]]
    assert kinds[0] == "job" and {"quote", "checkout", "stripe", "done", "dispute"} <= set(kinds)
    assert any("Checkout" in t["text"] for t in d["timeline"])
    assert d["needs_password"] is True
    await pro.aclose()
    await adm.aclose()


async def test_rounding_of_fee_in_release(client, db, fake_stripe):
    job, pro, p = await disputed_deal(client, db, price=2055)  # 205,5 → 206 (half-up), payout 1849
    adm = await admin_client()
    assert (await resolve(adm, p["id"], "release")).status_code == 200
    assert calls(fake_stripe, "transfer")[0]["amount_cents"] == 2055 - 206 == 1849
    [a] = (await adm.get("/api/admin/actions")).json()
    assert a["action"] == "release" and a["amount_cents"] == 1849
    await pro.aclose()
    await adm.aclose()


async def test_reauth_comment_and_journal(client, db, fake_stripe):
    job, pro, p = await disputed_deal(client, db)
    adm = await admin_client()
    assert (await resolve(adm, p["id"], "refund", password="wrong-pass")).status_code == 403
    assert (await resolve(adm, p["id"], "refund", password=None)).status_code == 403
    assert (await resolve(adm, p["id"], "refund", comment="corto")).status_code == 422
    assert (await resolve(adm, p["id"], "refund", comment="          x         ")).status_code == 422
    assert not calls(fake_stripe, "refund")

    assert (await adm.get(f"/api/admin/disputes/{p['id']}/messages")).status_code == 200  # chat view is logged
    OUTBOX.clear()
    r = await resolve(adm, p["id"], "refund", comment="El baño no está terminado: se devuelve todo.")
    assert r.status_code == 200
    d = r.json()
    assert d["row"]["state"] == "resolved_client" and d["actions"]["refund"] is False
    assert [(j["action"], j["amount_cents"]) for j in d["journal"]] == [("refund", 3333), ("view_chat", None)]
    assert d["journal"][0]["admin_email"] == ADMIN and d["journal"][0]["comment"].startswith("El baño")
    assert calls(fake_stripe, "refund")[0]["payment_intent_id"] == "pi_1"

    # both parties: a system message in their chat and a mail with the decision
    texts = await system_texts(db, job["id"])
    assert "a favor del cliente" in texts[-1] and "se devuelve todo" in texts[-1] and "33,33 €" in texts[-1]
    mails = {m["To"]: m for m in OUTBOX if m["Subject"].startswith("Disputa resuelta")}
    assert set(mails) == {"ana@test.es", "pro@test.es"}
    for m in mails.values():
        assert "se devuelve todo" in m.get_body(("plain",)).get_content()
    assert "33,33 €" in mails["ana@test.es"].get_body(("plain",)).get_content()

    # a resolved dispute cannot be decided again, in either direction
    assert (await resolve(adm, p["id"], "release")).status_code == 409
    assert (await resolve(adm, p["id"], "refund")).status_code == 409
    assert len(calls(fake_stripe, "refund")) == 1 and not calls(fake_stripe, "transfer")
    await pro.aclose()
    await adm.aclose()


async def test_journal_is_append_only(client, db, fake_stripe):
    job, pro, p = await disputed_deal(client, db)
    adm = await admin_client()
    await adm.get(f"/api/admin/disputes/{p['id']}/messages")
    for sql in ("UPDATE admin_actions SET comment = 'borrado'", "DELETE FROM admin_actions"):
        with pytest.raises(DBAPIError, match="append-only"):
            await db.execute(text(sql))
        await db.rollback()
    assert (await db.scalar(select(AdminAction.action))) == "view_chat"
    await pro.aclose()
    await adm.aclose()


async def test_google_admin_types_confirmar(client, db, fake_stripe):
    job, pro, p = await disputed_deal(client, db)
    adm = await admin_client()
    await db.execute(text("UPDATE users SET password_hash = NULL, google_sub = 'g-boss' WHERE email = :e"), {"e": ADMIN})
    await db.commit()
    assert (await adm.get(f"/api/admin/disputes/{p['id']}")).json()["needs_password"] is False
    body = {"action": "release", "comment": "Trabajo terminado según las fotos.", "confirm": "otra cosa"}
    assert (await adm.post(f"/api/admin/disputes/{p['id']}/resolve", json=body)).status_code == 403
    body["confirm"] = "confirmar"
    assert (await adm.post(f"/api/admin/disputes/{p['id']}/resolve", json=body)).status_code == 200
    await pro.aclose()
    await adm.aclose()


async def test_double_click_and_two_tabs_one_decision(client, db, fake_stripe, monkeypatch):
    job, pro, p = await disputed_deal(client, db)
    real = ss.create_transfer

    def slow_transfer(**kw):  # Stripe takes a while: the second request must wait for the row lock
        time.sleep(0.3)
        return real(**kw)
    monkeypatch.setattr(ss, "create_transfer", slow_transfer)
    tab1, tab2 = await admin_client(), new_client()
    await tab2.post("/api/auth/login", json={"email": ADMIN, "password": "Secret123"})
    r1, r2 = await asyncio.gather(resolve(tab1, p["id"], "release"), resolve(tab2, p["id"], "refund"))
    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
    assert len(calls(fake_stripe, "transfer")) + len(calls(fake_stripe, "refund")) == 1
    assert len([a for a in (await tab1.get("/api/admin/actions")).json() if a["action"] != "view_chat"]) == 1
    for c in (pro, tab1, tab2):
        await c.aclose()


async def test_chargeback_blocks_money_actions(client, db, fake_stripe):
    job, pro, p = await disputed_deal(client, db)
    due = int(time.time()) + 5 * 86400 + 3600
    await send_event(client, "charge.dispute.created", {**dispute(), "evidence_details": {"due_by": due}})
    adm = await admin_client()
    [row] = (await adm.get("/api/admin/disputes", params={"filter": "chargebacks"})).json()["items"]
    assert row["kind"] == "chargeback" and row["state"] == "waiting_stripe" and row["days_left"] == 5
    assert row["reason"] == REASON  # the client's in-app reason stays visible
    d = (await adm.get(f"/api/admin/disputes/{p['id']}")).json()
    assert d["actions"]["refund"] is False and d["actions"]["release"] is False
    assert "Contracargo" in d["actions"]["blocked_reason"]
    assert d["chargeback"]["dashboard_url"].endswith("/test/disputes/du_1") and d["chargeback"]["outcome"] is None
    assert any(t["kind"] == "stripe" and "contracargo" in t["text"] for t in d["timeline"])
    assert (await resolve(adm, p["id"], "refund")).status_code == 409
    assert (await resolve(adm, p["id"], "release")).status_code == 409
    assert not calls(fake_stripe, "refund") and not calls(fake_stripe, "transfer")

    # Stripe closes it (won): the in-app dispute can be decided again
    await send_event(client, "charge.dispute.closed", dispute(status="won"))
    d = (await adm.get(f"/api/admin/disputes/{p['id']}")).json()
    assert d["chargeback"]["outcome"] == "won" and d["row"]["state"] == "open" and d["actions"]["release"] is True
    assert (await resolve(adm, p["id"], "release")).status_code == 200
    await pro.aclose()
    await adm.aclose()


async def test_lost_chargeback_after_transfer_shows_reversal(client, db, fake_stripe, monkeypatch):
    job, pro = await deal(client, db, price=5000)
    p = await pay(client, job)
    await client.post(f"/api/payments/jobs/{job['id']}/confirm")
    await send_event(client, "transfer.created", {"id": "tr_1", "object": "transfer",
                                                  "metadata": {"payment_id": str(p["id"])}})
    await send_event(client, "charge.dispute.created", dispute())
    await send_event(client, "charge.dispute.closed", dispute(status="lost"))
    adm = await admin_client()
    monkeypatch.setattr(ss, "transfer_reversed", lambda tid: (4500, 4500))
    d = (await adm.get(f"/api/admin/disputes/{p['id']}")).json()
    assert d["chargeback"]["outcome"] == "lost" and d["chargeback"]["reversal"] == "done"
    assert d["row"]["state"] == "resolved_client" and d["row"]["transfer_state"] == "reversed"
    monkeypatch.setattr(ss, "transfer_reversed", lambda tid: (0, 4500))
    assert (await adm.get(f"/api/admin/disputes/{p['id']}")).json()["chargeback"]["reversal"] == "failed"
    assert (await adm.get("/api/admin/disputes")).json()["stats"]["resolved_30d"] == 1
    await pro.aclose()
    await adm.aclose()


async def test_photos_only_through_admin_of_that_dispute(client, db, fake_stripe, tmp_path, monkeypatch):
    from app.api import admin as admin_api, conversations
    from tests.conftest import PNG
    monkeypatch.setattr(conversations, "CHAT_UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(admin_api, "CHAT_UPLOAD_DIR", tmp_path)
    job, pro, p = await disputed_deal(client, db)
    cid = (await client.get("/api/conversations")).json()[0]["id"]
    r = await client.post(f"/api/conversations/{cid}/photos", files={"file": ("a.png", PNG, "image/png")})
    assert r.status_code == 201, r.text
    adm = await admin_client()
    msgs = (await adm.get(f"/api/admin/disputes/{p['id']}/messages")).json()
    photo = next(m for m in msgs if m["photo_url"])
    assert photo["side"] == "client" and {m["side"] for m in msgs} >= {"client", "system"}
    assert (await adm.get(photo["photo_url"])).status_code == 200
    assert (await client.get(photo["photo_url"])).status_code == 403
    other_id = photo["id"] + 1000
    assert (await adm.get(f"/api/admin/disputes/{p['id']}/photos/{other_id}")).status_code == 404
    await pro.aclose()
    await adm.aclose()


def test_admin_emails_from_settings_are_lowercase():
    assert all(e == e.lower() for e in settings.ADMIN_EMAILS)
