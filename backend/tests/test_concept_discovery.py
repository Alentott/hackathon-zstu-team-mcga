"""Comprehensive tests for T09 automatic knowledge point discovery and batch confirmation.

Tests cover:
1. Real chapter extraction from Hello Algorithm Chapter 5 (stack, queue, deque)
2. Evidence integrity verification with real page.text[start:end]
3. Read-only guarantees (discovery doesn't modify data or bump revision)
4. Confirmation and isolation (only selected items enter knowledge map)
5. Validation errors (fake IDs, expired revisions, duplicate titles)
6. Atomicity (fault injection ensures zero writes on failure)
7. Idempotency handling
8. Edge cases (empty index, superseded source, non-textbook role, cross-course access)
"""

import os
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import create_app
from app.settings import Settings


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path):
    return Settings(app_mode="test", data_dir=tmp_path)


@pytest.fixture
def app(settings):
    return create_app(settings=settings)


@pytest.fixture
def client(app):
    with TestClient(app, raise_server_exceptions=False, headers={"Origin": "http://testserver"}) as browser:
        session = browser.post("/api/v1/session")
        assert session.status_code in (200, 201), session.text
        browser.headers["X-CSRF-Token"] = session.json()["csrf_token"]
        # Add idempotency key to POST requests
        def add_key(request):
            if request.method == "POST" and "Idempotency-Key" not in request.headers:
                request.headers["Idempotency-Key"] = str(uuid4())
        browser.event_hooks["request"].append(add_key)
        yield browser


@pytest.fixture
def course(client):
    """Create a test course."""
    resp = client.post("/api/v1/courses", json={"mode": "custom", "title": "T09测试"})
    assert resp.status_code == 201
    course_id = resp.json()["id"]
    return f"/api/v1/courses/{course_id}", course_id


@pytest.fixture
def textbook_pdf_path():
    """Path to Hello Algorithm Chapter 5 PDF."""
    path = os.environ.get("TRACE_T05_PDF")
    if path and Path(path).exists():
        return path
    return None


@pytest.fixture
def uploaded_textbook(client, course, textbook_pdf_path):
    """Upload the Hello Algorithm Chapter 5 PDF as textbook."""
    if textbook_pdf_path is None:
        pytest.skip("TRACE_T05_PDF not set or file not found")

    path, course_id = course
    pdf_bytes = Path(textbook_pdf_path).read_bytes()

    files = {"file": ("hello-ch5.pdf", pdf_bytes, "application/pdf")}
    data = {"role": "textbook", "name": "Hello算法第5章"}

    resp = client.post(f"{path}/sources", files=files, data=data)
    assert resp.status_code == 201, resp.text

    source_id = resp.json()["source"]["id"]
    revision = resp.json()["revision"]
    return path, course_id, source_id, revision


# --------------------------------------------------------------------------
# Test 1: Real chapter extraction - find stack, queue, deque
# --------------------------------------------------------------------------

def test_discover_real_chapter(client, uploaded_textbook):
    """Test discovery on real Hello Algorithm Chapter 5.

    Must find at least:
    - 栈 (stack) - PDF page 2
    - 队列 (queue) - PDF page 7
    - 双向队列 (deque) - PDF page 12

    Cross-line evidence on page 12 must be complete.
    """
    path, course_id, source_id, rev = uploaded_textbook

    # Call discover endpoint
    resp = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp.status_code == 200, resp.text

    result = resp.json()
    assert result["revision"] == rev
    assert result["source_id"] == source_id
    assert "sections" in result
    assert "candidates" in result
    assert "total" in result

    candidates = result["candidates"]
    assert result["total"] == len(candidates) and not result["truncated"]
    by_title = {c["title"]: c for c in candidates}
    for title, page in (("栈", 2), ("队列", 7), ("双向队列", 12)):
        assert {e["pdf_page"] for e in by_title[title]["evidence"]} == {page}
    assert len(by_title["双向队列"]["evidence"]) == 2
    assert "stack" in by_title["栈"]["aliases"]

    # Extract titles for easier checking
    titles = [c["title"] for c in candidates]

    # Must find stack
    assert any("栈" in t for t in titles), f"Should find '栈', got: {titles}"

    # Must find queue
    assert any("队列" in t for t in titles), f"Should find '队列', got: {titles}"

    # Must find deque (双向队列 or 双端队列)
    assert any("双向" in t or "双端" in t for t in titles), \
        f"Should find '双向队列' or '双端队列', got: {titles}"

    # Check specific candidates have proper evidence
    for candidate in candidates:
        if "栈" in candidate["title"]:
            # Verify evidence has correct structure
            assert len(candidate["evidence"]) > 0
            for ev in candidate["evidence"]:
                assert "id" in ev
                assert "quote" in ev
                assert "ordinal" in ev
                assert "start" in ev
                assert "end" in ev
                # Quote should not be empty
                assert ev["quote"].strip(), "Evidence quote should not be empty"

        # Check cross-line evidence completeness for page 12 concepts
        if "双向" in candidate["title"] or "双端" in candidate["title"]:
            # Should have multiple evidence spans if cross-line
            if len(candidate["evidence"]) > 1:
                # All evidence should be from same page
                pages = set(ev.get("pdf_page") for ev in candidate["evidence"])
                # May span multiple pages but each multi-span block should be single-page
                assert len(pages) == 1, "Cross-line evidence should not span too many pages"


# --------------------------------------------------------------------------
# Test 2: Evidence integrity - real page.text[start:end]
# --------------------------------------------------------------------------

def test_evidence_integrity(client, uploaded_textbook, settings):
    """Verify that evidence quotes exactly match page.text[start:end].

    This covers Unicode characters, unprinted page numbers, and version changes.
    """
    path, course_id, source_id, rev = uploaded_textbook

    resp = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp.status_code == 200

    result = resp.json()

    # Check each candidate's evidence
    for candidate in result["candidates"]:
        for ev in candidate["evidence"]:
            span_id = ev["id"]
            start = ev["start"]
            end = ev["end"]
            quote = ev["quote"]

            # Fetch the original span from database to verify

            with closing(connect(settings)) as db:
                row = db.execute(
                    """SELECT p.text FROM spans sp
                       JOIN pages p ON p.id=sp.page_id
                       WHERE sp.id=?""",
                    (span_id,),
                ).fetchone()

                assert row is not None
                if row:
                    original_text = row["text"]
                    # Verify quote matches exact slice
                    expected_quote = original_text[start:end]
                    assert quote == expected_quote, \
                        f"Evidence quote mismatch for span {span_id}: " \
                        f"expected '{expected_quote[:50]}...', got '{quote[:50]}...'"

                    # Verify quote is not empty
                    assert quote.strip(), f"Evidence quote should not be empty for span {span_id}"


# --------------------------------------------------------------------------
# Test 3: Read-only guarantees
# --------------------------------------------------------------------------

def test_discovery_is_read_only(client, uploaded_textbook):
    """Verify that discovery does not modify any data or bump revision.

    Calling discover twice should return identical results.
    No writes to business tables, no revision bump, no index snapshot change.
    """
    path, course_id, source_id, rev = uploaded_textbook

    # First discovery
    resp1 = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp1.status_code == 200
    result1 = resp1.json()

    # Check revision hasn't changed
    resp_check = client.get(f"{path}/map")
    assert resp_check.json()["revision"] == rev, "Revision should not change after discovery"

    # Second discovery
    resp2 = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp2.status_code == 200
    result2 = resp2.json()

    # Results should be identical (same candidate IDs, same order)
    assert len(result1["candidates"]) == len(result2["candidates"])
    for c1, c2 in zip(result1["candidates"], result2["candidates"]):
        assert c1["candidate_id"] == c2["candidate_id"], \
            "Candidate IDs should be stable across discoveries"
        assert c1["title"] == c2["title"]

    # Revision still unchanged
    resp_check2 = client.get(f"{path}/map")
    assert resp_check2.json()["revision"] == rev, "Revision should still be unchanged"


# --------------------------------------------------------------------------
# Test 4: Confirmation and isolation
# --------------------------------------------------------------------------

def test_batch_confirm_selective(client, uploaded_textbook):
    """Test that only selected candidates enter knowledge map.

    Select 2 items, confirm them, verify only those 2 appear in concept list.
    Unselected items should remain available for future selection.
    """
    path, course_id, source_id, rev = uploaded_textbook

    # Discover candidates
    resp = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp.status_code == 200

    result = resp.json()
    candidates = result["candidates"]

    # Select first 2 candidates (or fewer if less available)
    select_count = min(2, len(candidates))
    assert select_count == 2

    selected = candidates[:select_count]
    selected_ids = [{"candidate_id": c["candidate_id"]} for c in selected]

    # Batch confirm
    resp = client.post(
        f"{path}/concepts/batch",
        json={"revision": rev, "source_id": source_id, "items": selected_ids},
    )
    assert resp.status_code == 200, resp.text

    confirm_result = resp.json()
    assert confirm_result["created_count"] == select_count
    assert len(confirm_result["mapping"]) == select_count

    new_revision = confirm_result["revision"]
    assert new_revision == rev + 1, "Revision should bump after confirmation"

    # Verify only selected concepts exist
    resp_concepts = client.get(f"{path}/map")
    assert resp_concepts.status_code == 200
    concepts = resp_concepts.json()["nodes"]

    confirmed_titles = {c["title"] for c in selected}
    actual_titles = {c["label"] for c in concepts if c["layer"] == "concept"}
    assert actual_titles == confirmed_titles

    assert confirmed_titles.issubset(actual_titles), \
        f"Selected concepts should exist. Expected {confirmed_titles}, got {actual_titles}"

    # Unselected candidates should NOT be in concepts
    unselected = candidates[select_count:]
    for cand in unselected:
        assert cand["title"] not in actual_titles, \
            f"Unselected concept '{cand['title']}' should not be created"

    # Re-discover should show selected items as already_confirmed
    resp = client.post(
        f"{path}/discover",
        json={"revision": new_revision, "source_id": source_id},
    )
    assert resp.status_code == 200

    new_result = resp.json()
    assert confirmed_titles == {c["title"] for c in new_result["candidates"] if c["already_confirmed"]}
    for cand in new_result["candidates"]:
        if cand["title"] in confirmed_titles:
            assert cand["already_confirmed"], \
                f"Previously confirmed '{cand['title']}' should be marked"


def test_batch_confirm_validation_errors(client, uploaded_textbook):
    """Test validation errors in batch confirm.

    Test: wrong role, expired revision, fake ID, duplicate title, extra fields.
    """
    path, course_id, source_id, rev = uploaded_textbook

    # Test 1: Empty items array
    resp = client.post(
        f"{path}/concepts/batch",
        json={"revision": rev, "source_id": source_id, "items": []},
    )
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "INVALID_INPUT"

    # Test 2: Fake candidate ID
    resp = client.post(
        f"{path}/concepts/batch",
        json={
            "revision": rev,
            "source_id": source_id,
            "items": [{"candidate_id": "fake" * 8}],
        },
    )
    assert resp.status_code == 422, "Fake candidate ID should be rejected"

    # Test 3: Expired revision
    resp = client.post(
        f"{path}/concepts/batch",
        json={
            "revision": rev - 1,
            "source_id": source_id,
            "items": [{"candidate_id": "fake" * 8}],
        },
    )
    assert resp.status_code == 409, "Expired revision should return 409"

    # Test 4: Extra fields in item (strict validation)
    resp = client.post(
        f"{path}/concepts/batch",
        json={
            "revision": rev,
            "source_id": source_id,
            "items": [{"candidate_id": "fake" * 8, "extra_field": "should_fail"}],
        },
    )
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "INVALID_INPUT"


# --------------------------------------------------------------------------
# Test 5: Atomicity - fault injection
# --------------------------------------------------------------------------

def test_batch_confirm_atomicity(client, monkeypatch, uploaded_textbook, settings):
    """Test that batch confirm is atomic: if second item fails, first also rolls back.

    Inject exception during second confirm to verify rollback.
    """
    path, course_id, source_id, rev = uploaded_textbook

    # Discover candidates
    resp = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp.status_code == 200

    result = resp.json()
    candidates = result["candidates"]

    assert len(candidates) >= 2

    # Select first 2 candidates
    selected = candidates[:2]
    selected_ids = [{"candidate_id": c["candidate_id"]} for c in selected]

    # Monkeypatch confirm to fail on second call
    from app.api import concepts as alignment
    original_confirm = alignment.confirm
    call_count = [0]

    def failing_confirm(db, cid, title, aliases, links):
        call_count[0] += 1
        if call_count[0] == 2:
            raise Exception("Injected failure for atomicity test")
        return original_confirm(db, cid, title, aliases, links)

    monkeypatch.setattr(alignment, "confirm", failing_confirm)

    # Attempt batch confirm - should fail
    resp = client.post(
        f"{path}/concepts/batch",
        json={"revision": rev, "source_id": source_id, "items": selected_ids},
    )

    # Should get 500 error
    assert resp.status_code == 500, f"Expected 500, got {resp.status_code}: {resp.text}"

    # Verify NO concepts were created (atomic rollback)
    resp_concepts = client.get(f"{path}/map")
    assert resp_concepts.status_code == 200
    assert call_count == [2]
    assert not resp_concepts.json()["nodes"]
    with closing(connect(settings)) as db:
        for table in ("concepts", "links"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0

    # Revision should be unchanged
    resp_check = client.get(f"{path}/map")
    assert resp_check.json()["revision"] == rev, "Revision should not change on failed batch"


# --------------------------------------------------------------------------
# Test 6: Idempotency
# --------------------------------------------------------------------------

def test_idempotent_discovery(client, uploaded_textbook):
    """Test that repeated discovery with same idempotency key returns cached result."""
    path, course_id, source_id, rev = uploaded_textbook

    idem_key = str(uuid4())

    # First request
    resp1 = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
        headers={"Idempotency-Key": idem_key},
    )
    assert resp1.status_code == 200

    # Second request with same key should return same result
    resp2 = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
        headers={"Idempotency-Key": idem_key},
    )
    assert resp2.status_code == 200

    result1 = resp1.json()
    result2 = resp2.json()

    assert result1["candidates"] == result2["candidates"], \
        "Idempotent requests should return identical results"


def test_idempotency_different_body(client, uploaded_textbook):
    """Test that same idempotency key with different body is rejected."""
    path, course_id, source_id, rev = uploaded_textbook

    idem_key = str(uuid4())

    # First request
    resp1 = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
        headers={"Idempotency-Key": idem_key},
    )
    assert resp1.status_code == 200

    # Second request with same key but different body should be rejected
    resp2 = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": "different_source"},
        headers={"Idempotency-Key": idem_key},
    )
    assert resp2.status_code == 409, "Same key with different body should be rejected"


# --------------------------------------------------------------------------
# Test 7: Edge cases
# --------------------------------------------------------------------------

def test_superseded_source(client, uploaded_textbook):
    """Test discovery on superseded source should fail."""
    path, course_id, source_id, rev = uploaded_textbook

    # Supersede the source by uploading a replacement
    pdf_bytes = Path(os.environ["TRACE_T05_PDF"]).read_bytes() + b"\n% replacement\n"
    files = {"file": ("hello-ch5-v2.pdf", pdf_bytes, "application/pdf")}
    data = {"role": "textbook", "name": "Hello算法第5章v2", "replace_id": source_id}

    resp = client.post(f"{path}/sources", files=files, data=data)
    assert resp.status_code == 201

    assert resp.json()["source"]["id"] != source_id
    new_rev = resp.json()["revision"]

    # Try to discover from old superseded source
    resp = client.post(
        f"{path}/discover",
        json={"revision": new_rev, "source_id": source_id},
    )
    assert resp.status_code == 404, "Superseded source should return 404"


def test_non_textbook_role(client, course):
    """Test discovery on non-textbook source should fail."""
    path, course_id = course

    # Upload an exercise file (not a textbook)
    text_content = "什么是栈？请解释。"
    resp = client.post(f"{path}/sources", data={"role": "exercise", "text": text_content})
    assert resp.status_code == 201, f"Failed to upload exercise: {resp.text}"

    source_id = resp.json()["source"]["id"]

    resp_check = client.get(f"{path}/map")
    rev = resp_check.json()["revision"]

    resp = client.post(
        f"{path}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp.status_code == 422, "Non-textbook source should be rejected"


def test_cross_course_access(client, course):
    """Test that discovery cannot access another course's source."""
    path1, course_id1 = course

    # Create another course
    resp = client.post("/api/v1/courses", json={"mode": "custom", "title": "另一个课程"})
    assert resp.status_code == 201
    course_id2 = resp.json()["id"]
    path2 = f"/api/v1/courses/{course_id2}"

    # Upload a textbook to course 2
    pdf_path = os.environ.get("TRACE_T05_PDF")
    if not pdf_path or not Path(pdf_path).exists():
        pytest.skip("PDF not available for cross-course test")

    pdf_bytes = Path(pdf_path).read_bytes()
    files = {"file": ("textbook2.pdf", pdf_bytes, "application/pdf")}
    data = {"role": "textbook", "name": "课程2教材"}

    resp = client.post(f"{path2}/sources", files=files, data=data)
    assert resp.status_code == 201, f"Failed to upload to course 2: {resp.text}"

    source_id = resp.json()["source"]["id"]

    # Try to discover from course 1 using course 2's source
    resp_check = client.get(f"{path1}/map")
    rev = resp_check.json()["revision"]

    resp = client.post(
        f"{path1}/discover",
        json={"revision": rev, "source_id": source_id},
    )
    assert resp.status_code == 404, "Cross-course access should be denied"


def _local_source(client, settings, course, pages, engine="v2"):
    from app.services.ingest import insert_source

    path, cid = course
    with closing(connect(settings)) as db, db:
        sid = insert_source(db, cid, "textbook", "教材", "text", "synthetic", 1,
                            None, pages, engine=engine)
    return path, {"revision": client.get(path + "/map").json()["revision"], "source_id": sid}


@pytest.mark.parametrize("engine", ["v2", "legacy"])
def test_cross_discipline_and_read_only(client, settings, course, engine):
    path, body = _local_source(client, settings, course, [
        "平均速度（average velocity）等于位移与所用时间的比值。",
        "需求（demand）是指在一定时期内愿意且能够购买的商品数量。",
        "注：瞬时速度在此未定义。", "答案：惯性是一种性质。", "# 假名是一种说明。"
    ], engine)

    def snapshot():
        with closing(connect(settings)) as db:
            return [list(map(tuple, db.execute(f"SELECT * FROM {table}"))) for table in
                    ("courses", "concepts", "links", "retrieval_sources", "retrieval_blocks")]

    before = snapshot()
    result = client.post(path + "/discover", json=body).json()
    assert [(c["title"], c["aliases"]) for c in result["candidates"]] == [
        ("平均速度", ["average velocity"]), ("需求", ["demand"])]
    assert before == snapshot()


def test_discovery_paging_and_batch_replay(client, settings, course):
    path, body = _local_source(client, settings, course,
                               [f"术语{i}是一种抽象的数据类型。" for i in range(103)])
    first = client.post(path + "/discover", json=body).json()
    assert first["total"] == 103 and first["truncated"] and len(first["candidates"]) == 100
    last = client.post(path + "/discover", json={**body, "offset": 100}).json()
    assert len(last["candidates"]) == 3 and not last["truncated"]
    items = [{"candidate_id": part["candidates"][0]["candidate_id"]} for part in (last, first)]
    url = path + "/concepts/batch"
    assert client.post(url, json={**body, "items": items * 2}).status_code == 422
    headers = {"Idempotency-Key": str(uuid4())}
    payload = {**body, "items": items}
    response = client.post(url, json=payload, headers=headers)
    assert response.status_code == 200
    assert [r["candidate_id"] for r in response.json()["mapping"]] == [
        item["candidate_id"] for item in reversed(items)]
    assert client.post(url, json=payload, headers=headers).json() == response.json()
    assert client.post(url, json=payload).status_code == 409
    payload["revision"] = response.json()["revision"]
    assert client.post(url, json=payload).status_code == 409


def test_concurrent_same_revision(client, settings, course):
    from concurrent.futures import ThreadPoolExecutor

    path, body = _local_source(client, settings, course, ["动量是一种物理量。"])
    candidate = client.post(path + "/discover", json=body).json()["candidates"][0]
    payload = {**body, "items": [{"candidate_id": candidate["candidate_id"]}]}
    def submit(_):
        return client.post(path + "/concepts/batch", json=payload).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [200, 409]
    assert client.get(path + "/map").json()["revision"] == body["revision"] + 1
