import jwt
import pytest

from app.core.config import settings
from tests.conftest import make_user


async def test_register_sets_httponly_cookie_and_me(client):
    r = await client.post(
        "/api/auth/register",
        json={
            "email": "  Ana@Test.ES ",
            "password": "Secret123",
            "name": "Ana",
            "role": "contractor",
            "accept_terms": True,
        },
    )
    assert r.status_code == 202 and "Te hemos enviado un email" in r.json()["message"]
    assert "set-cookie" not in r.headers  # no session cookie on register (prevents email-existence oracle)
    login = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    assert login.status_code == 200
    assert login.json()["email"] == "ana@test.es" and login.json()["role"] == "contractor"
    sc = login.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=lax" in sc
    me = await client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["has_password"] is True


async def test_jwt_sub_is_string(client):
    await make_user(client)
    payload = jwt.decode(client.cookies[settings.COOKIE_NAME], settings.JWT_SECRET, algorithms=["HS256"])
    assert isinstance(payload["sub"], str)


async def test_duplicate_email_same_response_as_new(client):
    """New and already-registered emails return the exact same 202 body and no cookie; the owner is notified."""
    from app.services.email import OUTBOX

    r_new = await client.post(
        "/api/auth/register",
        json={"email": "ana@test.es", "password": "Secret123", "name": "Ana", "accept_terms": True},
    )
    OUTBOX.clear()
    r_dup = await client.post(
        "/api/auth/register",
        json={"email": "ANA@test.es", "password": "OtherPassword1", "name": "Other", "accept_terms": True},
    )
    assert r_new.status_code == r_dup.status_code == 202
    j_new, j_dup = r_new.json(), r_dup.json()
    assert len(j_new.pop("pending_token")) >= 32 and len(j_dup.pop("pending_token")) >= 32
    assert j_new == j_dup
    assert "set-cookie" not in r_new.headers and "set-cookie" not in r_dup.headers
    assert any("Alguien intentó registrarse con tu email" in m["Subject"] and m["To"] == "ana@test.es" for m in OUTBOX)


@pytest.mark.parametrize(
    "body",
    [
        {"email": "x@test.es", "password": "short", "name": "Ana"},
        {"email": "not-an-email", "password": "Secret123", "name": "Ana"},
        {"email": "x@test.es", "password": "Secret123", "name": "Ana", "role": "admin"},
    ],
)
async def test_register_validation(client, body):
    assert (await client.post("/api/auth/register", json=body)).status_code == 422


async def test_login_logout(client):
    await make_user(client)
    await client.post("/api/auth/logout")
    client.cookies.clear()
    assert (await client.get("/api/auth/me")).status_code == 401
    r = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    assert r.status_code == 200
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_wrong_password_and_unknown_email_same_error(client):
    await make_user(client)
    a = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "nope"})
    b = await client.post("/api/auth/login", json={"email": "ghost@test.es", "password": "nope"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


async def test_lockout_after_5_fails(client):
    await make_user(client)
    ghost = await client.post("/api/auth/login", json={"email": "ghost@test.es", "password": "bad"})
    for _ in range(5):
        r = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "bad"})
        assert r.status_code == 401
    # locked account still rejects the right password, with the exact same 401 body (no 423 email-existence leak)
    r = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    assert r.status_code == 401 and r.json() == ghost.json()


async def test_login_rate_limit_per_ip(client):
    codes = [
        (await client.post("/api/auth/login", json={"email": f"u{i}@test.es", "password": "x"})).status_code
        for i in range(11)
    ]
    assert codes[-1] == 429 and 429 not in codes[:10]


async def test_tampered_cookie_rejected(client):
    await make_user(client)
    bad = jwt.encode({"sub": "1", "exp": 9999999999}, "wrong-secret", algorithm="HS256")
    client.cookies.set(settings.COOKIE_NAME, bad)
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_update_role_and_profile(client):
    await make_user(client)
    r = await client.patch("/api/auth/me", json={"role": "contractor", "phone": "+34 600 000 000"})
    assert r.status_code == 200 and r.json()["role"] == "contractor"
    payload = jwt.decode(client.cookies[settings.COOKIE_NAME], settings.JWT_SECRET, algorithms=["HS256"])
    assert payload["role"] == "contractor"


def fake_google(monkeypatch, userinfo):
    """Google stubbed out: /login stores the form choices in the signed session, /callback gets `userinfo`."""
    from fastapi.responses import RedirectResponse
    from app.api import google as g

    async def fake_redirect(request, uri):
        return RedirectResponse("https://accounts.google.com/o/oauth2/auth?stub=1")

    async def fake_token(request):
        return {"userinfo": userinfo}

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", settings.GOOGLE_CLIENT_ID or "test-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", settings.GOOGLE_CLIENT_SECRET or "test-secret")
    monkeypatch.setattr(g.oauth.google, "authorize_redirect", fake_redirect)
    monkeypatch.setattr(g.oauth.google, "authorize_access_token", fake_token)


async def test_google_callback_creates_and_links(client, monkeypatch, db):
    from app.models.user import User

    fake_google(monkeypatch, {"sub": "g-123", "email": "Ana@test.es", "email_verified": True, "name": "Ana G"})

    await client.get("/api/auth/google/login", params={"role": "client", "terms": 1, "newsletter": 1})
    r = await client.get("/api/auth/google/callback")  # new user
    assert r.status_code == 200
    assert '"origin": "http://localhost:8000"' in r.text and "/js/oauth-popup.js" in r.text and '"*"' not in r.text
    assert "max-age" not in r.headers["set-cookie"].lower()  # no «Recordarme» → browser-session cookie
    me = (await client.get("/api/auth/me")).json()
    assert me["email"] == "ana@test.es" and me["has_google"] and not me["has_password"] and me["newsletter"]
    u = await db.get(User, me["id"])
    assert u.terms_version == settings.TERMS_VERSION and u.terms_accepted_at is not None
    client.cookies.clear()
    r = await client.get("/api/auth/google/callback")  # same Google account again → same user, no terms needed
    assert r.status_code == 200 and (await client.get("/api/auth/me")).json()["id"] == me["id"]


async def test_google_new_account_needs_terms(client, monkeypatch, db):
    from sqlalchemy import func, select
    from app.models.user import User

    fake_google(monkeypatch, {"sub": "g-5", "email": "new@test.es", "email_verified": True})
    await client.get("/api/auth/google/login", params={"role": "client"})  # «Iniciar sesión» tab: no terms
    r = await client.get("/api/auth/google/callback")
    assert r.status_code == 400 and "Crear cuenta" in r.text
    assert settings.COOKIE_NAME not in r.headers.get("set-cookie", "")
    assert await db.scalar(select(func.count()).select_from(User)) == 0


async def test_google_remember_me_gives_30_day_cookie(client, monkeypatch):
    fake_google(monkeypatch, {"sub": "g-6", "email": "rem@test.es", "email_verified": True})
    await client.get("/api/auth/google/login", params={"terms": 1, "remember": 1})
    r = await client.get("/api/auth/google/callback")
    assert f"max-age={settings.REMEMBER_DAYS * 86400}" in r.headers["set-cookie"].lower()


async def test_google_does_not_link_password_account(client, monkeypatch):
    """Pre-hijacking: someone registered the victim's email with a password and never confirmed it; Google must
    not merge it. A confirmed password account is linked (both sides proved the address) and stays verified."""
    from app.api import google as g

    async def fake_token(request):
        return {"userinfo": {"sub": "g-777", "email": "ana@test.es", "email_verified": True}}

    monkeypatch.setattr(g.oauth.google, "authorize_access_token", fake_token)
    await make_user(client, verified=False)
    client.cookies.clear()
    r = await client.get("/api/auth/google/callback")
    assert r.status_code == 400 and settings.COOKIE_NAME not in r.headers.get("set-cookie", "")

    await make_user(client, email="bea@test.es", name="Bea")  # confirmed
    client.cookies.clear()

    async def fake_token2(request):
        return {"userinfo": {"sub": "g-888", "email": "bea@test.es", "email_verified": True}}

    monkeypatch.setattr(g.oauth.google, "authorize_access_token", fake_token2)
    r = await client.get("/api/auth/google/callback")
    assert r.status_code == 200
    me = (await client.get("/api/auth/me")).json()
    assert me["email"] == "bea@test.es" and me["has_google"] and me["has_password"] and me["email_verified"]


async def test_google_error_param_not_reflected(client, monkeypatch):
    from authlib.integrations.starlette_client import OAuthError
    from app.api import google as g

    async def boom(request):
        raise OAuthError(error=request.query_params.get("error"))

    monkeypatch.setattr(g.oauth.google, "authorize_access_token", boom)
    r = await client.get("/api/auth/google/callback", params={"error": "</script><script>alert(1)</script>"})
    assert r.status_code == 400 and "alert(1)" not in r.text


def test_popup_json_cannot_break_script():
    from app.api.google import _popup_result

    body = _popup_result(False, error="</script><script>x()</script>").body.decode()
    data = body.split('<script type="application/json" id="oauthResult">', 1)[1]
    assert data.index("</script>") > data.index("x()")  # the payload's own </script> is escaped
    assert "<script>" not in body  # no executable inline script at all (CSP)


async def test_patch_me_null_is_422(client):
    await make_user(client)
    assert (await client.patch("/api/auth/me", json={"name": None})).status_code == 422
    assert (await client.patch("/api/auth/me", json={"role": None})).status_code == 422


async def test_google_unverified_email_rejected(client, monkeypatch):
    from app.api import google as g

    async def fake_token(request):
        return {"userinfo": {"sub": "g-9", "email": "x@test.es", "email_verified": False}}

    monkeypatch.setattr(g.oauth.google, "authorize_access_token", fake_token)
    r = await client.get("/api/auth/google/callback")
    assert r.status_code == 400 and settings.COOKIE_NAME not in r.headers.get("set-cookie", "")


async def test_google_not_configured_shows_page_not_json(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    r = await client.get("/api/auth/google/login?role=client")
    assert r.status_code == 503 and r.headers["content-type"].startswith("text/html")
    assert "no está disponible" in r.text and "Volver a ObraMap" in r.text and '"detail"' not in r.text
