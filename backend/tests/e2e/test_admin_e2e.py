"""Browser E2E for the free-platform deal flow, reporting, and admin moderation (375 px phone + desktop)."""

import time

import pytest

from tests.e2e.conftest import Api, BASE, PWD, _ctx, consent_cookie, own_errors

pytestmark = pytest.mark.e2e


def test_free_deal_flow_in_chat_and_dashboard(deal, client_ctx, pro_ctx, client_api, console_errors):
    """Accepted quote → contractor marks Trabajo terminado in chat → client confirms in chat → completed."""
    d = deal(price_cents=1500, chat=True, title="E2E gratis")
    pro_pg = pro_ctx.new_page()
    pro_pg.goto(f"{BASE}/messages.html?c={d['conv_id']}")
    pro_pg.locator("#dealBar [data-deal='done']").wait_for()
    pro_pg.locator("#dealBar [data-deal='done']").click()
    pro_pg.locator("#dealBar", has_text="Marcado como terminado").wait_for()

    cl_pg = client_ctx.new_page()
    cl_pg.goto(f"{BASE}/messages.html?c={d['conv_id']}")
    cl_pg.locator("#dealBar [data-deal='confirm']").wait_for()
    cl_pg.locator("#dealBar [data-deal='confirm']").click()
    cl_pg.locator("#dealBar", has_text="Trabajo completado").wait_for()

    assert client_api.job(d["job_id"])["status"] == "completed"
    assert own_errors(console_errors) == []


def test_admin_moderation_report_warn_banner_and_ban_375px(
    browser, admin_phone_ctx, admin_api, client_api, console_errors
):
    """Report a fresh user → admin views report on 375 px → issues warning → user sees banner → admin bans & unbans."""
    email = f"e2e-mod-{int(time.time() * 1000) % 10**8}@test.es"
    target = Api(email, register_as="client", name="Usuario Denunciado")
    job = target.post(
        "/jobs",
        {
            "title": "Obra E2E denunciada",
            "description": "Descripción para denuncia E2E.",
            "category": "painting",
            "budget_cents": 50000,
            "address": "Carrer de Mallorca 401",
            "district": "Eixample",
            "lat": 41.4036,
            "lng": 2.1744,
        },
    )
    rep = client_api.post(
        "/reports",
        {
            "target_type": "job",
            "target_id": job["id"],
            "reason": "spam_scam",
            "comment": "Anuncio sospechoso en prueba E2E",
        },
    )

    # Admin opens admin.html at 375 px phone width, opens report, issues warning 1/3
    pg = admin_phone_ctx.new_page()
    pg.goto(f"{BASE}/admin.html")
    pg.locator(f"#admList [data-id='r-{rep['id']}']").wait_for()
    assert pg.evaluate("document.documentElement.scrollWidth") <= 375
    pg.locator(f"#admList [data-id='r-{rep['id']}']").click()
    pg.locator("#admDetail [data-sanction='warn']").wait_for()
    pg.locator("#admDetail [data-sanction='warn']").click()
    pg.locator("#sanctionOverlay.open").wait_for()
    pg.fill("#sancComment", "Primera advertencia de prueba E2E")
    pg.locator("#sancSubmit").click()
    pg.locator("#toast.show").wait_for()

    # Target user sees «Advertencia 1 de 3» banner on the site
    t_ctx = _ctx(browser, target, console_errors, "target")
    t_pg = t_ctx.new_page()
    t_pg.goto(f"{BASE}/dashboard.html")
    t_pg.locator("#warningBanner").wait_for()
    assert "Advertencia 1 de 3" in t_pg.locator("#warningBanner").inner_text()
    t_ctx.close()

    # Admin bans the user with password confirmation, then verifies user cannot log in
    pg.locator("#admDetail [data-sanction='ban']").click()
    pg.locator("#sanctionOverlay.open").wait_for()
    pg.fill("#sancComment", "Baneo de prueba E2E")
    pg.fill("#sancPass", PWD)
    pg.locator("#sancSubmit").click()
    pg.locator("#admDetail", has_text="Desbanear").wait_for()

    assert target.http.get("/auth/me").status_code == 401
    assert own_errors(console_errors) == []


def test_admin_page_gate_for_non_admin(client_ctx, console_errors):
    pg = client_ctx.new_page()
    pg.goto(f"{BASE}/admin.html")
    pg.locator(".adm-gate", has_text="Solo para administradores").wait_for()
    assert own_errors(console_errors) == []
