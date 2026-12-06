"""E2E Playwright tests for Blocks 1-6 (1366px desktop & 375px mobile):
job photos, 4 languages, contractor availability, favorites, admin SVG stats, and game-like tour."""

import io
import time

import pytest
from PIL import Image

from tests.e2e.conftest import BASE, _ctx, own_errors

pytestmark = pytest.mark.e2e


def _make_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (245, 166, 35)).save(buf, "PNG")
    return buf.getvalue()


def _assert_tip_in_viewport(page):
    box = page.locator("#tourTip").bounding_box()
    vp = page.viewport_size
    assert box is not None, "tourTip should be visible"
    assert box["x"] >= 0 and box["y"] >= 0
    assert box["x"] + box["width"] <= vp["width"] + 2
    assert box["y"] + box["height"] <= vp["height"] + 2


def test_tour_client_pro_admin_desktop_and_mobile(browser, client_api, pro_api, admin_api, console_errors):
    # 1. Client tour on 1366px desktop: auto-starts, next/back/skip, does not reappear, "?" restarts it
    ctx = _ctx(browser, client_api, console_errors, "cli1366", viewport={"width": 1366, "height": 768})
    p = ctx.new_page()
    p.goto(f"{BASE}/")
    p.locator("#tourTip").wait_for(state="visible", timeout=5000)
    _assert_tip_in_viewport(p)
    assert "1/" in p.locator("#tourStep").inner_text()
    p.locator("#tourNext").click()
    assert "2/" in p.locator("#tourStep").inner_text()
    p.locator("#tourBack").click()
    assert "1/" in p.locator("#tourStep").inner_text()
    p.locator("#tourSkip").click()
    p.locator("#tourRoot").wait_for(state="hidden", timeout=3000)

    # Reload → tour must stay hidden
    p.reload()
    p.wait_for_timeout(800)
    assert not p.locator("#tourTip").is_visible()

    # Click "?" button → restarts tour
    p.locator("[data-act='tour']").click()
    p.locator("#tourTip").wait_for(state="visible", timeout=3000)
    p.keyboard.press("Escape")
    p.locator("#tourRoot").wait_for(state="hidden", timeout=3000)
    ctx.close()

    # 2. Contractor tour on 375px mobile: tooltip stays inside 375px viewport
    ctx_m = _ctx(browser, pro_api, console_errors, "pro375", viewport={"width": 375, "height": 812})
    pm = ctx_m.new_page()
    pm.goto(f"{BASE}/")
    pm.locator("#tourTip").wait_for(state="visible", timeout=5000)
    _assert_tip_in_viewport(pm)
    pm.locator("#tourNext").click()
    pm.wait_for_timeout(250)
    _assert_tip_in_viewport(pm)
    pm.locator("#tourSkip").click()
    ctx_m.close()

    # 3. Admin tour on admin.html (1366px)
    ctx_a = _ctx(browser, admin_api, console_errors, "adm1366", viewport={"width": 1366, "height": 768})
    pa = ctx_a.new_page()
    pa.goto(f"{BASE}/admin.html")
    pa.locator("#tourTip").wait_for(state="visible", timeout=5000)
    _assert_tip_in_viewport(pa)
    pa.locator("#tourSkip").click()
    ctx_a.close()
    assert not own_errors(console_errors), console_errors


def test_photos_languages_availability_favorites_and_admin_stats(
    browser, client_api, pro_api, admin_api, console_errors
):
    # Ensure client & pro start in ES
    client_api.http.patch("/auth/me", json={"lang": "es"})
    pro_api.http.patch("/auth/me", json={"lang": "es"})

    # 1. Job with photo → gallery + lightbox on index.html
    title = f"Obra con foto E2E {int(time.time()) % 100000}"
    job = client_api.post(
        "/jobs",
        {
            "title": title,
            "description": "Descripción con foto para E2E.",
            "category": "renovation",
            "budget_cents": 150000,
            "address": "Carrer de Mallorca 401",
            "district": "Eixample",
            "lat": 41.4036,
            "lng": 2.1744,
        },
    )
    up = client_api.http.post(f"/jobs/{job['id']}/photos", files={"file": ("test.png", _make_png(), "image/png")})
    assert up.status_code == 201, up.text

    # 2. Contractor sets availability to "Disponible esta semana" via profile UI
    ctx_p = _ctx(browser, pro_api, console_errors, "pro_ui", viewport={"width": 1366, "height": 768})
    pp = ctx_p.new_page()
    pp.add_init_script("localStorage.setItem('obramap_tour_done:' + 'all', '1');")
    pp.goto(f"{BASE}/contractor.html?id={pro_api.me['id']}")
    pp.locator("[data-set-avail='1']").click()
    pp.locator(".avail-badge.on").first.wait_for(state="visible", timeout=5000)
    ctx_p.close()

    # 3. Client views job gallery/lightbox, switches all 4 languages, stars contractor, checks Mis favoritos
    ctx_c = _ctx(browser, client_api, console_errors, "cli_ui", viewport={"width": 1366, "height": 768})
    pc = ctx_c.new_page()
    pc.add_init_script(f"localStorage.setItem('obramap_tour_done:{client_api.me['id']}:client', '1');")
    pc.goto(f"{BASE}/")

    # Open our job card & lightbox
    pc.locator(".job-card", has_text=title).first.click()
    pc.locator(".detail-gallery-slide").first.wait_for(state="visible", timeout=5000)
    pc.locator(".detail-gallery-slide").first.click()
    pc.locator("#sharedLightbox.open").wait_for(state="visible", timeout=3000)
    pc.locator("#lbClose").click()

    # Switch to Pros mode, filter "Solo disponibles", star a pro
    pc.locator("#modeSeg button[data-mode='pros']").click()
    pc.locator("#fAvail").check()
    pc.locator(".job-card").first.wait_for(state="visible", timeout=5000)
    star = pc.locator(".job-card .fav-btn").first
    if star.get_attribute("aria-pressed") != "true":
        star.click()
        pc.wait_for_timeout(400)
    assert star.get_attribute("aria-pressed") == "true"

    # Check Mis favoritos on dashboard
    pc.goto(f"{BASE}/dashboard.html#favoritos")
    pc.locator("#favSlot .list-item").first.wait_for(state="visible", timeout=5000)

    # Switch through EN, RU, CA, back to ES
    for lang in ("en", "ru", "ca", "es"):
        with pc.expect_navigation():
            pc.locator(".lang-sel").first.select_option(lang)
        pc.wait_for_load_state("networkidle")
        assert pc.locator("html").get_attribute("lang") == lang

    # Legal page discrepancy banner when EN
    with pc.expect_navigation():
        pc.locator(".lang-sel").first.select_option("en")
    pc.wait_for_load_state("networkidle")
    pc.goto(f"{BASE}/aviso-legal.html")
    pc.locator("#legalLangNote").wait_for(state="visible", timeout=5000)
    assert "En caso de discrepancia prevalece la versión en español" in pc.locator("#legalLangNote").inner_text()
    # Restore ES
    with pc.expect_navigation():
        pc.locator(".lang-sel").first.select_option("es")
    pc.wait_for_load_state("networkidle")
    ctx_c.close()

    # 4. Admin Statistics tab (SVG charts + 7/30/90 switch)
    ctx_a = _ctx(browser, admin_api, console_errors, "adm_stats", viewport={"width": 1366, "height": 768})
    pa = ctx_a.new_page()
    pa.add_init_script(f"localStorage.setItem('obramap_tour_done:{admin_api.me['id']}:admin', '1');")
    pa.goto(f"{BASE}/admin.html")
    pa.locator("[data-tab='stats']").click()
    pa.locator(".adm-chart-svg").first.wait_for(state="visible", timeout=5000)
    assert pa.locator(".adm-chart-svg").count() >= 3
    pa.locator("#admStatsRange [data-days='7']").click()
    pa.wait_for_timeout(400)
    pa.locator("#admStatsRange [data-days='90']").click()
    pa.wait_for_timeout(400)
    ctx_a.close()

    # Cleanup test job
    client_api.http.delete(f"/jobs/{job['id']}")
    assert not own_errors(console_errors), console_errors
