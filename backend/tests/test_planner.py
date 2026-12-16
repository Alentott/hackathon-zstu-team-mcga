from contextlib import closing

from app.db import connect
from app.services.planner import ranked_steps


def test_map_and_routes_are_stable(client):
    res = client.post("/api/v1/courses", json={"title": "课程", "mode": "demo"})
    assert res.status_code == 201, res.text
    path = f"/api/v1/courses/{res.json()['id']}"
    graph = client.get(path + "/map").json()
    assert graph == client.get(path + "/map").json()
    node_ids = {n["id"] for n in graph["nodes"]}
    assert len(node_ids) == len(graph["nodes"])
    assert all(e["source"] in node_ids and e["target"] in node_ids for e in graph["edges"])
    assert len({e["id"] for e in graph["edges"]}) == len(graph["edges"])
    assert all("answer_id" not in n for n in graph["nodes"])
    args = {"minutes": 15, "revision": graph["revision"]}
    plans = [client.post(path + "/runs", json=args).json()["steps"] for _ in range(2)]
    assert plans[0] == plans[1]
    assert [s["reason"] for s in plans[0]] == ["required", "required", "unseen"]
    assert [s["state"] for s in plans[0]] == ["learning", "pending", "pending"]
    assert len({s["concept_id"] for s in plans[0]}) == 3


def test_custom_question_guardrails_missing_variant_and_stale_history(client):
    course = client.post("/api/v1/courses", json={"title": "自带", "mode": "custom"}).json()
    path = f"/api/v1/courses/{course['id']}"
    plan = dict(minutes=15, revision=course["revision"])
    empty = client.post(path + "/runs", json=plan)
    assert empty.status_code == 422 and empty.json()["error"]["code"] == "NO_PRACTICE"
    src = client.post(path + "/sources", data=dict(role="exercise", text="求和：二加三等于多少？"))
    assert src.status_code == 201, src.text
    eid = client.get(path + "/search", params={"q": "求和"}).json()["items"][0]["id"]
    concept = client.post(path + "/concepts", json=dict(
        revision=src.json()["revision"], title="求和", aliases=[],
        links=[dict(span_id=eid, kind="practice", scope_tag=None)]))
    assert concept.status_code == 201, concept.text
    q = dict(revision=concept.json()["revision"], concept_id=concept.json()["id"],
             prompt="二加三？", choices=[dict(id="x", text="五"), dict(id="y", text="六")],
             answer_id="x", evidence_ids=[eid], explanation="二与三的和是五。", variant_of=None)
    for invalid in (dict(answer_id="z"), dict(choices=q["choices"] * 2), dict(evidence_ids=[]),
                    dict(variant_of="missing"), dict(evidence_ids=["missing"])):
        assert client.post(path + "/questions", json=q | invalid).status_code in (404, 422)
    saved = client.post(path + "/questions", json=q)
    assert saved.status_code == 201, saved.text
    assert client.post(path + "/runs", json=plan).status_code == 409
    plan["revision"] = saved.json()["revision"]
    run = client.post(path + "/runs", json=plan).json()
    assert len(run["steps"]) == 1
    rid = path + "/runs/" + run["id"]
    body = dict(revision=plan["revision"], question_id=saved.json()["id"], choice_id="y", confidence="high")
    data = client.post(rid + "/attempts", json=body).json()
    assert data["feedback"]["challenge"] is None and "按录入答案比对" in data["feedback"]["explanation"]
    assert not data["run"]["has_retest"]
    next_body = dict(expected_cursor=0, after_question_id=body["question_id"])
    assert client.post(rid + "/next", json=next_body).json()["state"] == "finished"
    assert len(client.get(rid + "/report").json()["needs_review"]) == 1
    active = client.post(path + "/runs", json=plan).json()
    variant = q | {"variant_of": saved.json()["id"], "revision": plan["revision"]}
    assert client.post(path + "/questions", json=variant).status_code == 422
    variant["prompt"] = "三加二？"
    assert client.post(path + "/questions", json=variant).status_code == 201
    obsolete = path + "/runs/" + active["id"]
    for action, payload in (("attempts", body), ("next", next_body)):
        res = client.post(obsolete + "/" + action, json=payload)
        assert res.status_code == 409 and res.json()["error"]["code"] == "STALE_REVISION"
    assert client.get(rid + "/report").json()["stale"]
    assert client.get(rid + "/report").json()["unresolved"] == []


def test_priority_filters_and_recency(client, settings):
    cid = client.post("/api/v1/courses", json={"title": "排序", "mode": "demo"}).json()["id"]
    with closing(connect(settings)) as db:
        def ordered():
            return [s["concept_id"] for s in ranked_steps(db, cid)]

        a, b, c = ordered()
        db.executemany(
            """INSERT INTO progress (id,course_id,concept_id,state,last_wrong_at,last_confidence)
               VALUES (?, ?, ?, 'needs_review', ?, ?)""",
            [(key, cid, key, f"2026-01-0{day}T00:00:00Z", confidence)
             for key, day, confidence in [(a, 1, "low"), (b, 3, "low"), (c, 2, "high")]],
        )
        assert ordered() == [c, b, a]
        db.execute("UPDATE progress SET state='retested' WHERE concept_id=?", (c,))
        assert ordered() == [b, a, c]
        db.execute("UPDATE links SET scope_tag='excluded' WHERE kind='scope' AND concept_id=?", (b,))
        db.execute("UPDATE concepts SET title='循环队列' WHERE id=?", (a,))
        assert ordered() == [c]
        db.execute("UPDATE sources SET superseded_at='2026-01-05T00:00:00Z' WHERE role='textbook'")
        assert ordered() == []
