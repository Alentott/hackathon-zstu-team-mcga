from contextlib import closing
from datetime import timedelta, timezone
from uuid import uuid4

from app.db import connect
from app.errors import ApiError
from app.services import answer_cache
from app.services.idempotency import Reservation


def test_failed_response_commit_removes_only_new_pdfs(client, settings, monkeypatch):
    path = "/api/v1/courses"
    demo = {"mode": "demo", "title": "合成课"}
    headers = {"Idempotency-Key": str(uuid4())}
    assert client.post(path, json=demo).status_code == 201
    originals = set(settings.data_dir.glob("*.pdf"))
    assert len(originals) == 3

    def fail_finish(*args):
        assert len(set(settings.data_dir.glob("*.pdf"))) == 6
        raise ApiError(503, "WRITE_FAILED", "保存失败")

    with monkeypatch.context() as patch:
        patch.setattr(Reservation, "finish", fail_finish)
        assert client.post(path, json=demo, headers=headers).status_code == 503
    assert set(settings.data_dir.glob("*.pdf")) == originals
    assert len(client.get(path).json()["items"]) == 1
    assert client.post(path, json=demo, headers=headers).status_code == 201
    assert client.post(path, json=demo, headers=headers).status_code == 201
    assert len(client.get(path).json()["items"]) == 2


def test_cache_ttl_is_an_instant_not_a_wall_time(client, settings, clock):
    course = client.post("/api/v1/courses", json={"mode": "custom", "title": "测试"}).json()
    now = clock()
    with closing(connect(settings)) as db:
        answer_cache.write(db, course["id"], 1, "key", "result", now)
        local = now.astimezone(timezone(timedelta(hours=8)))
        assert answer_cache.read(db, course["id"], 1, "key", local) == "result"
        assert answer_cache.read(db, course["id"], 1, "key", local + timedelta(hours=1)) is None
