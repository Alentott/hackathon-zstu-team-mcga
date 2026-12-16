import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings


def test_health_and_unknown_api(app):
    with TestClient(app) as browser:
        response = browser.get("/api/v1/health")
        assert response.status_code == 200
        assert set(response.json()) == {"status", "build"}
        assert response.json()["status"] == "ok"
        missing = browser.get("/api/v1/missing", headers={"Accept": "text/html"})
        assert missing.status_code == 404
        assert missing.headers["X-Request-Id"] == missing.json()["request_id"]
        assert missing.headers["X-Request-Id"] != response.headers["X-Request-Id"]
        assert set(missing.json()["error"]) == {"code", "message", "retryable", "details"}


@pytest.mark.parametrize("name,value", [
    ("APP_MODE", "invalid-mode"),
    ("ALLOWED_ORIGINS", "https://private.example,*"),
    ("GENERATION_ENABLED", "bad-switch"),
])
def test_safe_configuration_errors(monkeypatch, name, value):
    monkeypatch.setenv("APP_MODE", "public")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://example.org")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError) as exc:
        Settings()
    assert name in str(exc.value)
    assert value not in str(exc.value)


def test_local_origins_and_desktop_host(tmp_path):
    desktop = create_app(Settings(app_mode="desktop", data_dir=tmp_path))
    with TestClient(desktop, base_url="http://127.0.0.1:8000") as browser:
        assert browser.get("/api/v1/health", headers={"Host": "foreign.example"}).status_code == 403
        for origin in ("http://127.0.0.1:8000", "http://localhost:5173"):
            assert browser.post("/api/v1/session", headers={"Origin": origin}).is_success


def test_public_cookie_and_no_generation_without_gateway(tmp_path):
    public = create_app(Settings(app_mode="public", data_dir=tmp_path,
                                 allowed_origins=["https://example.org"]))
    with TestClient(public, base_url="https://example.org") as browser:
        response = browser.post("/api/v1/session", headers={"Origin": "https://example.org"})
        assert "secure" in response.headers["set-cookie"].lower()
        assert response.json()["generation_available"] is False


def test_spa_serves_assets_and_only_falls_back_for_navigation(client, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("TraceReview", encoding="utf-8")
    (dist / "bundle.js").write_text("export {}", encoding="utf-8")
    monkeypatch.setattr("app.main.DIST", dist)
    html = {"Accept": "text/html"}
    assert client.get("/courses/abc", headers=html).text == "TraceReview"
    assert client.get("/bundle.js").text == "export {}"
    for path in ("/api/v1/unknown", "/missing.css"):
        assert client.get(path, headers=html).status_code == 404
    fetch = client.get("/courses/abc", headers={**html, "Sec-Fetch-Mode": "cors"})
    assert fetch.status_code == 404
