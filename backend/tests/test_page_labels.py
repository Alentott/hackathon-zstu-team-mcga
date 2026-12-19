"""T08 — automatic printed-label inference and manual revision.

Covers the pure inference rules (backend/app/services/page_labels.py), the
ingest wiring in backend/app/services/ingest.py, and the existing manual
revision endpoint semantics with the inferred values in place.

Fixed real-chapter expectations (PDF pages 2/7/12 -> printed 85/90/95, and
20/20 pages with zero mislabels) live only in the opt-in real-textbook test;
they are evidence from the file itself (repeated running head
"第 5 章 栈与队列 … <n>" on pages 2..20 plus a standalone "84" on page 1),
not a hardcoded offset.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas as pdf_canvas

from app.db import connect, init_db
from app.main import create_app
from app.services.page_labels import infer_page_labels
from app.settings import Settings

REAL_PDF = Path(os.environ.get("TRACE_T05_PDF", "")) if os.environ.get("TRACE_T05_PDF") else Path(
    Path.home() / "Downloads" / "Hello算法-第5章-栈与队列-v1.3.0.pdf")
needs_pdf = pytest.mark.skipif(not REAL_PDF.is_file(), reason="real chapter PDF not present")

_FONT_READY = False


def _register_font():
    global _FONT_READY
    if not _FONT_READY:
        try:
            pdfmetrics.getFont("STSong-Light")
        except KeyError:
            pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        _FONT_READY = True


def cn_pdf(*pages: str):
    """Real-text PDF, one page per argument, CJK CID font (no external font)."""
    _register_font()
    output = BytesIO()
    pdf = pdf_canvas.Canvas(output)
    for text in pages:
        if text:
            pdf.setFont("STSong-Light", 11)
            y = 790
            for line in text.split("\n"):
                if line:
                    pdf.drawString(40, y, line)
                y -= 18
        pdf.showPage()
    pdf.save()
    return {"file": ("chapter.pdf", output.getvalue(), "application/pdf")}


def body(n=6):
    return "\n".join(f"这是第{n}段正文内容，用来撑开页面边缘。" for n in range(1, 7))


# ---------------------------------------------------------------------------
# 1. pure inference unit tests
# ---------------------------------------------------------------------------

def test_footer_sequence_accepted():
    """A repeating decorated footer qualifies as a family (7 pages, offset 200)."""
    pages = [f"{body()}\n- {200 + p} -" for p in range(1, 8)]
    assert infer_page_labels(pages) == [str(200 + p) for p in range(1, 8)]


def test_head_tail_odd_even_reversed():
    """Odd pages carry a head number, even pages a tail number (offset +60)."""
    pages = []
    for p in range(1, 9):
        if p % 2:
            pages.append(f"{p + 60}\n{body()}\n附录说明文字")
        else:
            pages.append(f"奇数页眉标题文字\n{body()}\n{p + 60}")
    labels = infer_page_labels(pages)
    # both edge families recur on 4 pages with one stable offset
    assert labels == [str(p + 60) for p in range(1, 9)]


def test_running_head_with_book_title():
    pages = [f"《数据结构导论》 第 3 章 树 {31 + p}\n{body()}\n正文结束。" for p in range(3)]
    assert infer_page_labels(pages) == ["31", "32", "33"]


def test_no_candidates_stays_none():
    """Text material without any numbering keeps every label empty."""
    pages = [body() for _ in range(6)]
    assert infer_page_labels(pages) == [None] * 6


def test_empty_and_scanned_pages():
    pages = [f"{body()}\n{71 + p}" for p in range(6)]
    pages[3] = ""            # blank page inside the run: stays empty (card rule)
    pages[5] = "图片扫描件"   # scanned page, no reliable number: stays empty
    labels = infer_page_labels(pages)
    assert labels[3] is None
    assert labels[5] is None
    assert labels[:3] == ["71", "72", "73"] and labels[4] == "75"


def test_cover_page_without_number():
    labels = infer_page_labels(["数据结构\n期末考试复习材料", *[f"{body()}\n{3 + p}" for p in range(3)]])
    assert labels == [None, "3", "4", "5"]


def test_roman_numerals_left_empty():
    """Unsupported Roman front matter stays empty; the restarted Arabic body,
    read with its own stable offset, is labelled separately."""
    pages = [f"前言\n{body()}\n{r}" for r in ("i", "ii", "iii", "iv")]
    pages += [f"{body()}\n{1 + p}" for p in range(4)]
    labels = infer_page_labels(pages)
    assert labels[:4] == [None] * 4
    assert labels[4:] == ["1", "2", "3", "4"]


def test_section_and_decimal_rejected():
    """Section refs and decimals are never page numbers, even when repeating."""
    pages = [f"3.14 增长率见下文\n{body()}\n详见 5.2 节" for _ in range(6)]
    assert infer_page_labels(pages) == [None] * 6


def test_toc_entries_rejected():
    toc = ["5.1 栈 .................... 85", "5.2 队列 .................. 90",
           "5.3 双向队列 .............. 96", "5.4 小结 .................. 103"]
    pages = [f"目录\n{line}" for line in toc] + [f"{body()}\n{80 + p}" for p in range(4)]
    labels = infer_page_labels(pages)
    assert labels[:4] == [None] * 4          # dotted leaders never trusted
    assert labels[4:] == ["80", "81", "82", "83"]


def test_table_and_code_rejected():
    pages = [
        "方法名 描述 时间复杂度\npush 入栈 3\npop 出栈 12",
        "def push(self):\n    self._top = 5\nreturn 7",
        "arr = []\nnode = self._peek\nx = 1 + 2",
        "1900 1950 2000\n观测数据如下表所示",
        "温度 26.5 度\n湿度 70 %",
        body(),
    ]
    assert infer_page_labels(pages * 2) == [None] * 12


def test_jump_splits_runs_and_gap_is_inferred():
    """A text page whose footer was not printed (section break) is inferred
    from the run; a page read with a disagreeing number stays empty — never
    invented from the run or from a foreign offset."""
    # 1-based physical pages; footer chosen so offset = label - index.
    footers = {1: "81", 2: "82", 3: "83", 4: "84", 5: "85",
               6: None,      # section break: body text, no footer line at all
               7: "85",      # duplicates page 5's label: conflicts with inferred 87
               8: "88", 9: "89", 10: "90",
               11: "111", 12: "112", 13: "113"}   # restarted segment
    pages = [f"{body()}\n{footers[p]}" if footers[p] else body() for p in range(1, 14)]
    labels = infer_page_labels(pages)
    assert labels[:5] == ["81", "82", "83", "84", "85"]
    assert labels[5] == "86"      # inferred between anchors 85 (p5) and 88 (p8)
    assert labels[6] is None      # duplicate reading conflicts with inferred 87
    assert labels[7:10] == ["88", "89", "90"]
    assert labels[10:] == ["111", "112", "113"]   # restart with its own offsets
    assert "91" not in labels     # a foreign offset is never stamped onward


def test_repeated_anchor_conflict():
    """Page 4 repeats page 3's footer number; the stable-offset run expects 54
    there, so the disagreeing page stays empty instead of being guessed."""
    pages = []
    for p in range(1, 9):
        number = p + 50 if p != 4 else p - 1 + 50  # page 4 repeats page 3's label
        pages.append(f"{body()}\n{number}")
    labels = infer_page_labels(pages)
    assert labels == ["51", "52", "53", None, "55", "56", "57", "58"]


def test_conflicting_families_same_page():
    pages = [f"书名 数据结构 {10 + p}\n{body()}\n下页脚 {999 + p}" for p in range(5)]
    labels = infer_page_labels(pages)
    # Both edge families qualify on their own, but they demand different labels
    # for the same pages; the conflict refuses to guess and every page stays
    # empty.
    assert labels == [None] * 5


def test_physical_order_never_stamped():
    """A lone number on page 1 that agrees with nothing stays empty, and an
    offset is never extended beyond adjacent evidence."""
    pages = [f"{body()}\n{200 + p}" for p in range(1, 6)]
    labels = infer_page_labels(pages)
    assert labels == [str(200 + p) for p in range(1, 6)]
    # no numbering at all -> nothing invented, certainly not 1..5
    assert infer_page_labels([body() for _ in range(5)]) == [None] * 5


def test_bare_page1_number_extends_adjacent_run():
    """The real-chapter shape: standalone '84' above the title on page 1 plus
    a running head with 85.. on pages 2..4 (offset 83)."""
    pages = ["84\n第 5 章 栈与队列\n栈如同叠猫猫。"] + \
            [f"第 5 章 栈与队列 例题讲解 {83 + p}\n{body()}" for p in range(2, 5)]
    labels = infer_page_labels(pages)
    assert labels == ["84", "85", "86", "87"]


def test_bare_number_far_from_run_rejected():
    pages = [f"{body()}\n{300 + p}" for p in range(1, 4)] + [body(), "练习 3\n" + body()] + \
            [f"{body()}\n{500 + p}" for p in range(6, 9)]
    labels = infer_page_labels(pages)
    assert labels[:3] == ["301", "302", "303"]
    assert labels[3] is None and labels[4] is None   # stray body digits: empty
    assert labels[5:] == ["506", "507", "508"]


def test_year_like_and_caption_rejected():
    pages = ["出版 2026 年\n" + body(), "第 12 页 共 40 页\n" + body(),
             "练习 5\n" + body(), body()]
    labels = infer_page_labels([p for p in pages] * 2)
    assert labels == [None] * 8


def test_short_material():
    assert infer_page_labels([]) == []
    assert infer_page_labels(["只有一行"]) == [None]
    # one page can never reach the three-anchor threshold
    assert infer_page_labels(["5.1 栈 85\n定义内容\n85"]) == [None]
    assert infer_page_labels(["标题 85\n正文"]) == [None]


def test_output_shape_and_purity():
    pages = [f"{body()}\n{40 + p}" for p in range(6)]
    snapshot = [line for line in pages]
    labels = infer_page_labels(pages)
    assert len(labels) == len(pages)
    assert all(label is None or isinstance(label, str) for label in labels)
    assert pages == snapshot  # input never mutated


# ---------------------------------------------------------------------------
# 2. ingest wiring (API level, isolated DBs)
# ---------------------------------------------------------------------------

@contextmanager
def app_client(tmp_path, engine_mode="legacy"):
    settings = Settings(app_mode="test", data_dir=tmp_path, retrieval_engine=engine_mode)
    application = create_app(settings=settings)
    with TestClient(application, headers={"Origin": "http://testserver"}) as client:
        session = client.post("/api/v1/session")
        client.headers["X-CSRF-Token"] = session.json()["csrf_token"]

        def add_key(request):
            if request.method == "POST" and "Idempotency-Key" not in request.headers:
                request.headers["Idempotency-Key"] = str(uuid4())

        client.event_hooks["request"].append(add_key)
        yield client, settings


def _course(client):
    return client.post("/api/v1/courses", json={"title": "页码", "mode": "custom"}).json()["id"]


def _upload(client, cid, payload, **extra):
    response = client.post(
        f"/api/v1/courses/{cid}/sources", files=payload,
        data={"role": "textbook", **extra}, headers={"Idempotency-Key": uuid4().hex})
    assert response.status_code in (200, 201), response.text
    return response.json()


def _db_pages(settings, sid):
    with closing(connect(settings)) as db:
        return db.execute(
            """SELECT ordinal, pdf_page, printed_label, text FROM pages
               WHERE source_id=? ORDER BY ordinal""", (sid,)).fetchall()


def _db_spans(settings, sid):
    with closing(connect(settings)) as db:
        return db.execute(
            """SELECT sp.id, p.ordinal, sp.start, sp.end, sp.norm_for_search
               FROM spans sp JOIN pages p ON p.id=sp.page_id
               WHERE p.source_id=? ORDER BY p.ordinal, sp.start""", (sid,)).fetchall()


@pytest.mark.parametrize("engine_mode", ["legacy", "v2"])
def test_first_import_persists_labels(tmp_path, engine_mode):
    with app_client(tmp_path, engine_mode) as (client, settings):
        cid = _course(client)
        payload = cn_pdf(*[f"{body()}\n{120 + p}" for p in range(1, 6)])
        result = _upload(client, cid, payload)
        sid = result["source"]["id"]
        rows = _db_pages(settings, sid)
        assert [r["printed_label"] for r in rows] == [str(120 + p) for p in range(1, 6)]
        # raw text stored verbatim; ordinal/pdf_page untouched
        for p, row in enumerate(rows, 1):
            assert row["text"].splitlines()[-1].strip() == str(120 + p)
            assert row["pdf_page"] == row["ordinal"] == p
        # spans are pure views over the original text: quotes slice out of it
        for span in _db_spans(settings, sid):
            text = rows[span["ordinal"] - 1]["text"]
            assert text[span["start"]:span["end"]].strip() != ""


def test_dedup_does_not_recompute_or_overwrite(tmp_path):
    with app_client(tmp_path) as (client, settings):
        cid = _course(client)
        payload = cn_pdf(*[f"{body()}\n{200 + p}" for p in range(1, 6)])
        sid = _upload(client, cid, payload)["source"]["id"]
        before_spans = [tuple(r) for r in _db_spans(settings, sid)]
        # a manual correction on page 3, then a repeat upload of the same PDF
        rev = _db_course(settings, cid)
        patched = client.patch(f"/api/v1/courses/{cid}/sources/{sid}/pages/3",
                               json={"revision": rev, "printed_label": "更正页"})
        assert patched.status_code == 200
        before_pages = [tuple(r) for r in _db_pages(settings, sid)]
        again = client.post(f"/api/v1/courses/{cid}/sources", files=payload,
                            data={"role": "textbook"}, headers={"Idempotency-Key": uuid4().hex})
        assert again.status_code == 200 and again.json()["deduplicated"]
        after_pages = [tuple(r) for r in _db_pages(settings, sid)]
        assert after_pages == before_pages  # nothing recomputed, nothing lost
        labels = {r["ordinal"]: r["printed_label"] for r in _db_pages(settings, sid)}
        assert labels[3] == "更正页"
        assert [tuple(r) for r in _db_spans(settings, sid)] == before_spans


def _db_course(settings, cid):
    """The authoritative course revision (there is no public GET /courses/:cid)."""
    with closing(connect(settings)) as db:
        return db.execute("SELECT revision FROM courses WHERE id=?", (cid,)).fetchone()["revision"]


def test_replace_versions_labels_independently(tmp_path):
    with app_client(tmp_path) as (client, settings):
        cid = _course(client)
        old = cn_pdf(*[f"{body()}\n{300 + p}" for p in range(1, 6)])
        sid_old = _upload(client, cid, old)["source"]["id"]
        old_pages = [tuple(r) for r in _db_pages(settings, sid_old)]
        new = cn_pdf(*[f"新版内容 第 {p} 节\n{900 + p}" for p in range(1, 6)])
        result = _upload(client, cid, new, replace_id=sid_old)
        sid_new = result["source"]["id"]
        assert result["source"]["version"] == 2
        assert [r["printed_label"] for r in _db_pages(settings, sid_new)] == \
               [str(900 + p) for p in range(1, 6)]
        # old version keeps its own labels; nothing leaks between versions
        assert [tuple(r) for r in _db_pages(settings, sid_old)] == old_pages


def test_unnumbered_pdf_keeps_labels_empty(tmp_path):
    with app_client(tmp_path) as (client, settings):
        cid = _course(client)
        sid = _upload(client, cid, cn_pdf(*[body() for _ in range(4)]))["source"]["id"]
        assert all(r["printed_label"] is None for r in _db_pages(settings, sid))


def test_inference_failure_keeps_upload_valid(tmp_path, monkeypatch):
    import app.services.ingest as ingest_module

    def explode(_pages):
        raise RuntimeError("boom")

    monkeypatch.setattr(ingest_module, "infer_page_labels", explode)
    with app_client(tmp_path) as (client, settings):
        cid = _course(client)
        result = _upload(client, cid, cn_pdf(*[f"{body()}\n{50 + p}" for p in range(1, 4)]))
        assert all(w["code"] == "PAGE_LABELS_FAILED" for w in result["warnings"])
        sid = result["source"]["id"]
        assert all(r["printed_label"] is None for r in _db_pages(settings, sid))
        # manual revision still works after a failed inference
        rev = _db_course(settings, cid)
        assert client.patch(f"/api/v1/courses/{cid}/sources/{sid}/pages/2",
                            json={"revision": rev, "printed_label": "52"}).status_code == 200


def test_database_error_still_propagates(tmp_path):
    """The inference must not swallow real database failures."""
    settings = Settings(app_mode="test", data_dir=tmp_path)
    init_db(settings)
    with closing(connect(settings)) as db, db:
        db.execute("""CREATE TRIGGER fail_insert BEFORE INSERT ON sources
                      BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="test failure"):
            from app.services.ingest import ingest
            ingest(db, "c", settings.data_dir, "slides", "x", cn_pdf("标题 9\n正文")["file"][1])
        assert not list(settings.data_dir.glob("*.pdf"))


def test_demo_course_labels_preserved(tmp_path):
    """Seeded sample pages keep their curated labels next to an inferred upload."""
    with app_client(tmp_path) as (client, settings):
        cid = client.post("/api/v1/courses", json={"title": "样课", "mode": "demo"}).json()["id"]
        with closing(connect(settings)) as db:
            demo = db.execute(
                """SELECT p.ordinal, p.printed_label FROM pages p
                   JOIN sources s ON s.id=p.source_id
                   WHERE s.course_id=? AND s.name LIKE '%教材%' ORDER BY p.ordinal""",
                (cid,)).fetchall()
        assert [r["printed_label"] for r in demo] == [None, None, "1", "2"]
        sid = _upload(client, cid, cn_pdf(*[f"{body()}\n{700 + p}" for p in range(1, 4)]))["source"]["id"]
        assert [r["printed_label"] for r in _db_pages(settings, sid)] == ["701", "702", "703"]
        with closing(connect(settings)) as db:
            again = db.execute(
                """SELECT p.ordinal, p.printed_label FROM pages p
                   JOIN sources s ON s.id=p.source_id
                   WHERE s.course_id=? AND s.name LIKE '%教材%' ORDER BY p.ordinal""",
                (cid,)).fetchall()
        assert [r["printed_label"] for r in again] == [None, None, "1", "2"]


def test_zero_external_calls(tmp_path, monkeypatch):
    """Inference + upload use only local deterministic rules and the sandboxed
    local subprocess that extracts text. No outbound network, no model gateway."""
    called = {"subprocess": 0, "network": []}
    real_run = subprocess.run

    def spy_run(cmd, *a, **kw):
        called["subprocess"] += 1
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy_run)
    import socket
    real_connect = socket.socket.connect

    def spy_connect(self, address):
        if self.family == socket.AF_INET:  # remote endpoints only; local test plumbing is fine
            called["network"].append(address)
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", spy_connect)
    with app_client(tmp_path) as (client, settings):
        cid = _course(client)
        _upload(client, cid, cn_pdf(*[f"{body()}\n{10 + p}" for p in range(1, 5)]))
    assert called["subprocess"] == 1  # the local PDF text extraction only
    assert called["network"] == []


# ---------------------------------------------------------------------------
# 3. manual revision endpoint with inferred labels in place
# ---------------------------------------------------------------------------

def test_patch_update_clear_and_evidence(tmp_path):
    with app_client(tmp_path) as (client, settings):
        cid = _course(client)
        pages = [f"页面二专属说明\n{body()}\n{10 + p}" if p == 2 else f"{body()}\n{10 + p}"
                 for p in range(1, 5)]
        sid = _upload(client, cid, cn_pdf(*pages))["source"]["id"]
        base = f"/api/v1/courses/{cid}/sources/{sid}/pages"
        url = f"{base}/2"
        rev = _db_course(settings, cid)
        # correct the inferred value
        body_patch = {"revision": rev, "printed_label": "拾贰"}
        out = client.patch(url, json=body_patch)
        assert out.status_code == 200 and out.json() == {"revision": rev + 1, "printed_label": "拾贰"}
        # search/evidence surface the corrected value (fresh, not the import guess)
        items = client.get(f"/api/v1/courses/{cid}/search",
                           params={"q": "页面二专属说明", "limit": 4}).json()["items"]
        item = next(i for i in items if i["ordinal"] == 2)
        assert item["printed_label"] == "拾贰"
        ref = client.get(f"/api/v1/courses/{cid}/evidence/{item['id']}").json()
        assert ref["printed_label"] == "拾贰"
        # stale revision changes nothing
        stale = client.patch(url, json={"revision": rev, "printed_label": "旧"})
        assert stale.status_code == 409
        assert _db_pages(settings, sid)[1]["printed_label"] == "拾贰"
        # clearing returns null through every read path
        cleared = client.patch(url, json={"revision": rev + 1, "printed_label": None})
        assert cleared.json() == {"revision": rev + 2, "printed_label": None}
        assert _db_pages(settings, sid)[1]["printed_label"] is None
        # superseded source and cross-course requests cannot touch data
        other = _course(client)
        wrong = client.patch(f"/api/v1/courses/{other}/sources/{sid}/pages/2",
                             json={"revision": 1, "printed_label": "x"})
        assert wrong.status_code == 404
        sid2 = _upload(client, cid, cn_pdf("替换一\n内容", "替换二\n内容"), replace_id=sid)["source"]["id"]
        gone = client.patch(f"/api/v1/courses/{cid}/sources/{sid}/pages/1",
                            json={"revision": _db_course(settings, cid), "printed_label": "y"})
        assert gone.status_code == 404
        assert len(_db_pages(settings, sid2)) == 2


# ---------------------------------------------------------------------------
# 4. real chapter acceptance (opt-in; fixed expectations live only here)
# ---------------------------------------------------------------------------

@needs_pdf
def test_real_hello_chapter_twenty_pages(tmp_path):
    content = REAL_PDF.read_bytes()
    with app_client(tmp_path, "legacy") as (client, settings):
        cid = _course(client)
        result = _upload(client, cid, {"file": ("chapter.pdf", content, "application/pdf")})
        sid = result["source"]["id"]
        rows = _db_pages(settings, sid)
        assert len(rows) == 20
        labels = {r["ordinal"]: r["printed_label"] for r in rows}
        wrong = [o for o, label in labels.items() if label is not None and label != str(83 + o)]
        unknown = [o for o in range(1, 21) if labels[o] is None]
        assert labels[1] == "84", f"page 1 expected the standalone 84, got {labels[1]!r}"
        assert not wrong, f"mislabels: {[(o, labels[o]) for o in wrong]}"
        # card-mandated spot checks live only here, as evidence-fixed expectations
        assert labels[2] == "85" and labels[7] == "90" and labels[12] == "95"
        # card target: 20/20 correct, 0 mislabelled
        assert not unknown, f"pages left unknown: {unknown}"
        # every span still slices the untouched original text
        for span in _db_spans(settings, sid):
            text = rows[span["ordinal"] - 1]["text"]
            assert text[span["start"]:span["end"]].strip()


@needs_pdf
def test_real_chapter_legacy_and_v2_identical(tmp_path):
    """Same real chapter under both engines: identical stored text, identical
    span offsets (references unchanged), identical inferred labels."""
    content = REAL_PDF.read_bytes()
    captures = {}
    for mode in ("legacy", "v2"):
        with app_client(tmp_path / mode, mode) as (client, settings):
            cid = _course(client)
            sid = _upload(client, cid, {"file": ("chapter.pdf", content, "application/pdf")})["source"]["id"]
            captures[mode] = (
                [(r["ordinal"], r["pdf_page"], r["printed_label"], r["text"])
                 for r in _db_pages(settings, sid)],
                [(r["ordinal"], r["start"], r["end"], r["norm_for_search"])
                 for r in _db_spans(settings, sid)],
            )
    assert captures["legacy"] == captures["v2"]
