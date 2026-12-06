async def test_health_ok(client):
    r = await client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["postgis"]


def test_env_resolved_from_project_root():
    from app.core.config import PROJECT_ROOT, Settings

    assert Settings.model_config["env_file"] == PROJECT_ROOT / ".env"
    assert (PROJECT_ROOT / "CLAUDE.md").exists()


def test_cors_rejects_wildcard():
    import pytest
    from app.core.config import Settings

    with pytest.raises(ValueError):
        Settings(CORS_ORIGINS="*")
