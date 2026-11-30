"""Visitor IP behind the reverse proxy (Caddy): X-Forwarded-For only from TRUSTED_PROXIES, read from the right,
so a visitor can neither share one rate-limit bucket with everybody nor pick a fresh IP per request."""
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import app

CADDY = "172.18.0.5"


def via(peer: str) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app, client=(peer, 40000)), base_url="http://test")


@pytest.fixture
def behind_caddy(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", ["172.16.0.0/12"])


async def _register_until_429(c: AsyncClient, xff: str | None) -> int:
    """register_limiter = 5/min per IP; an empty body still counts (the limiter runs before validation)."""
    headers = {"X-Forwarded-For": xff} if xff else {}
    for i in range(1, 8):
        r = await c.post("/api/auth/register", json={}, headers=headers)
        if r.status_code == 429:
            return i
        assert r.status_code == 422, r.text
    return 0


async def test_visitors_behind_caddy_get_their_own_limit(behind_caddy):
    async with via(CADDY) as c:
        assert await _register_until_429(c, "81.40.1.1") == 6
        # another visitor through the same proxy is NOT blocked by the first one
        assert (await c.post("/api/auth/register", json={}, headers={"X-Forwarded-For": "81.40.2.2"})).status_code == 422


async def test_spoofed_left_entries_are_ignored(behind_caddy):
    """Caddy appends/sets the real peer as the right-most entry; whatever the visitor typed stays on the left."""
    async with via(CADDY) as c:
        for i in range(5):
            r = await c.post("/api/auth/register", json={}, headers={"X-Forwarded-For": f"10.9.9.{i}, 81.40.3.3"})
            assert r.status_code == 422
        r = await c.post("/api/auth/register", json={}, headers={"X-Forwarded-For": "1.2.3.4, 81.40.3.3"})
        assert r.status_code == 429  # rotating the fake left part does not reset the limit


async def test_header_from_untrusted_peer_is_ignored(behind_caddy):
    """A direct client (not the proxy) cannot pick its IP with the header."""
    async with via("81.40.4.4") as c:
        for i in range(5):
            assert (await c.post("/api/auth/register", json={},
                                 headers={"X-Forwarded-For": f"9.9.9.{i}"})).status_code == 422
        assert (await c.post("/api/auth/register", json={},
                             headers={"X-Forwarded-For": "9.9.9.200"})).status_code == 429


async def test_no_trusted_proxies_means_header_ignored():
    assert settings.TRUSTED_PROXIES == []  # local dev / tests default
    async with via(CADDY) as c:
        assert await _register_until_isolated(c) == 6


async def _register_until_isolated(c):
    for i in range(1, 8):
        r = await c.post("/api/auth/register", json={}, headers={"X-Forwarded-For": f"81.50.0.{i}"})
        if r.status_code == 429:
            return i
    return 0


def test_client_ip_parsing(behind_caddy):
    from starlette.requests import Request
    from app.core.security import client_ip

    def ip(peer, *xff):
        headers = [(b"x-forwarded-for", v.encode()) for v in xff]
        return client_ip(Request({"type": "http", "client": (peer, 1), "headers": headers}))

    assert ip(CADDY) == CADDY                                 # no header → the proxy itself
    assert ip(CADDY, "81.1.1.1") == "81.1.1.1"
    assert ip(CADDY, "6.6.6.6, 81.1.1.1") == "81.1.1.1"       # right-most untrusted hop wins
    assert ip(CADDY, "81.1.1.1, 172.18.0.9") == "81.1.1.1"    # trusted hops on the right are skipped
    assert ip(CADDY, "6.6.6.6", "81.1.1.1") == "81.1.1.1"     # several header lines are one list
    assert ip(CADDY, "not-an-ip") == CADDY                    # garbage → never a client-chosen string
    assert ip(CADDY, "2001:db8::1") == "2001:db8::1"
    assert ip("81.2.2.2", "6.6.6.6") == "81.2.2.2"            # untrusted peer: header ignored


def test_wildcard_trusted_proxies_rejected():
    from pydantic import ValidationError
    from app.core.config import Settings
    with pytest.raises(ValidationError):
        Settings(_env_file=None, DEBUG=True, TRUSTED_PROXIES="*")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, DEBUG=True, TRUSTED_PROXIES="172.16.0.0/99")
    assert Settings(_env_file=None, DEBUG=True, TRUSTED_PROXIES="172.16.0.0/12, 127.0.0.1").TRUSTED_PROXIES == \
        ["172.16.0.0/12", "127.0.0.1"]
