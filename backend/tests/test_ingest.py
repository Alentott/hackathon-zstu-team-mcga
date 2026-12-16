from io import BytesIO

import pytest
from pypdf import PdfWriter
from reportlab.pdfgen.canvas import Canvas


@pytest.fixture
def course(client):
    course = client.post("/api/v1/courses", json={"title": "资料", "mode": "custom"}).json()
    return f"/api/v1/courses/{course['id']}"


def pdf(*pages):
    output = BytesIO()
    canvas = Canvas(output)
    for line in pages:
        if line:
            canvas.drawString(50, 500, line)
        canvas.showPage()
    canvas.save()
    return {"file": ("../../test.pdf", output.getvalue(), "application/pdf")}


def test_text_offsets_duplicates_and_replacement(client, course):
    text = "  说明。😀数值必须满足 x >= -3 kg！"
    data = {"role": "exercise", "text": text}
    url = course + "/sources"
    result = client.post(url, data=data)
    assert result.status_code == 201
    sid = result.json()["source"]["id"]
    second = client.post(url, data=data)
    assert second.status_code == 200
    assert second.json()["deduplicated"] and second.json()["revision"] == 2
    assert client.get(f"{url}/{sid}/file").status_code == 404
    item = client.get(course + "/search", params={"q": "数值"}).json()["items"][0]
    assert item["pdf_page"] is None
    assert text[item["start"]:item["end"]] == item["quote"] == text[5:]
    replacement = {"role": "exercise", "replace_id": sid}
    assert client.post(url, data=replacement, files=pdf("")).status_code == 422
    ref = course + "/evidence/" + item["id"]
    assert client.get(ref).json() == item
    change = client.post(url, data={**replacement, "text": "替换后的题目。"}).json()
    assert change["revision"] == 3 and change["source"]["version"] == 2
    assert client.get(ref).status_code == 404
    assert not client.get(course + "/search?q=数值").json()["items"]


def test_pdf_empty_pages_roles_and_labels(client, course):
    files = pdf("Cover", "", "Reading the stack")
    url = course + "/sources"
    a, b = [client.post(url, files=files, data={"role": role}).json()
            for role in ("textbook", "slides")]
    assert a["source"]["id"] != b["source"]["id"]
    assert a["source"]["empty_ordinals"] == [2]
    assert b["warnings"][0]["ordinal"] == 2
    sid = a["source"]["id"]
    body = client.get(f"{url}/{sid}/file")
    assert body.content == files["file"][1] and "no-store" in body.headers["cache-control"]
    page = f"{url}/{sid}/pages/3"
    patch = {"revision": 3, "printed_label": "iv"}
    assert client.patch(page, json=patch).json() == {"revision": 4, "printed_label": "iv"}
    assert client.patch(page, json=patch).status_code == 409
    items = client.get(course + "/search?q=STACK&role=textbook").json()["items"]
    assert len(items) == 1 and items[0]["printed_label"] == "iv"
    assert items[0]["pdf_page"] == items[0]["ordinal"] == 3


def test_validation_and_limits(client, course):
    url = course + "/sources"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("password")
    encrypted = BytesIO()
    writer.write(encrypted)
    for payload, status in [(b"", 422), (b"image", 415), (b"%PDF-broken", 422),
                            (encrypted.getvalue(), 422), (b"x" * (10 * 1024**2 + 1), 413)]:
        result = client.post(url, data={"role": "exercise"}, files={"file": ("f", payload)})
        assert result.status_code == status
    assert client.post(url, data={"role": "slides", "text": "abc"}).status_code == 422
    assert client.post(url, data={"role": "exercise", "text": "abc"}, files=pdf("x")).status_code == 400
    assert client.post(url, data={"role": "exercise", "text": "文" * 20001}).status_code == 413
    assert client.post(url, data={"role": "slides"}, files=pdf(*["x"] * 101)).status_code == 413
    assert client.get(url).json()["items"] == []


def test_exercise_boundaries():
    from app.services.ingest import ranges

    text = "练习一：A。B？\n练习二：Hello! C？"
    assert [text[a:b] for a, b in ranges(text, "exercise")] == [
        "练习一：A。B？", "练习二：Hello! C？"
    ]


def test_retired_link_or_question_never_revives(client, course, settings):
    from contextlib import closing

    from app.db import connect

    url = course + "/sources"
    data = {"role": "exercise", "text": "旧材料。"}
    sid = client.post(url, data=data).json()["source"]["id"]
    client.post(url, data={"role": "exercise", "text": "保留材料。"})
    old, other = client.get(course + "/search?q=材料").json()["items"]
    ids = []
    for n, item in enumerate([old, other]):
        body = {"revision": n+3, "title": f"概念{n}", "aliases": [],
                "links": [{"span_id": item["id"], "kind": "practice"}]}
        ids.append(client.post(course + "/concepts", json=body).json()["id"])
    with closing(connect(settings)) as db, db:
        db.execute(
            """INSERT INTO questions(id,concept_id,prompt,choices_json,answer_id,evidence_ids_json,
               family,difficulty,validator,explanation)
               VALUES('q',?,'题','[]','a',json_array(?),'key',1,'key','解释')""",
            (ids[1], old["id"]),
        )
    result = client.post(url, data={**data, "text": "新版本。", "replace_id": sid})
    assert result.json()["revision"] == 6
    assert client.get(course + "/evidence/" + old["id"]).status_code == 404
    assert client.get(course + "/map").json()["nodes"] == []
    saved = client.post(course + "/concepts", json={**body, "revision": 6}).json()
    assert saved["id"] not in ids
    with closing(connect(settings)) as db:
        assert db.execute("SELECT count(*) FROM concepts WHERE state='proposed'").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM links WHERE confirmed=0").fetchone()[0] == 2
        assert db.execute("SELECT concept_id FROM questions WHERE id='q'").fetchone()[0] == ids[1]


def test_failed_write_removes_new_file(settings):
    from contextlib import closing
    import sqlite3

    from app.db import connect, init_db
    from app.services.ingest import ingest

    init_db(settings)
    with closing(connect(settings)) as db, db:
        db.execute("""CREATE TRIGGER fail_insert BEFORE INSERT ON sources
                      BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="test failure"):
            ingest(db, "c", settings.data_dir, "slides", "x", pdf("valid")["file"][1])
        assert not list(settings.data_dir.glob("*.pdf"))
