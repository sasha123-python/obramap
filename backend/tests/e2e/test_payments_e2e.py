"""Payment E2E against a live LOCAL server, Stripe test mode and the hosted Checkout page.

Run (PowerShell, from backend/):
  1. docker compose up -d                                   (repo root; obramap-db)
  2. .\\.venv\\Scripts\\python -m uvicorn app.main:app --port 8000
  3. stripe listen … (README «Оплата» step 3, events + charge.dispute.created,charge.dispute.closed,
     payment_intent.payment_failed) --forward-to localhost:8000/api/stripe/webhook --forward-connect-to …
  4. $env:E2E="1"; .\\.venv\\Scripts\\python -m pytest tests/e2e -m e2e -v
Needs pro1@demo.es with a finished Stripe test onboarding (charges/payouts enabled).
"""
import re
import time

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import BASE, PWD, md, open_dispute_in_db, own_errors, sessions_for


def decision(action):
    return {"action": action, "comment": "E2E: decisión tras revisar el chat y las fotos.", "password": PWD}

pytestmark = pytest.mark.e2e

OK = "4242424242424242"
DECLINED = "4000000000000002"
NO_FUNDS = "4000000000009995"
THREE_DS = "4000002760003184"
DISPUTE = "4000000000000259"

CHECKOUT_RE = re.compile(r"https://checkout\.stripe\.com/")
ERR_RE = re.compile(r"rechaz|insuficiente|fondos|declin|no se ha podido|no hemos podido|autenticar|autenticación", re.I)


def fee(amount):
    return (amount * 10 + 50) // 100


# ── page helpers ──
def dashboard(ctx, query="") -> Page:
    pg = ctx.new_page()
    pg.goto(f"{BASE}/dashboard.html{query}")
    expect(pg.locator("#content h1")).to_be_visible()
    return pg


def pay_button(pg, job_id):
    return pg.locator(f'[data-pay-act="checkout"][data-job="{job_id}"]')


def start_checkout(pg, job_id):
    pay_button(pg, job_id).click()
    pg.wait_for_url(CHECKOUT_RE, timeout=30_000)


def card_frame(pg):
    return pg.frame_locator('iframe[src*="elements-inner-habanero"]')


def fill_card(pg, number, *, submit=True):
    fr = card_frame(pg)
    num = fr.locator("#payment-numberInput")
    if not num.is_visible():
        fr.get_by_role("button", name="Tarjeta", exact=True).click()
    expect(num).to_be_visible(timeout=20_000)
    num.fill("")
    num.press_sequentially(number, delay=15)
    fr.locator("#payment-expiryInput").fill("12 / 34")
    fr.locator("#payment-cvcInput").fill("123")
    name = fr.locator("#payment-nameInput")
    if name.is_visible() and not name.input_value():
        name.fill("Prueba E2E")
    if submit:
        fr.get_by_role("button", name=re.compile(r"^Pagar")).click()


def expect_checkout_error(pg, pattern=ERR_RE):
    """The decline message is shown on the hosted page and we stay there."""
    pattern = re.compile(pattern, re.I) if isinstance(pattern, str) else pattern
    err = card_frame(pg).get_by_text(pattern).filter(visible=True).first
    expect(err).to_be_visible(timeout=30_000)
    assert CHECKOUT_RE.search(pg.url)
    return err.inner_text()


def pay_ok(pg, back_re=r"/dashboard\.html"):
    fill_card(pg, OK)
    pg.wait_for_url(re.compile(BASE + back_re), timeout=60_000)


def three_ds(pg, complete: bool):
    """Stripe's test 3DS challenge: nested iframes on the hosted page."""
    btn_id = "#test-source-authorize-3ds" if complete else "#test-source-fail-3ds"
    deadline = time.time() + 40
    while time.time() < deadline:
        for f in pg.frames:
            b = f.query_selector(btn_id)
            if b and b.is_visible():
                pg.wait_for_timeout(2000)  # the ACS page wires its buttons a moment after showing them
                f.locator(btn_id).click()
                return
        pg.wait_for_timeout(500)
    raise AssertionError("3DS challenge did not appear")


def pay_via_dashboard(client_ctx, client_api, job_id, card=OK, paid=("held",)):
    pg = dashboard(client_ctx)
    start_checkout(pg, job_id)
    fill_card(pg, card)
    pg.wait_for_url(re.compile(rf"{BASE}/dashboard\.html"), timeout=60_000)
    p = client_api.wait_payment(job_id, lambda p: p["status"] in paid, what=f"{paid} after webhook")
    return pg, p


def our_transfers(stripe_client, env_tag, job_id):
    return [t for t in stripe_client.v1.transfers.list({"transfer_group": f"job-{job_id}", "limit": 20}).data
            if md(t).get("env") == env_tag]


def chat_texts(api, conv_id):
    return " | ".join(m.get("text") or "" for m in api.get(f"/conversations/{conv_id}/messages"))


@pytest.fixture(autouse=True)
def _no_console_errors(console_errors, request):
    yield
    errs = own_errors(console_errors)
    if errs:
        pytest.fail("console errors on our pages:\n" + "\n".join(errs[:20]), pytrace=False)


# ── 1. success → reservado → terminada → confirm → transfer = amount − 10% ──
def test_1_success_done_confirm_transfer(deal, client_api, pro_api, client_ctx, pro_ctx, stripe_client, env_tag):
    d = deal(12300, chat=True)
    job_id, conv = d["job_id"], d["conv_id"]
    pg, p = pay_via_dashboard(client_ctx, client_api, job_id)
    assert (p["amount_cents"], p["fee_cents"], p["payout_cents"]) == (12300, fee(12300), 12300 - fee(12300))
    pg.reload()
    expect(pg.get_by_text("Pagado · reservado por ObraMap").first).to_be_visible()

    # contractor: chat → «Marcar como terminada»
    ppg = pro_ctx.new_page()
    ppg.goto(f"{BASE}/messages.html?c={conv}")
    ppg.get_by_role("button", name=re.compile("Marcar como terminada")).click()
    expect(ppg.get_by_text(re.compile("Marcada como terminada|marcado la obra como terminada")).first).to_be_visible(timeout=15_000)
    assert client_api.payment(job_id)["work_done"] is True

    # client: dashboard → «Confirmar obra terminada»
    pg.reload()
    pg.locator(f'[data-pay-act="confirm"][data-job="{job_id}"]').click()
    p = client_api.wait_payment(job_id, lambda p: p["status"] == "released", what="released after transfer.created")
    assert client_api.job(job_id)["status"] == "completed"

    tr = our_transfers(stripe_client, env_tag, job_id)
    assert len(tr) == 1, tr
    prof_acct = stripe_client.v1.transfers.retrieve(tr[0].id).destination
    assert tr[0].amount == 12300 - fee(12300) == p["payout_cents"]
    assert tr[0].currency == "eur" and prof_acct.startswith("acct_")
    assert tr[0].source_transaction  # tied to the client's charge
    texts = chat_texts(pro_api, conv)
    assert "reservado" in texts and "terminada" in texts and "transferido" in texts, texts


def complete_sessions(stripe_client, env_tag, payment_id, since):
    return [s for s in sessions_for(stripe_client, env_tag, payment_id, since) if s.status == "complete"]


def open_sessions(stripe_client, env_tag, payment_id, since):
    return [s for s in sessions_for(stripe_client, env_tag, payment_id, since) if s.status == "open"]


def wait_until(fn, timeout=40, what=""):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(1.5)
    raise AssertionError(f"timeout: {what}")


# ── 2. declined / insufficient funds → error on Checkout, not stuck, pay again with 4242 ──
def test_2_declined_then_insufficient_then_pay_again(deal, client_api, client_ctx, stripe_client, env_tag):
    since = int(time.time())
    job_id = deal(4500)["job_id"]
    pg = dashboard(client_ctx)
    start_checkout(pg, job_id)
    fill_card(pg, DECLINED)
    expect_checkout_error(pg, "rechazada")
    fill_card(pg, NO_FUNDS)
    expect_checkout_error(pg, "fondos suficientes")
    p = client_api.payment(job_id)
    assert p["status"] in ("pending", "failed", "cancelled"), p
    assert client_api.job(job_id)["status"] == "in_progress"

    # the client leaves Checkout and comes back later: «Pagar» is still offered and works
    pg.goto(f"{BASE}/dashboard.html")
    expect(pay_button(pg, job_id)).to_be_visible()
    start_checkout(pg, job_id)
    pay_ok(pg)
    p = client_api.wait_payment(job_id, lambda p: p["status"] == "held", what="held after retry")
    assert len(complete_sessions(stripe_client, env_tag, p["id"], since)) == 1
    assert not open_sessions(stripe_client, env_tag, p["id"], since)  # the abandoned session was expired


# ── 3. 3DS (33,33 € also checks the fee rounding end to end: 333,3 → 333 cents) ──
def test_3a_3ds_complete(deal, client_api, client_ctx):
    job_id = deal(3333)["job_id"]
    pg = dashboard(client_ctx)
    start_checkout(pg, job_id)
    fill_card(pg, THREE_DS)
    three_ds(pg, complete=True)
    pg.wait_for_url(re.compile(rf"{BASE}/dashboard\.html"), timeout=60_000)
    p = client_api.wait_payment(job_id, lambda p: p["status"] == "held", what="held after 3DS")
    assert (p["amount_cents"], p["fee_cents"], p["payout_cents"]) == (3333, 333, 3000), p


def test_3b_3ds_fail_then_retry(deal, client_api, client_ctx, stripe_client, env_tag):
    since = int(time.time())
    job_id = deal(3400)["job_id"]
    pg = dashboard(client_ctx)
    start_checkout(pg, job_id)
    fill_card(pg, THREE_DS)
    three_ds(pg, complete=False)
    expect_checkout_error(pg)
    p = client_api.payment(job_id)
    assert p["status"] in ("pending", "failed"), p
    assert not complete_sessions(stripe_client, env_tag, p["id"], since)
    fill_card(pg, THREE_DS)  # retry on the same page, this time authenticating
    three_ds(pg, complete=True)
    pg.wait_for_url(re.compile(rf"{BASE}/dashboard\.html"), timeout=60_000)
    client_api.wait_payment(job_id, lambda p: p["status"] == "held", what="held after 3DS retry")


# ── 4. leave Checkout (browser back / Stripe's back link) and an expired session ──
def test_4_cancel_url_and_expired_session(deal, client_api, client_ctx, stripe_client, env_tag):
    since = int(time.time())
    job_id = deal(5600)["job_id"]
    pg = dashboard(client_ctx)
    start_checkout(pg, job_id)
    pg.go_back()  # browser back
    expect(pay_button(pg, job_id)).to_be_visible(timeout=15_000)

    start_checkout(pg, job_id)
    back = pg.locator('a[href*="cancelled="]').first  # Checkout's «←» goes to our cancel_url
    expect(back).to_be_attached(timeout=20_000)
    back.click()
    pg.wait_for_url(re.compile(rf"{BASE}/dashboard\.html"), timeout=30_000)
    expect(pg.get_by_text("Pago cancelado").first).to_be_visible()
    expect(pay_button(pg, job_id)).to_be_visible()
    p = client_api.payment(job_id)
    assert p["status"] == "pending"

    opened = open_sessions(stripe_client, env_tag, p["id"], since)
    assert len(opened) == 1, f"one payable session per job, got {[s.id for s in opened]}"
    stripe_client.v1.checkout.sessions.expire(opened[0].id)
    client_api.wait_payment(job_id, lambda p: p["status"] == "cancelled", what="cancelled after checkout.session.expired")

    pg.reload()
    start_checkout(pg, job_id)
    pay_ok(pg)
    client_api.wait_payment(job_id, lambda p: p["status"] == "held", what="held after paying again")
    # back on ?paid=: the dashboard must refresh by itself once the webhook lands (status was "cancelled")
    expect(pg.get_by_text("Pagado · reservado por ObraMap").first).to_be_visible(timeout=40_000)
    expect(pay_button(pg, job_id)).to_have_count(0)


# ── 5. double click and two tabs → one session / one charge ──
def test_5_double_click_and_two_tabs(deal, client_api, client_ctx, stripe_client, env_tag):
    since = int(time.time())
    job_id = deal(6700)["job_id"]
    pg = dashboard(client_ctx)
    pay_button(pg, job_id).dblclick()
    pg.wait_for_url(CHECKOUT_RE, timeout=30_000)
    pid = client_api.payment(job_id)["id"]
    assert len(sessions_for(stripe_client, env_tag, pid, since)) == 1, "double click created two sessions"

    a, b = dashboard(client_ctx), dashboard(client_ctx)
    pay_button(a, job_id).click(no_wait_after=True)
    pay_button(b, job_id).click(no_wait_after=True)
    a.wait_for_url(CHECKOUT_RE, timeout=30_000)
    b.wait_for_url(CHECKOUT_RE, timeout=30_000)
    opened = open_sessions(stripe_client, env_tag, pid, since)
    assert len(opened) == 1, f"two tabs → {len(opened)} payable sessions"
    # while a session is open every click gets that same session back (no second payable Checkout)
    assert opened[0].id in a.url and opened[0].id in b.url, (a.url, b.url)

    a.bring_to_front()
    pay_ok(a)
    client_api.wait_payment(job_id, lambda p: p["status"] == "held", what="held")
    b.reload()  # the other tab: same session, already paid → Stripe refuses a second payment
    expect(b.get_by_text(re.compile("agotado el tiempo|completado el pago|ya se ha pagado|pagado", re.I)).first
           ).to_be_visible(timeout=20_000)
    for page in (pg, a, b):
        page.close()
    done = complete_sessions(stripe_client, env_tag, pid, since)
    assert len(done) == 1, [s.id for s in done]


# ── 6. cancel before / after payment, dispute after «terminada» ──
def test_6a_cancel_before_payment(deal, client_api, client_ctx, stripe_client, env_tag):
    since = int(time.time())
    job_id = deal(2100)["job_id"]
    pg = dashboard(client_ctx)
    start_checkout(pg, job_id)
    pg.goto(f"{BASE}/dashboard.html")
    pg.locator(f'[data-pay-act="cancel"][data-job="{job_id}"]').click()
    # the toast text also exists on older cancelled cards, so wait for THIS job (no race with the request)
    wait_until(lambda: client_api.job(job_id)["status"] == "cancelled", 20, "job cancelled")
    pid = client_api.payment(job_id)["id"]
    assert not open_sessions(stripe_client, env_tag, pid, since), "Checkout still payable after cancelling"
    client_api.wait_payment(job_id, lambda p: p["status"] == "cancelled", what="cancelled via webhook")


def test_6b_cancel_after_payment_full_refund(deal, client_api, client_ctx, stripe_client, env_tag):
    since = int(time.time())
    job_id = deal(7800)["job_id"]
    pg, p = pay_via_dashboard(client_ctx, client_api, job_id)
    pg.reload()
    pg.locator(f'[data-pay-act="cancel"][data-job="{job_id}"]').click()
    p = client_api.wait_payment(job_id, lambda p: p["status"] == "refunded", what="refunded via charge.refunded")
    assert client_api.job(job_id)["status"] == "cancelled"
    pi = complete_sessions(stripe_client, env_tag, p["id"], since)[0].payment_intent
    refunds = stripe_client.v1.refunds.list({"payment_intent": pi}).data
    assert len(refunds) == 1 and refunds[0].amount == 7800 and refunds[0].status == "succeeded", refunds
    assert not our_transfers(stripe_client, env_tag, job_id)
    pg.reload()
    expect(pg.get_by_text(re.compile("Se devolvieron")).first).to_be_visible()


def test_6c_no_self_refund_after_done_dispute_instead(deal, client_api, pro_api, client_ctx, stripe_client, env_tag):
    """New rule: after «terminada» the client cannot cancel+refund alone; «Abrir disputa» → admin decides."""
    d = deal(8900, chat=True)
    job_id = d["job_id"]
    pg, p = pay_via_dashboard(client_ctx, client_api, job_id)
    pro_api.post(f"/payments/jobs/{job_id}/done")
    r = client_api.http.post(f"/payments/jobs/{job_id}/cancel")
    assert r.status_code == 409, f"client self-refunded after «terminada»: {r.status_code} {r.text}"
    pg.reload()
    expect(pg.locator(f'[data-pay-act="cancel"][data-job="{job_id}"]')).to_have_count(0)
    pg.locator(f'[data-pay-act="dispute"][data-job="{job_id}"]').click()
    expect(pg.locator("#askOverlay.open")).to_be_visible()
    pg.fill("#askInput", "E2E: la obra no está terminada")
    pg.click("#askOk")
    expect(pg.get_by_text(re.compile("Disputa abierta")).first).to_be_visible(timeout=15_000)
    p = client_api.payment(job_id)
    assert p["dispute_open"] and p["status"] == "held" and not our_transfers(stripe_client, env_tag, job_id)
    expect(pg.locator(f'[data-pay-act="confirm"][data-job="{job_id}"]')).to_have_count(0)
    assert client_api.http.post(f"/payments/jobs/{job_id}/confirm").status_code == 409, "confirm while disputed"
    assert "disput" in chat_texts(pro_api, d["conv_id"]).lower()


def test_6d_admin_resolves_dispute_refund_and_release(deal, client_api, pro_api, admin_api, client_ctx,
                                                      stripe_client, env_tag):
    """Admin decision on an in-app dispute, both ways, against real Stripe objects."""
    since = int(time.time())
    deals = [deal(2000, chat=True), deal(2500, chat=True)]  # 2000 = the platform minimum (20 €)
    pays = []
    for d in deals:
        pg, p = pay_via_dashboard(client_ctx, client_api, d["job_id"])
        pg.close()
        pro_api.post(f"/payments/jobs/{d['job_id']}/done")
        client_api.post(f"/payments/jobs/{d['job_id']}/dispute", {"reason": "E2E: falta terminar el baño"})
        pays.append(p)
    listed = {x["payment_id"] for x in admin_api.get("/admin/disputes")["items"]}
    assert {p["id"] for p in pays} <= listed
    assert client_api.http.post(f"/admin/disputes/{pays[0]['id']}/resolve",
                                json=decision("refund")).status_code == 403

    admin_api.post(f"/admin/disputes/{pays[0]['id']}/resolve", decision("refund"))
    p = client_api.wait_payment(deals[0]["job_id"], lambda p: p["status"] == "refunded", what="admin refund")
    pi = complete_sessions(stripe_client, env_tag, p["id"], since)[0].payment_intent
    assert [r.amount for r in stripe_client.v1.refunds.list({"payment_intent": pi}).data] == [2000]
    assert not our_transfers(stripe_client, env_tag, deals[0]["job_id"])

    admin_api.post(f"/admin/disputes/{pays[1]['id']}/resolve", decision("release"))
    p = client_api.wait_payment(deals[1]["job_id"], lambda p: p["status"] == "released", what="admin release")
    tr = our_transfers(stripe_client, env_tag, deals[1]["job_id"])
    assert len(tr) == 1 and tr[0].amount == 2500 - fee(2500) == 2250
    texts = chat_texts(pro_api, deals[1]["conv_id"])
    assert "resuelto la disputa a favor del profesional" in texts, texts


def test_6e_refund_after_transfer_reverses_it(deal, client_api, pro_api, admin_api, client_ctx, stripe_client, env_tag):
    """After the money reached the contractor only an admin can refund: reverse the transfer, then refund."""
    since = int(time.time())
    d = deal(4100, chat=True)
    job_id = d["job_id"]
    pg, p = pay_via_dashboard(client_ctx, client_api, job_id)
    pro_api.post(f"/payments/jobs/{job_id}/done")
    client_api.post(f"/payments/jobs/{job_id}/confirm")
    p = client_api.wait_payment(job_id, lambda p: p["status"] == "released", what="released")
    assert admin_api.http.post(f"/admin/disputes/{p['id']}/resolve", json=decision("refund")).status_code == 404
    open_dispute_in_db(p["id"])  # support opened a case after the payout (no client button exists for it)
    admin_api.post(f"/admin/disputes/{p['id']}/resolve", decision("refund"))
    client_api.wait_payment(job_id, lambda p: p["status"] == "refunded", what="refunded after reversal")
    tr = stripe_client.v1.transfers.retrieve(our_transfers(stripe_client, env_tag, job_id)[0].id)
    assert tr.amount_reversed == tr.amount == 4100 - fee(4100), tr
    pi = complete_sessions(stripe_client, env_tag, p["id"], since)[0].payment_intent
    assert [r.amount for r in stripe_client.v1.refunds.list({"payment_intent": pi}).data] == [4100]


def test_8_minimum_amount_on_live_server(client_api, pro_api):
    """20 € minimum (MIN_PAYMENT_CENTS) so the 10 % fee always covers Stripe's card fee."""
    job = client_api.post("/jobs", {"title": f"E2E mínimo {int(time.time()) % 10**6}",
                                    "description": "Prueba automática del importe mínimo.", "category": "painting",
                                    "address": "Carrer de Mallorca 401", "district": "Eixample",
                                    "lat": 41.4036, "lng": 2.1744})
    r = pro_api.http.post(f"/jobs/{job['id']}/quotes", json={"price_cents": 1999, "message": "Demasiado barato"})
    assert r.status_code == 422 and "20,00 €" in r.text, r.text
    client_api.http.delete(f"/jobs/{job['id']}")


# ── 7. card 0259 → charge.dispute.created → status/chat message, no transfer ──
def test_7_chargeback_dispute_blocks_transfer(deal, client_api, pro_api, client_ctx, stripe_client, env_tag):
    since = int(time.time())
    d = deal(9100, chat=True)
    job_id = d["job_id"]
    # 0259 opens the dispute instantly: charge.dispute.created may even beat checkout.session.completed
    pg, p = pay_via_dashboard(client_ctx, client_api, job_id, card=DISPUTE, paid=("held", "disputed"))
    pi = complete_sessions(stripe_client, env_tag, p["id"], since)[0].payment_intent
    charge = stripe_client.v1.payment_intents.retrieve(pi).latest_charge
    disputes = wait_until(lambda: stripe_client.v1.disputes.list({"charge": charge}).data, 60, "Stripe dispute")
    assert disputes[0].status in ("needs_response", "warning_needs_response")
    # the webhook must react: payment leaves plain "held" and the chat says so
    p = client_api.wait_payment(job_id, lambda p: p["status"] != "held", timeout=45,
                                what="payment status change after charge.dispute.created")
    assert p["status"] == "disputed", p
    assert "disput" in chat_texts(pro_api, d["conv_id"]).lower()
    pg.reload()
    expect(pg.get_by_text(re.compile("disputa sobre este pago")).first).to_be_visible()
    expect(pg.locator(f'[data-pay-act="confirm"][data-job="{job_id}"]')).to_have_count(0)
    r = client_api.http.post(f"/payments/jobs/{job_id}/confirm")
    assert r.status_code == 409, f"confirm (transfer) allowed on a disputed charge: {r.status_code}"
    assert not our_transfers(stripe_client, env_tag, job_id)


# ── safety: this run never touched a payment of another deployment (prod shares the Stripe account) ──
def test_zz_no_foreign_objects_touched(stripe_client, env_tag, run_started):
    for r in stripe_client.v1.refunds.list({"limit": 100, "created": {"gte": run_started - 5}}).auto_paging_iter():
        if md(r).get("env") == env_tag:
            pi = stripe_client.v1.payment_intents.retrieve(r.payment_intent)
            assert md(pi).get("env") == env_tag, f"our server refunded a foreign payment {r.payment_intent}"
    for t in stripe_client.v1.transfers.list({"limit": 100, "created": {"gte": run_started - 5}}).auto_paging_iter():
        if md(t).get("env") == env_tag and t.source_transaction:
            ch = stripe_client.v1.charges.retrieve(t.source_transaction)
            pi = stripe_client.v1.payment_intents.retrieve(ch.payment_intent)
            assert md(pi).get("env") == env_tag, f"our server paid out a foreign charge {ch.id}"
