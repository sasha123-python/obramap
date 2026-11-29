"""admin.html end to end at phone width, Stripe test mode: the client pays with 4242 → the contractor marks
«Hecho» → the client opens a dispute → the admin decides on a 375 px screen: «Devolver al cliente» on one deal,
«Pagar al profesional» on another → the amounts in Stripe are exact. Run like test_payments_e2e.py."""
import time

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import BASE, PWD, own_errors
from tests.e2e.test_payments_e2e import complete_sessions, fee, our_transfers, pay_via_dashboard

pytestmark = pytest.mark.e2e


def disputed(deal, client_api, pro_api, client_ctx, price):
    d = deal(price, chat=True, title="E2E disputa admin")
    pg, p = pay_via_dashboard(client_ctx, client_api, d["job_id"])  # real Checkout, card 4242
    pg.close()
    pro_api.post(f"/payments/jobs/{d['job_id']}/done")
    client_api.post(f"/payments/jobs/{d['job_id']}/dispute", {"reason": "E2E: faltan remates en la cocina"})
    return d, p


def decide_on_phone(ctx, payment_id, action, expect_client, expect_pro):
    page = ctx.new_page()
    page.goto(f"{BASE}/admin.html")
    assert page.evaluate("document.documentElement.scrollWidth") <= 375, "horizontal scroll at 375 px"
    card = page.locator(f'.adm-row[data-id="{payment_id}"]')
    expect(card).to_be_visible(timeout=15000)
    card.click()
    btn = page.locator(f'[data-resolve="{action}"]')
    expect(btn).to_be_visible()
    btn.click()
    expect(page.locator("#resolveOverlay")).to_have_class(r"overlay open", timeout=5000)
    split = page.locator("#resSplit")
    expect(split).to_contain_text(expect_client)
    expect(split).to_contain_text(expect_pro)
    page.fill("#resComment", "E2E: revisado el chat y las fotos con las dos partes.")
    page.fill("#resPass", PWD)
    page.click("#resSubmit")
    expect(page.locator("#toast")).to_contain_text("Avisamos a las dos partes", timeout=30000)
    # the same dispute cannot be decided twice: the buttons are gone, the API says 409
    expect(page.locator(f'[data-resolve="{action}"]')).to_have_count(0)
    page.close()


def test_admin_phone_refund_and_release(deal, client_api, pro_api, admin_api, client_ctx, admin_phone_ctx,
                                        stripe_client, env_tag, console_errors):
    since = int(time.time())
    (d1, p1), (d2, p2) = (disputed(deal, client_api, pro_api, client_ctx, 3333),
                          disputed(deal, client_api, pro_api, client_ctx, 2500))

    decide_on_phone(admin_phone_ctx, p1["id"], "refund", "33,33", "0,00")
    p = client_api.wait_payment(d1["job_id"], lambda p: p["status"] == "refunded", what="admin refund")
    pi = complete_sessions(stripe_client, env_tag, p["id"], since)[0].payment_intent
    assert [r.amount for r in stripe_client.v1.refunds.list({"payment_intent": pi}).data] == [3333]
    assert not our_transfers(stripe_client, env_tag, d1["job_id"])

    decide_on_phone(admin_phone_ctx, p2["id"], "release", "0,00", "22,50")
    client_api.wait_payment(d2["job_id"], lambda p: p["status"] == "released", what="admin release")
    tr = our_transfers(stripe_client, env_tag, d2["job_id"])
    assert len(tr) == 1 and tr[0].amount == 2500 - fee(2500) == 2250

    again = admin_api.http.post(f"/admin/disputes/{p2['id']}/resolve",
                                json={"action": "refund", "comment": "E2E: segundo intento", "password": PWD})
    assert again.status_code == 409
    journal = admin_api.get("/admin/actions?limit=50")
    mine = [(a["payment_id"], a["action"], a["amount_cents"]) for a in journal if a["action"] != "view_chat"]
    assert (p1["id"], "refund", 3333) in mine and (p2["id"], "release", 2250) in mine
    assert not own_errors(console_errors), console_errors
