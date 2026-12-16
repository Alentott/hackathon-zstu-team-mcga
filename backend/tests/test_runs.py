from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def course(client):
    res = client.post("/api/v1/courses", json={"title": "学习回路", "mode": "demo"})
    assert res.status_code == 201, res.text
    return f"/api/v1/courses/{res.json()['id']}"


def start(client, course, minutes=5):
    rev = client.get(course + "/map").json()["revision"]
    response = client.post(course + "/runs", json={"revision": rev, "minutes": minutes})
    assert response.status_code == 201, response.text
    run = response.json()
    return f"{course}/runs/{run['id']}", run


def answer(client, path, text, confidence="high", **kwargs):
    current = client.get(path + "/current").json()
    q = current["question"]
    assert set(q) == {"id", "prompt", "choices", "phase"}
    assert current["last_feedback"] is None
    choice_id = next(c["id"] for c in q["choices"] if c["text"] == text)
    body = dict(question_id=q["id"], choice_id=choice_id, confidence=confidence,
                revision=current["run"]["revision"])
    res = client.post(path + "/attempts", json=body, **kwargs)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["feedback"]["choice_id"] == choice_id
    assert data["feedback"]["choice_text"] == text
    return data, body


def advance(client, path, run):
    body = dict(expected_cursor=run["cursor"], after_question_id=run["current_question_id"])
    res = client.post(path + "/next", json=body)
    assert res.status_code == 200, res.text
    return res.json(), body


def practice_state(client, course, concept):
    graph = client.get(course + "/map").json()
    node = next(n for n in graph["nodes"] if n["layer"] == "concept" and n["concept_id"] == concept)
    return {e["state"] for e in graph["edges"] if e["source"] == node["id"]}


def test_confident_error_challenge_and_retest(client, course):
    path, run = start(client, course)
    first = run["steps"][0]["concept_id"]
    assert len(run["steps"]) == 1 and run["next_action"] == "answer"
    key = {"Idempotency-Key": str(uuid4())}
    data, body = answer(client, path, "2", headers=key)
    assert client.post(path + "/attempts", json=body, headers=key).json() == data
    assert client.post(path + "/attempts", json=body).status_code == 409
    assert client.get(path + "/current").json()["last_feedback"] == data["feedback"]
    assert data["run"]["has_retest"] and data["run"]["next_action"] == "review"
    assert practice_state(client, course, first) == {"broken"}
    feedback = data["feedback"]
    assert not feedback["correct"] and feedback["answer_text"] == "8"
    assert feedback["trace"][-1] == "pop 8"
    challenge = feedback["challenge"]
    assert set(challenge) == {"id", "options", "evidence_ids"}
    evidence = [client.get(course + "/evidence/" + eid).json() for eid in challenge["evidence_ids"]]
    textbook = next(e for e in evidence if e["role"] == "textbook" and e["ordinal"] == 3)
    bad = next(item for item in challenge["options"] if "先弹出 2" in item["text"])
    challenge_body = dict(challenge_id=challenge["id"], option_id=bad["id"], evidence_id=textbook["id"])
    result = client.post(path + "/challenge", json=challenge_body)
    assert result.json()["correct"]
    assert client.post(path + "/challenge", json=challenge_body).status_code == 409
    refreshed = client.get(path + "/current").json()
    assert refreshed["last_feedback"]["challenge"] is None
    assert refreshed["run"] == data["run"]
    assert practice_state(client, course, first) == {"broken"}
    retest, previous = advance(client, path, data["run"])
    assert retest["cursor"] == 0 and retest["current_question_id"] != run["current_question_id"]
    assert client.get(path + "/current").json()["question"]["phase"] == "retest"
    data, _ = answer(client, path, "1")
    assert data["run"]["next_action"] == "advance"
    assert client.post(path + "/next", json=previous).status_code == 409
    assert practice_state(client, course, first) == {"repaired"}
    finished, _ = advance(client, path, data["run"])
    assert finished["state"] == "finished" and finished["current_question_id"] is None
    report = client.get(path + "/report").json()
    assert (report["attempt_count"], report["first_correct"], report["retested_count"]) == (2, 0, 1)
    assert report["needs_review"] == [] and not report["stale"]
    assert len(report["unresolved"]) == 4
    assert start(client, course)[1]["steps"][0]["concept_id"] != first


@pytest.mark.parametrize("bad_option", [False, True])
def test_challenge_requires_both_fields(client, course, bad_option):
    path, _ = start(client, course)
    result, _ = answer(client, path, "2")
    challenge = result["feedback"]["challenge"]
    options = challenge["options"]
    evidence = [client.get(course + "/evidence/" + eid).json() for eid in challenge["evidence_ids"]]
    chosen = next(o for o in options if ("先弹出 2" in o["text"]) != bad_option)
    eid = next(e["id"] for e in evidence if (e["role"] == "textbook") == bad_option)
    response = client.post(path + "/challenge", json=dict(
        challenge_id=challenge["id"], option_id=chosen["id"], evidence_id=eid))
    assert response.json()["correct"] is False
    assert ("选项" if bad_option else "证据") in response.json()["reason"]


def test_failed_retest_stops_and_prioritizes_review(client, course):
    path, run = start(client, course)
    initial, _ = answer(client, path, "2", confidence="low")
    assert initial["feedback"]["challenge"] is None
    advance(client, path, initial["run"])
    failed, _ = answer(client, path, "3")
    assert failed["run"]["next_action"] == "advance" and not failed["run"]["has_retest"]
    finished, _ = advance(client, path, failed["run"])
    assert finished["next_action"] == "summary"
    report = client.get(path + "/report").json()
    assert len(report["needs_review"]) == 1 and report["attempt_count"] == 2
    assert report["next_concept_id"] == run["steps"][0]["concept_id"]
    new, restarted = start(client, course)
    assert restarted["steps"][0]["reason"] == "confident_wrong"
    correct, _ = answer(client, new, "8")
    assert correct["run"]["next_action"] == "advance" and not correct["run"]["has_retest"]
    assert client.get(path + "/report").json()["needs_review"] == report["needs_review"]


def test_three_stations_and_cross_course_guards(client, course):
    path, run = start(client, course, 15)
    other = client.post("/api/v1/courses", json={"title": "其他", "mode": "demo"}).json()["id"]
    assert client.get(f"/api/v1/courses/{other}/runs/{run['id']}").status_code == 404
    args = dict(revision=run["revision"], question_id=run["current_question_id"],
                choice_id="invalid", confidence="high")
    assert client.post(path + "/attempts", json=args).status_code == 422
    args["revision"] += 1
    assert client.post(path + "/attempts", json=args).status_code == 409
    assert client.get(path + "/report").json()["attempt_count"] == 0
    prior = None
    for value in ("8", "2", "7、7"):
        result, _ = answer(client, path, value)
        assert result["feedback"]["correct"]
        if prior:
            assert client.post(path + "/next", json=prior).status_code == 409
        run, prior = advance(client, path, result["run"])
    assert run["next_action"] == "summary"
    assert client.get(path + "/report").json()["first_correct"] == 3
    assert client.post(path + "/next", json=prior).status_code == 409


def test_all_three_retests(client, course):
    path, _ = start(client, course, 15)
    for wrong, right in (("5", "1"), ("8", "3"), ("7、4", "4、4")):
        first, _ = answer(client, path, wrong, confidence="low")
        assert first["run"]["has_retest"]
        advance(client, path, first["run"])
        second, _ = answer(client, path, right)
        assert second["feedback"]["correct"]
        assert second["run"]["steps"][second["run"]["cursor"]]["state"] == "retested"
        advance(client, path, second["run"])
    report = client.get(path + "/report").json()
    assert report["state"] == "finished"
    assert (report["attempt_count"], report["retested_count"], report["first_correct"]) == (6, 3, 0)
    assert report["needs_review"] == []


@pytest.mark.parametrize("reuse_key", [False, True])
def test_competing_tabs_and_foreign_session(client, app, course, reuse_key):
    path, run = start(client, course)
    question = client.get(path + "/current").json()["question"]
    args = dict(revision=run["revision"], question_id=question["id"], confidence="high",
                choice_id=question["choices"][0]["id"])
    with TestClient(app, headers={"Origin": "http://testserver"}) as other:
        session = other.post("/api/v1/session").json()
        other.headers.update({"X-CSRF-Token": session["csrf_token"], "Idempotency-Key": str(uuid4())})
        for target in (course + "/map", path, path + "/current", path + "/report"):
            assert other.get(target).status_code == 404
        assert other.post(path + "/attempts", json=args).status_code == 404

    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(client.post, path + "/attempts", json=args,
                                headers={"Idempotency-Key": k})
                    for k in (key, key if reuse_key else str(uuid4()))]
        responses = [f.result() for f in requests]
    statuses = sorted(r.status_code for r in responses)
    if reuse_key:
        assert statuses in ([200, 200], [200, 409])
        saved = next(r.json() for r in responses if r.status_code == 200)
        for response in responses:
            if response.status_code == 409:
                assert response.json()["error"]["code"] == "IN_PROGRESS"
            else:
                assert response.json() == saved
        assert client.post(path + "/attempts", json=args, headers={"Idempotency-Key": key}).json() == saved
    else:
        assert statuses == [200, 409]
    assert client.get(path + "/report").json()["attempt_count"] == 1
