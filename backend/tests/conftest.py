from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings


@pytest.fixture
def clock():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return lambda: now


@pytest.fixture
def settings(tmp_path):
    return Settings(app_mode="test", data_dir=tmp_path)


@pytest.fixture
def app(settings, clock):
    return create_app(settings=settings, clock=clock)


def _add_key(request):
    if request.method == "POST" and "Idempotency-Key" not in request.headers:
        request.headers["Idempotency-Key"] = str(uuid4())


@pytest.fixture
def client(app):
    with TestClient(app, headers={"Origin": "http://testserver"}) as browser:
        session = browser.post("/api/v1/session")
        assert session.status_code in (200, 201), session.text
        browser.headers["X-CSRF-Token"] = session.json()["csrf_token"]
        browser.event_hooks["request"].append(_add_key)
        yield browser
