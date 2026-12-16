from contextlib import closing
from datetime import timedelta
import sqlite3
from threading import Event, Thread
from uuid import uuid4

from fastapi import Depends, Request
from fastapi.testclient import TestClient

from app.db import connect, get_db
from app.errors import ApiError
from app.main import create_app

SESSION = "/api/v1/session"
COURSES = "/api/v1/courses"
ORIGIN = {"Origin": "http://testserver"}
CUSTOM = {"title": "数据结构", "mode": "custom"}


def test_replacement_checks_revision_and_retires_old_replays(client):
    cid = client.post(COURSES, json=CUSTOM).json()["id"]
    path = f"{COURSES}/{cid}/sources"
    form = {"role": "exercise", "text": "第一版习题"}
    headers = {"Idempotency-Key": str(uuid4())}
    added = client.post(path, data=form, headers=headers).json()
    change = dict(form, text="第二版习题", replace_id=added["source"]["id"], revision="1")
    assert client.post(path, data=change).status_code == 409
    change["revision"] = str(added["revision"])
    assert client.post(path, data=change).status_code == 201
    replay = client.post(path, data=form, headers=headers)
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "STALE_REVISION"


def test_cleanup_failure_hides_course_and_retries_on_restart(client, settings, clock, monkeypatch):
    key = uuid4().hex + ".pdf"
    pdf = settings.data_dir / key
    pdf.write_bytes(b"test")
    headers = {"Idempotency-Key": str(uuid4())}
    cid = client.post(COURSES, json=CUSTOM, headers=headers).json()["id"]
    with closing(connect(settings)) as db, db:
        db.execute("""INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,page_count)
                      VALUES ('s',?,'slides','x','pdf','a',1,?,1)""", (cid, key))

    def fail(*args):
        raise OSError("busy")

    with monkeypatch.context() as patch:
        patch.setattr("app.repositories.courses.file_path", fail)
        assert client.delete(f"{COURSES}/{cid}").status_code == 503
        assert client.get(COURSES).json() == {"items": []}
        assert client.post(COURSES, json=CUSTOM, headers=headers).status_code == 404
    with TestClient(create_app(settings, clock)):
        assert not pdf.exists()
        with closing(connect(settings)) as db:
            assert not db.execute("SELECT 1 FROM courses WHERE id=?", (cid,)).fetchone()


def test_identical_json_can_be_retried_after_reserialization(client):
    headers = {"Idempotency-Key": str(uuid4())}
    first = client.post(COURSES, json=CUSTOM, headers=headers)
    second = client.post(COURSES, json=dict(reversed(CUSTOM.items())), headers=headers)
    assert second.status_code == 201 and second.json() == first.json()


def test_session_reuse_and_hashes(app, settings):
    with TestClient(app) as browser:
        assert browser.post(SESSION).status_code == 403
        assert browser.post(SESSION, headers={"Origin": "https://foreign.example"}).status_code == 403
        first = browser.post(SESSION, headers=ORIGIN)
        cookie = first.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie
        assert first.json() == browser.post(SESSION, headers=ORIGIN).json()
        with closing(connect(settings)) as db:
            rows = db.execute("SELECT * FROM sessions").fetchall()
            assert len(rows) == 1
            assert rows[0]["token_hash"] not in browser.cookies.values()
            assert rows[0]["csrf_hash"] != first.json()["csrf_token"]


def test_write_guards_and_validation(client):
    assert client.post(COURSES, json=CUSTOM, headers={"X-CSRF-Token": ""}).status_code == 403
    assert client.post(COURSES, json=CUSTOM, headers={"Origin": "null"}).status_code == 403
    assert client.post(COURSES, json=CUSTOM, headers={"Idempotency-Key": ""}).status_code == 400
    for invalid in ({"title": " "}, {"title": "栈" * 81}, {"mode": "fake"}, {"session_id": "x"}):
        response = client.post(COURSES, json={**CUSTOM, **invalid})
        assert response.status_code == 400
        assert response.json()["request_id"] == response.headers["X-Request-Id"]
    assert client.get(COURSES).json() == {"items": []}


def test_course_isolation_including_child_handlers(client, app):
    created = client.post(COURSES, json=CUSTOM)
    assert created.status_code == 201
    course = created.json()
    assert course == {"id": course["id"], **CUSTOM, "revision": 1}
    url = f"{COURSES}/{course['id']}"

    @app.get(COURSES + "/{cid}/probe")
    def probe(request: Request, cid: str):
        return {"id": cid, "session": request.state.session_id}

    assert client.get(url + "/probe").json()["session"]
    other = TestClient(app, headers=ORIGIN)
    assert other.get(COURSES).status_code == 401
    other.headers["X-CSRF-Token"] = other.post(SESSION).json()["csrf_token"]
    assert other.get(COURSES).json() == {"items": []}
    assert other.get(url + "/probe").status_code == 404
    assert other.delete(url).status_code == 404
    assert client.get(COURSES).json() == {"items": [course]}


def test_idempotency_conflict_and_deleted_replay(client):
    headers = {"Idempotency-Key": str(uuid4())}
    first = client.post(COURSES, json=CUSTOM, headers=headers)
    repeat = client.post(COURSES, json=CUSTOM, headers=headers)
    assert first.status_code == repeat.status_code == 201
    assert first.json() == repeat.json()
    assert client.get(COURSES).json() == {"items": [first.json()]}
    changed = client.post(COURSES, json={**CUSTOM, "title": "other"}, headers=headers)
    assert changed.status_code == 409
    deleted = client.delete(f"{COURSES}/{first.json()['id']}")
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.post(COURSES, json=CUSTOM, headers=headers).status_code in (404, 409)
    assert client.get(COURSES).json() == {"items": []}


def test_expiration_cleans_files_and_does_not_renew(client, app, settings, clock):
    cid = client.post(COURSES, json=CUSTOM).json()["id"]
    key = uuid4().hex + ".pdf"
    pdf = settings.data_dir / key
    pdf.write_bytes(b"test")
    with closing(connect(settings)) as db, db:
        db.execute("""INSERT INTO sources(id, course_id, role, name, kind, sha256, version,
                      storage_key, page_count) VALUES ('s', ?, 'textbook', 'x', 'pdf', 'a', 1, ?, 1)""",
                   (cid, key))
    app.state.clock = lambda: clock() + timedelta(hours=24)
    assert client.post(COURSES, json=CUSTOM).status_code == 401
    assert client.get(COURSES).status_code == 401
    assert not pdf.exists()
    assert client.post(SESSION).is_success
    assert client.get(COURSES).json() == {"items": []}


def test_migration_and_restart_preserve_session(client, settings, clock):
    created = client.post(COURSES, json=CUSTOM).json()
    with TestClient(create_app(settings, clock)) as restarted:
        restarted.cookies.update(client.cookies)
        assert restarted.get(COURSES).json() == {"items": [created]}
    with closing(connect(settings)) as db:
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT count(*) FROM schema_version").fetchone()[0] >= 1


def test_transaction_rollback_and_retry(client, app):
    cid = client.post(COURSES, json=CUSTOM).json()["id"]
    url = f"{COURSES}/{cid}/rollback"
    headers = {"Idempotency-Key": str(uuid4())}

    @app.post(COURSES + "/{cid}/rollback")
    def rollback(cid: str, db: sqlite3.Connection = Depends(get_db)):
        assert db.in_transaction
        db.execute("UPDATE courses SET title='bad' WHERE id=?", (cid,))
        raise ApiError(422, "INVALID", "invalid")

    for _ in range(2):
        assert client.post(url, headers=headers).status_code == 422
    assert client.get(COURSES).json()["items"][0]["title"] == CUSTOM["title"]


def test_in_progress_does_not_execute_twice(client, app):
    cid = client.post(COURSES, json=CUSTOM).json()["id"]
    url = f"{COURSES}/{cid}/slow"
    headers = {"Idempotency-Key": str(uuid4())}
    entered, release = Event(), Event()
    results = []

    @app.post(COURSES + "/{cid}/slow")
    def slow(cid: str, db: sqlite3.Connection = Depends(get_db)):
        entered.set()
        assert release.wait(5)
        db.execute("UPDATE courses SET revision=revision+1 WHERE id=?", (cid,))
        return {"ok": True}

    thread = Thread(target=lambda: results.append(client.post(url, headers=headers)))
    thread.start()
    try:
        assert entered.wait(5)
        conflict = client.post(url, headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "IN_PROGRESS"
    finally:
        release.set()
        thread.join(5)
    assert results[0].is_success
    assert client.get(COURSES).json()["items"][0]["revision"] == 2
