import jwt
import pytest

from app.core.config import settings
from tests.conftest import make_user


async def test_register_sets_httponly_cookie_and_me(client):
    r = await client.post("/api/auth/register", json={
        "email": "  Ana@Test.ES ", "password": "Secret123", "name": "Ana", "role": "contractor"})
    assert r.status_code == 201
    assert r.json()["email"] == "ana@test.es" and r.json()["role"] == "contractor"
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=lax" in sc
    me = await client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["has_password"] is True


async def test_jwt_sub_is_string(client):
    await make_user(client)
    payload = jwt.decode(client.cookies[settings.COOKIE_NAME], settings.JWT_SECRET, algorithms=["HS256"])
    assert isinstance(payload["sub"], str)


async def test_duplicate_email_409(client):
    await make_user(client)
    r = await client.post("/api/auth/register",
                          json={"email": "ANA@test.es", "password": "Secret123", "name": "Ana"})
    assert r.status_code == 409


@pytest.mark.parametrize("body", [
    {"email": "x@test.es", "password": "short", "name": "Ana"},
    {"email": "not-an-email", "password": "Secret123", "name": "Ana"},
    {"email": "x@test.es", "password": "Secret123", "name": "Ana", "role": "admin"},
])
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
    for _ in range(5):
        r = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "bad"})
        assert r.status_code == 401
    r = await client.post("/api/auth/login", json={"email": "ana@test.es", "password": "Secret123"})
    assert r.status_code == 423


async def test_login_rate_limit_per_ip(client):
    codes = [(await client.post("/api/auth/login",
                                json={"email": f"u{i}@test.es", "password": "x"})).status_code
             for i in range(11)]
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


async def test_google_callback_creates_and_links(client, monkeypatch):
    from app.api import google as g

    async def fake_token(request):
        return {"userinfo": {"sub": "g-123", "email": "Ana@test.es", "email_verified": True, "name": "Ana G"}}
    monkeypatch.setattr(g.oauth.google, "authorize_access_token", fake_token)

    r = await client.get("/api/auth/google/callback")  # new user
    assert r.status_code == 200
    assert "postMessage" in r.text and '"http://localhost:8000"' in r.text and '"*"' not in r.text
    me = (await client.get("/api/auth/me")).json()
    assert me["email"] == "ana@test.es" and me["has_google"] and not me["has_password"]
    client.cookies.clear()
    r = await client.get("/api/auth/google/callback")  # same Google account again → same user
    assert r.status_code == 200 and (await client.get("/api/auth/me")).json()["id"] == me["id"]


async def test_google_does_not_link_password_account(client, monkeypatch):
    """Pre-hijacking: someone registered the victim's email with a password; Google must not merge it."""
    from app.api import google as g

    async def fake_token(request):
        return {"userinfo": {"sub": "g-777", "email": "ana@test.es", "email_verified": True}}
    monkeypatch.setattr(g.oauth.google, "authorize_access_token", fake_token)
    await make_user(client)
    client.cookies.clear()
    r = await client.get("/api/auth/google/callback")
    assert r.status_code == 400 and settings.COOKIE_NAME not in r.headers.get("set-cookie", "")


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
    inline = body.split("<script>", 1)[1]
    assert inline.count("</script>") == 1  # only the real closing tag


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
