"""Block 2 tests: multi-language (ES/EN/RU/CA) profile persistence, localized emails, and JSON dictionaries."""
import json

from app.core.config import FRONTEND_DIR
from app.services.email import OUTBOX
from tests.conftest import make_job, make_user, mailed_token


def test_i18n_json_dictionaries_complete_and_valid():
    langs = ("es", "en", "ru", "ca")
    dicts = {}
    for lang in langs:
        path = FRONTEND_DIR / "i18n" / f"{lang}.json"
        assert path.is_file(), f"Missing {path}"
        dicts[lang] = json.loads(path.read_text(encoding="utf-8"))

    # Top-level sections match ES across all languages
    base_keys = set(dicts["es"].keys())
    for lang in ("en", "ru", "ca"):
        assert set(dicts[lang].keys()) == base_keys
        # Legal discrepancy notice must include the mandatory Spanish clause
        assert "En caso de discrepancia prevalece la versión en español" in dicts[lang]["legal_note"]["banner"]
        # Tour steps exist for client, contractor, admin
        for role in ("client", "contractor", "admin"):
            assert len(dicts[lang]["tour"][role]) >= 5


async def test_user_language_register_and_update(client):
    # Register with lang="ru" → verification email goes in Russian
    r = await client.post("/api/auth/register", json={
        "email": "ivan@test.es", "password": "Secret123", "name": "Ivan",
        "role": "client", "accept_terms": True, "lang": "ru",
    })
    assert r.status_code == 202
    assert any("Подтвердите email" in m["Subject"] for m in OUTBOX if m["To"] == "ivan@test.es")

    # Verify and login → profile returns lang="ru"
    tok = mailed_token("ivan@test.es")
    assert (await client.post("/api/auth/verify-email", json={"token": tok})).status_code == 200
    me = (await client.post("/api/auth/login", json={"email": "ivan@test.es", "password": "Secret123"})).json()
    assert me["lang"] == "ru"

    # Update language to Catalan
    upd = await client.patch("/api/auth/me", json={"lang": "ca"})
    assert upd.status_code == 200
    assert upd.json()["lang"] == "ca"

    # Invalid language rejected
    bad = await client.patch("/api/auth/me", json={"lang": "de"})
    assert bad.status_code == 422


async def test_emails_sent_in_recipient_language(client):
    # Client prefers English
    await make_user(client, "en_cli@test.es", role="client", name="John")
    await client.patch("/api/auth/me", json={"lang": "en"})
    job = await make_job(client, title="Kitchen tiles")

    # Contractor prefers Catalan
    await make_user(client, "ca_pro@test.es", role="contractor", name="Marc")
    await client.patch("/api/auth/me", json={"lang": "ca"})
    await client.put("/api/contractors/me", json={
        "headline": "Reformes", "bio": "10 anys", "categories": ["renovation"],
        "base_address": "Carrer de Mallorca 401", "district": "Eixample",
        "lat": 41.4036, "lng": 2.1744, "service_radius_km": 10,
    })

    OUTBOX.clear()
    q = await client.post(f"/api/jobs/{job['id']}/quotes", json={"price_cents": 150000, "message": "Puc començar dilluns"})
    assert q.status_code == 201
    # Client (EN) gets English email
    cli_mails = [m for m in OUTBOX if m["To"] == "en_cli@test.es"]
    assert cli_mails and "New estimate for" in cli_mails[-1]["Subject"]

    # Client accepts → contractor (CA) gets Catalan email
    OUTBOX.clear()
    await client.post("/api/auth/login", json={"email": "en_cli@test.es", "password": "Secret123"})
    acc = await client.post(f"/api/quotes/{q.json()['id']}/accept")
    assert acc.status_code == 200
    pro_mails = [m for m in OUTBOX if m["To"] == "ca_pro@test.es"]
    assert pro_mails and "acceptat" in pro_mails[-1]["Subject"].lower()
