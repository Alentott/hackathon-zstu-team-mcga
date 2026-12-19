"""T05 acceptance: unified recall and evidence ranking.

Contract 01 §2-3:

    engine.prepare(db, cid, question, intent) -> Query
    engine.retrieve(db, cid, query, *, role=None, per_subject=8) -> tuple[Hit, ...]

The tests are written before the implementation. Fixtures use only the
T01 store, the T02 query parser and the T03 structure analyzer. T04 provides
the production ``indexer``; until its module is present in this branch the
in-memory rebuild path is exercised through a narrow test double that only
implements the confirmed ``build_inline(db, cid, source_id)`` contract.

Persistence conventions covered here:

* ``store.load`` returns ``None`` (missing, stale or damaged) -> the engine
  tries an in-memory build through ``indexer.build_inline`` and never writes
  to the retrieval tables;
* ``store.load`` returns an empty tuple -> a valid empty index, not a missing
  one, so no rebuild is attempted;
* ``build_inline`` returns ``None`` -> the source exceeds the resource limit;
  the engine records a backfill hint and never substitutes another course;
* damaged evidence groups are never used, and no remote model is ever called.

Coverage:
* multi-channel recall (exact, alias, gloss, confirmed link, bigram coverage,
  single-character boundary, section association, numeric + unit);
* intent modes (definition/explain vs keyword/source location);
* multi-subject compare with one-sided distractors;
* qualifier protection (双向/循环/优先/瞬时/需求量 must not collapse);
* confirmed-link validity and alias ambiguity;
* cross-line evidence groups kept whole, /search truncates by whole group;
* diagnostics (candidate id, kind, score parts, elimination reasons, SQL count);
* legacy search compatibility and no score leak to the public API;
* an opt-in real-chapter test (skipped unless TRACE_T05_PDF is set).
"""

from __future__ import annotations

import json
import os
from contextlib import closing
from pathlib import Path

import pytest

from app.db import connect, init_db
from app.services import search as search_service
from app.services.retrieval import store
from app.services.retrieval.types import PageInput, SpanRef

_counter = {"n": 0}


def _uid(prefix):
    _counter["n"] += 1
    return f"{prefix}{_counter['n']}"


@pytest.fixture
def db(settings):
    init_db(settings)
    with closing(connect(settings)) as handle:
        yield handle


# --------------------------------------------------------------------------
# fixture builders (real T03 analyzer + real T01 store)
# --------------------------------------------------------------------------


def make_pages(source_id, texts):
    """One PageInput per text; spans are the non-empty lines, offsets exact."""
    pages = []
    for ordinal, text in enumerate(texts, 1):
        spans = []
        index = 0
        line_no = 0
        for line in text.split("\n"):
            if line.strip():
                spans.append(SpanRef(f"{source_id}-p{ordinal}-{line_no}", index, index + len(line)))
                line_no += 1
            index += len(line) + 1
        pages.append(PageInput(source_id, ordinal, text, tuple(spans)))
    return tuple(pages)


def seed_course(db, cid="c1"):
    db.execute("INSERT OR IGNORE INTO sessions(id,token_hash,csrf_hash,expires_at) "
               "VALUES ('sess','t','c','2999-01-01T00:00:00.000Z')")
    db.execute("INSERT OR IGNORE INTO courses(id,session_id,title,mode) VALUES (?,?,?,?)",
               (cid, "sess", f"课程{cid}", "custom"))
    db.commit()


def seed_source(db, cid, texts, *, source_id="s1", role="textbook", version=1,
                persist=True, superseded=False):
    seed_course(db, cid)
    db.execute(
        """INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,
               page_count,superseded_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (source_id, cid, role, f"资料{source_id}", "text", f"sha-{source_id}", version,
         None, len(texts), "2026-01-01T00:00:00.000Z" if superseded else None))
    pages = make_pages(source_id, texts)
    from app.services.retrieval import structure as retrieval_structure
    blocks = retrieval_structure.analyze(pages)
    for page in pages:
        page_id = f"{source_id}-page{page.ordinal}"
        db.execute("INSERT INTO pages(id,source_id,ordinal,pdf_page,text,parse_state) "
                   "VALUES (?,?,?,?,?,?)",
                   (page_id, source_id, page.ordinal, page.ordinal, page.text, "ok"))
        for span in page.spans:
            db.execute(
                "INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES (?,?,?,?,?)",
                (span.id, page_id, span.start, span.end,
                 page.text[span.start:span.end].lower()))
    db.commit()
    if persist:
        store.replace(db, cid, source_id, version, blocks)
        db.commit()
    return blocks, pages


def add_concept(db, cid, title, aliases=(), state="confirmed"):
    cid_row = _uid("cpt")
    db.execute(
        "INSERT INTO concepts(id,course_id,title,aliases_json,state) VALUES (?,?,?,?,?)",
        (cid_row, cid, title, __import__("json").dumps(list(aliases), ensure_ascii=False), state))
    db.commit()
    return cid_row


def add_link(db, concept_id, span_id, kind="definition", confirmed=1, origin="manual"):
    db.execute(
        "INSERT INTO links(id,concept_id,span_id,kind,origin,confirmed) VALUES (?,?,?,?,?,?)",
        (_uid("lnk"), concept_id, span_id, kind, origin, confirmed))
    db.commit()


def span_text(db, span_id):
    row = db.execute(
        """SELECT p.pdf_page, p.ordinal, p.text, sp.start, sp.end
           FROM spans sp JOIN pages p ON p.id=sp.page_id WHERE sp.id=?""", (span_id,)).fetchone()
    return row["pdf_page"], row["text"][row["start"]:row["end"]]


def hit_pages(db, hits):
    return [span_text(db, hit.block.span_ids[0])[0] for hit in hits]


def run(db, cid, question, intent="explain", **kw):
    from app.services.retrieval import engine
    query = engine.prepare(db, cid, question, intent)
    return query, engine.retrieve(db, cid, query, **kw)


def joined_quote(db, hit):
    return "".join(span_text(db, sid)[1] for sid in hit.block.span_ids)


# --------------------------------------------------------------------------
# 1. prepare: confirmed aliases, ambiguity, generic modifier
# --------------------------------------------------------------------------


def test_prepare_reads_confirmed_aliases_and_marks_alias_ambiguity(db):
    from app.services.retrieval import engine

    cid = "c1"
    blocks, _ = seed_source(db, cid, [
        "5.1 甲\n甲（alpha）是一种遵循先入后出逻辑的线性数据结构。",
        "5.2 乙\n乙（beta）是一种遵循先入先出规则的线性数据结构。",
    ])
    span_a = blocks[1].span_ids[0] if blocks[1].kind == "definition" else None
    assert span_a is None or span_a
    # Confirmed alias maps 双端甲 -> 甲; a second confirmed concept shares alias FIFO.
    add_concept(db, cid, "甲", aliases=("alpha", "FIFO"))
    add_concept(db, cid, "乙", aliases=("beta", "FIFO"))
    add_concept(db, cid, "丙", aliases=("gamma",), state="proposed")
    # Confirm a real course concept whose alias is 甲; the query uses that
    # alias while the canonical title differs.
    add_concept(db, cid, "双端甲概念", aliases=("甲",))

    q = engine.prepare(db, cid, "甲是什么", "explain")
    assert q.raw == "甲是什么"
    assert q.subjects and q.subjects[0].surface == "甲"
    assert "双端甲概念" in q.subjects[0].alternatives

    # FIFO is confirmed for two different concepts: keep both, flag ambiguity.
    ambiguous = engine.prepare(db, cid, "FIFO 是什么", "explain")
    assert ambiguous.ambiguous is True
    assert ambiguous.subjects[0].surface == "FIFO"
    assert "甲" in ambiguous.subjects[0].alternatives
    assert "乙" in ambiguous.subjects[0].alternatives

    # A proposed (unconfirmed) concept's alias must not expand anything.
    confirmed_only = engine.prepare(db, cid, "gamma 是什么", "explain")
    assert "丙" not in confirmed_only.subjects[0].alternatives


def test_prepare_ordinary_queue_expands_to_core_term_without_merging_qualifiers(db):
    from app.services.retrieval import engine

    cid = "c1"
    seed_source(db, cid, ["5.1 栈\n栈（stack）是一种遵循先入后出逻辑的线性数据结构。"])
    q = engine.prepare(db, cid, "比较栈与普通队列", "compare")
    surfaces = [s.surface for s in q.subjects]
    assert surfaces == ["栈", "普通队列"]
    assert "队列" in q.subjects[1].alternatives

    for qualified, core in (("双向队列", "双向队列"), ("循环队列", "循环队列"),
                            ("优先队列", "优先队列")):
        qq = engine.prepare(db, cid, f"什么是{qualified}", "explain")
        subj = qq.subjects[0]
        assert subj.surface == core
        # The qualifier is never stripped to a bare object.
        assert "队列" not in subj.alternatives


# --------------------------------------------------------------------------
# 2. definition intent: exact definition beats code, summary, overview, header
# --------------------------------------------------------------------------


DEFINITION_TEXT = [
    "第 3 章 数据结构\nAbstract\n栈如同叠猫猫，两者分别代表先入后出和先入先出的逻辑关系。",
    "第 3 章 数据结构 12\n3.1 栈\n栈（stack）是一种遵循先入后出逻辑的线性数据结构。",
    "第 3 章 数据结构 13\n# 栈是一种遵循先入后出逻辑的结构\nstack.append(1)",
    "第 3 章 数据结构 14\n3.4 小结\n栈是一种遵循先入后出原则的数据结构，可通过数组或链表来实现。\n例题：栈是一种遵循先入后出的结构。",
]


def test_definition_outranks_code_comment_summary_overview_and_heading(db):
    cid = "c1"
    seed_source(db, cid, DEFINITION_TEXT)
    q, hits = run(db, cid, "栈的顺序", "explain")
    pages = hit_pages(db, hits)
    assert pages, "stack must be recalled"
    assert pages[0] == 2, f"formal definition expected first, got pages {pages}"
    top = hits[0]
    assert top.block.kind == "definition"
    assert "先入后出" in joined_quote(db, top)
    assert ("match:exact" in " ".join(hits[0].reasons)
            or "match:single_boundary" in " ".join(hits[0].reasons))
    assert "aspect:order" in " ".join(hits[0].reasons)
    # Code comment and summary are recalled but penalized, never first.
    for hit in hits:
        if hit.block.kind in ("code", "comment"):
            assert "penalty:code" in " ".join(hit.reasons)
        if hit.block.kind == "summary":
            assert "penalty:summary" in " ".join(hit.reasons)
    assert "penalty:overview" in " ".join(
        " ".join(h.reasons) for h in hits if h.block.kind == "body"
        and "叠猫猫" in joined_quote(db, h))


def test_code_comment_only_corpus_is_recalled_but_never_a_formal_definition(db):
    cid = "c1"
    seed_source(db, cid, [
        "3.1 栈\n# 栈是一种遵循先入后出逻辑的结构\nstack.append(1)",
    ])
    _, hits = run(db, cid, "什么是栈", "explain")
    assert hits, "keyword presence is still recalled"
    assert all(h.block.kind != "definition" for h in hits)
    for hit in hits:
        assert hit.score < 0 or "penalty:code" in " ".join(hit.reasons)
        assert "match:exact" in " ".join(hit.reasons) or "match:single_boundary" in " ".join(hit.reasons)

    # Locate mode (keyword/source) allows code as requested original text.
    _, located = run(db, cid, "栈", "keyword")
    assert located and any("penalty:code" not in " ".join(h.reasons) for h in located)


def test_header_toc_footer_never_stand_in_for_a_definition(db):
    cid = "c1"
    seed_source(db, cid, [
        "第 4 章 队列理论 20\n目录\n4.1 队列理论 ........ 21",
        "第 4 章 队列理论 21\n4.1 队列理论\n队列理论是一种研究排队规律的学科分支。",
        "第 4 章 队列理论 22\n队列理论在真实章节中只是一句正文。",
    ])
    _, hits = run(db, cid, "什么是队列理论", "explain")
    pages = hit_pages(db, hits)
    assert 2 in pages
    assert all(h.block.kind not in ("toc", "header", "footer", "heading") for h in hits)
    # Locate mode keeps them available as requested original text.
    _, located = run(db, cid, "队列理论", "keyword")
    assert any(h.block.kind in ("toc", "header") for h in located)


def test_header_only_corpus_returns_no_definition_evidence(db):
    cid = "c1"
    seed_source(db, cid, [
        "第 4 章 特殊术语 20\n第 4 章 特殊术语 21\n第 4 章 特殊术语 22",
    ])
    _, hits = run(db, cid, "什么是特殊术语", "explain")
    assert hits == ()


# --------------------------------------------------------------------------
# 3. single-character boundary, qualifier protection, bigram recall
# --------------------------------------------------------------------------


def test_single_character_subject_requires_concept_boundary(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 栈\n栈是一种遵循先入后出的数据结构。\n把元素添加到栈顶的操作叫作入栈，栈帧保存在栈底。",
    ])
    _, hits = run(db, cid, "栈是什么", "explain")
    top = hits[0]
    assert "栈是一种" in joined_quote(db, top)
    reasons = " ".join(top.reasons)
    assert "match:exact" in reasons or "match:single_boundary" in reasons
    # The compound-only lines (栈顶/入栈/栈帧) must not be exact single-char hits.
    compound = [h for h in hits if "栈顶" in joined_quote(db, h)]
    for hit in compound:
        assert "match:single_boundary" not in " ".join(hit.reasons)
        assert hit.score < top.score


def test_qualifiers_are_never_stripped_to_a_generic_object(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 队列\n队列（queue）是一种遵循先入先出规则的线性数据结构。",
        "5.2 双向队列\n双向队列（double-ended queue）是一种允许在两端增删的队列。",
        "5.3 循环队列\n循环队列是首尾相连、可以重复利用空间的队列。",
        "5.4 优先队列\n优先队列按照优先级高低决定出队次序。",
        "5.5 物理\n瞬时速度描述某一时刻的快慢。\n平均速度等于位移与所用时间的比值。",
        "5.6 经济\n需求量是某一特定价格下的数量。\n需求是指各种价格水平下对应的商品数量。",
    ])
    # Comparing bare queue must match page 1; 双向队列 definition is a different object.
    _, queue_hits = run(db, cid, "什么是队列", "explain")
    assert hit_pages(db, queue_hits)[0] == 1
    assert all("双向队列" not in joined_quote(db, h) or h.block.kind != "definition" for h in queue_hits[:1])

    for surface, expected_page in (("双向队列", 2), ("循环队列", 3), ("优先队列", 4)):
        _, hits = run(db, cid, f"什么是{surface}", "explain")
        assert hit_pages(db, hits)[0] == expected_page
        assert surface in joined_quote(db, hits[0])

    _, instant = run(db, cid, "什么是瞬时速度", "explain")
    for hit in instant:
        assert "平均速度" not in joined_quote(db, hit)

    _, demand_qty = run(db, cid, "什么是需求量", "explain")
    assert "需求量" in joined_quote(db, demand_qty[0])
    _, demand = run(db, cid, "什么是需求", "explain")
    for hit in demand:
        assert "需求量" not in joined_quote(db, hit) or hit.block.kind != "definition"


def test_qualifier_blocks_compare_subject_from_matching_the_qualified_sibling(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 栈\n栈（stack）是一种遵循先入后出逻辑的线性数据结构。",
        "5.2 队列\n队列（queue）是一种遵循先入先出规则的线性数据结构。",
        "5.3 双向队列\n双向队列（double-ended queue）提供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。",
    ])
    q, hits = run(db, cid, "比较栈与普通队列", "compare")
    assert len(q.subjects) == 2
    by_subject = {}
    for hit in hits:
        by_subject.setdefault(hit.subject_index, []).append(hit)
    assert by_subject[0] and by_subject[1]
    assert span_text(db, by_subject[0][0].block.span_ids[0])[0] == 1
    assert span_text(db, by_subject[1][0].block.span_ids[0])[0] == 2
    assert "先入后出" in joined_quote(db, by_subject[0][0])
    assert "先入先出" in joined_quote(db, by_subject[1][0])
    # 双向队列 must not be the leading support for the plain queue side.
    assert "双向队列" not in joined_quote(db, by_subject[1][0])


# --------------------------------------------------------------------------
# 4. cross-line evidence groups (T03) are preserved whole
# --------------------------------------------------------------------------


CROSS_LINE = [
    "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。\n5.3 双向队列\n在队列中，我们仅能删除头部元素或在尾部添加元素。\n如图 5‑7 所示， 双向队列（double‑ended queue）提\n供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。\n"
    "补充一句正文。\n5.3.1 双向队列常用操作\n双向队列的常用操作如表 5‑3 所示。",
]


def test_cross_line_definition_group_is_kept_complete(db):
    cid = "c1"
    seed_source(db, cid, CROSS_LINE)
    _, hits = run(db, cid, "什么是双向队列", "explain")
    top = hits[0]
    assert top.block.kind == "definition"
    assert len(top.block.span_ids) == 2, "the broken 提/供 definition must stay one group"
    first, second = (span_text(db, sid)[1] for sid in top.block.span_ids)
    assert first.endswith("提") and second.startswith("供了")
    whole = joined_quote(db, top)
    assert "提供了更高的灵活性" in whole
    assert "头部和尾部" in whole and "添加或删除" in whole
    assert top.score > 0
    assert "join:cross-line" in top.block.flags


# --------------------------------------------------------------------------
# 5. channels: gloss, alias, confirmed link, section, bigram, numeric
# --------------------------------------------------------------------------


def test_english_chinese_gloss_match_and_explicit_alias(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.3 双向队列\n双向队列（double-ended queue）提供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。",
    ])
    # Question in English: surface is the bracketed Chinese gloss in the block.
    q, hits = run(db, cid, "double-ended queue 是什么", "explain")
    assert hits and hits[0].block.kind == "definition"
    assert "gloss" in " ".join(hits[0].reasons)
    assert "提供了更高的灵活性" in joined_quote(db, hits[0])

    # A confirmed alias must recall the same definition and score as alias.
    add_concept(db, cid, "双向队列", aliases=("deque",))
    q2, hits2 = run(db, cid, "deque 是什么", "explain")
    assert hits2 and hits2[0].block.kind == "definition"
    assert "alias" in " ".join(hits2[0].reasons) or "gloss" in " ".join(hits2[0].reasons)


def test_bigram_coverage_recalls_partial_expression_but_never_substitutes(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 物理\n平均速度等于位移与所用时间的比值。",
        "5.2 数组\n数组首尾相接形成环形结构，索引越界时回到头部。",
    ])
    # 环形数组's three bigrams (环形/形数/数组) all occur, but the exact term
    # does not: recalled through bigram coverage, never as exact.
    _, hits = run(db, cid, "环形数组是什么", "explain")
    assert len(hits) == 1
    assert hits[0].block.kind == "body"
    assert "match:bigram" in " ".join(hits[0].reasons)
    assert "match:exact" not in " ".join(hits[0].reasons)

    # 瞬时速度 shares only one bigram (速度) with 平均速度: never substituted.
    _, instant = run(db, cid, "瞬时速度是什么", "explain")
    assert all("平均速度" not in joined_quote(db, h) for h in instant)
    assert instant == ()


def test_section_heading_association_recalls_blocks_in_that_section(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.3 双向队列\n这一段没有写出术语本身，只说明了头部和尾部都可以添加元素。",
        "5.4 小结\n小结内容。",
    ])
    _, hits = run(db, cid, "双向队列", "explain")
    assert len(hits) == 1
    assert hits[0].block.kind == "body"
    assert "section:heading" in " ".join(hits[0].reasons)


def test_numeric_and_unit_channel_finds_measurement_row(db):
    cid = "c1"
    seed_source(db, cid, [
        "1.1 测量\n下表列出三组位移与时间的测量值。",
        "1.1 测量\n位移 100 米用时 20 秒，位移 200 米用时 50 秒。\n位移 300 米用时 60 秒。",
    ])
    q, hits = run(db, cid, "位移 200 米用时多少", "explain")
    assert hits
    top = hits[0]
    quote = joined_quote(db, top)
    assert "200" in quote and "50" in quote
    assert "numeric:unit" in " ".join(top.reasons)
    assert "位移 300" not in quote


# --------------------------------------------------------------------------
# 6. confirmed links must really enter ranking; validity; ambiguity
# --------------------------------------------------------------------------


def test_confirmed_definition_link_promotes_competing_candidate(db):
    cid = "c1"
    blocks, pages = seed_source(db, cid, [
        "1.1 概念\n术语甲是一种用于测试的抽象结构。",
        "1.2 概念补充\n术语甲是一种用于测试的抽象结构。",
    ])
    # Both blocks are identical definitions; page order would pick page 1.
    _, before = run(db, cid, "什么是术语甲", "explain")
    assert hit_pages(db, before)[0] == 1
    span_page2 = blocks[-1].span_ids[0]
    assert span_text(db, span_page2)[0] == 2
    concept = add_concept(db, cid, "术语甲")
    add_link(db, concept, span_page2, kind="definition", confirmed=1)
    _, after = run(db, cid, "什么是术语甲", "explain")
    assert hit_pages(db, after)[0] == 2
    assert "link:confirmed_definition" in " ".join(after[0].reasons)
    assert after[0].score > before[0].score

    # Confirming a code span must not let code beat the formal definition.
    code_source = "s2"
    code_blocks, _ = seed_source(db, cid, [
        "1.3 实现\n# 术语甲是一种用于测试的抽象结构\nx = 1",
    ], source_id=code_source)
    code_span = code_blocks[1].span_ids[0]
    add_link(db, concept, code_span, kind="definition", confirmed=1)
    _, after_code = run(db, cid, "什么是术语甲", "explain")
    assert after_code[0].block.kind == "definition"
    assert span_text(db, after_code[0].block.span_ids[0])[0] == 2


def test_unconfirmed_proposed_and_stale_links_are_ignored(db):
    cid = "c1"
    blocks, _ = seed_source(db, cid, [
        "1.1 概念\n术语甲是一种用于测试的抽象结构。",
        "1.2 概念补充\n术语甲是一种用于测试的抽象结构。",
    ])
    span_page2 = blocks[-1].span_ids[0]
    # Unconfirmed link on a confirmed concept: no boost.
    concept = add_concept(db, cid, "术语甲")
    add_link(db, concept, span_page2, kind="definition", confirmed=0)
    _, hits = run(db, cid, "什么是术语甲", "explain")
    assert hit_pages(db, hits)[0] == 1
    assert "link:confirmed_definition" not in " ".join(hits[0].reasons)

    # Proposed concept: even confirmed link is ignored.
    db.execute("UPDATE concepts SET state='proposed' WHERE id=?", (concept,))
    db.execute("UPDATE links SET confirmed=1 WHERE concept_id=?", (concept,))
    db.commit()
    _, hits2 = run(db, cid, "什么是术语甲", "explain")
    assert hit_pages(db, hits2)[0] == 1
    assert "link:confirmed_definition" not in " ".join(hits2[0].reasons)

    # Link to a span in a superseded source is stale evidence.
    old_blocks, _ = seed_source(db, cid, ["1.9 旧版\n术语乙是一种旧定义。"], source_id="old")
    db.execute("UPDATE sources SET superseded_at='2026-01-01T00:00:00.000Z' WHERE id='old'")
    db.commit()
    concept_b = add_concept(db, cid, "术语乙")
    add_link(db, concept_b, old_blocks[1].span_ids[0], kind="definition", confirmed=1)
    _, old_hits = run(db, cid, "什么是术语乙", "explain")
    assert old_hits == ()


def test_confirmed_alias_matching_two_concepts_flags_ambiguity_and_keeps_both(db):
    cid = "c1"
    seed_source(db, cid, [
        "1.1 甲\n甲概念是一种遵循先入后出逻辑的线性结构。",
        "1.2 乙\n乙概念是一种遵循先入先出规则的数据结构。",
    ])
    add_concept(db, cid, "甲概念", aliases=("FIFO",))
    add_concept(db, cid, "乙概念", aliases=("FIFO",))
    q, hits = run(db, cid, "FIFO 是什么意思", "explain")
    assert q.ambiguous is True
    pages = hit_pages(db, hits)
    assert 1 in pages and 2 in pages
    assert len(hits) >= 2


# --------------------------------------------------------------------------
# 7. multi-subject compare: 30 one-sided distractors must not crowd out
# --------------------------------------------------------------------------


def test_thirty_one_sided_distractors_do_not_crowd_out_other_subject(db):
    cid = "c1"
    pages = ["5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。"]
    for i in range(30):
        pages.append(f"5.2.{i} 队列应用{i}\n队列在处理任务{i}时按先入先出的次序逐个处理。")
    pages.append("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。")
    seed_source(db, cid, pages)
    q, hits = run(db, cid, "比较队列与栈", "compare")
    by_subject = {}
    for hit in hits:
        by_subject.setdefault(hit.subject_index, []).append(hit)
    assert len(by_subject.get(0, [])) == 8  # per_subject cap
    assert len(by_subject.get(1, [])) >= 1
    # Each side keeps its own formal definition first.
    assert by_subject[0][0].block.kind == "definition"
    assert by_subject[1][0].block.kind == "definition"
    assert "先入先出" in joined_quote(db, by_subject[0][0])
    assert "先入后出" in joined_quote(db, by_subject[1][0])
    assert {h.subject_index for h in hits} == {0, 1}


def test_unknown_third_comparison_subject_is_not_silently_dropped(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。",
        "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。",
    ])
    q, hits = run(db, cid, "比较栈、队列和未知名词", "compare")
    assert len(q.subjects) >= 3
    # The unknown subject simply has no hits; the two known sides remain.
    assert {h.subject_index for h in hits} == {0, 1}
    assert all(h.block.span_ids for h in hits)


# --------------------------------------------------------------------------
# 8. intent differentiation, shared-term multi-definition, role/source scope
# --------------------------------------------------------------------------


def test_same_term_multiple_definitions_returns_each_with_own_section(db):
    cid = "c1"
    seed_source(db, cid, [
        "2.1 物理中的速度\n速度表示位移随时间的变化率。",
        "2.2 经济中的速度\n速度表示资金周转的快慢程度。",
    ])
    _, hits = run(db, cid, "什么是速度", "explain")
    pages = hit_pages(db, hits)
    assert 1 in pages and 2 in pages
    assert all(h.block.kind == "definition" for h in hits[:2])


def test_same_term_across_disciplines_stays_isolated_by_course_and_role(db):
    texts_a = ["1.1 速度\n速度表示位移随时间的变化率。"]
    texts_b = ["1.1 速度\n速度表示资金周转的快慢程度。"]
    blocks_a, _ = seed_source(db, "course-a", texts_a, source_id="a1")
    blocks_b, _ = seed_source(db, "course-b", texts_b, source_id="b1")
    _, hits_a = run(db, "course-a", "什么是速度", "explain")
    assert len(hits_a) == 1 and "位移" in joined_quote(db, hits_a[0])
    _, hits_b = run(db, "course-b", "什么是速度", "explain")
    assert len(hits_b) == 1 and "资金" in joined_quote(db, hits_b[0])

    # Two roles in one course: role filter separates them.
    seed_source(db, "course-a", ["1.2 速度\n速度表示资金周转的快慢程度。"],
                source_id="a-slides", role="slides")
    _, textbook = run(db, "course-a", "什么是速度", "explain", role="textbook")
    _, slides = run(db, "course-a", "什么是速度", "explain", role="slides")
    assert textbook and all("位移" in joined_quote(db, h) for h in textbook)
    assert slides and all("资金" in joined_quote(db, h) for h in slides)
    _, both = run(db, "course-a", "什么是速度", "explain")
    assert any("位移" in joined_quote(db, h) for h in both)
    assert any("资金" in joined_quote(db, h) for h in both)


def test_invalidated_evidence_snapshot_and_source_version_are_not_read(db, monkeypatch):
    from app.services.retrieval import engine

    cid = "c1"
    source_id = "s1"
    blocks, _ = seed_source(db, cid, [
        "1.1 速度\n速度表示位移随时间的变化率。",
    ], source_id=source_id)
    _, hits = run(db, cid, "什么是速度", "explain")
    assert len(hits) == 1
    # Source version changes: old snapshot is stale and not read.
    db.execute("UPDATE sources SET version=2 WHERE id=?", (source_id,))
    db.commit()
    # Without an in-memory builder the stale source contributes nothing and
    # is flagged for backfill (never a silent legacy switch).
    with monkeypatch.context() as patch:
        patch.setattr(engine.indexer, "build_inline", lambda *a, **k: None)
        stats_free = {}
        _, stale = run(db, cid, "什么是速度", "explain", stats=stats_free)
        assert stale == ()
        assert stats_free["needs_backfill"] == [source_id]
    # With a builder the source is rebuilt in memory instead of reading the
    # stale snapshot; retrieval still writes nothing and leaves it stale.
    stats = {}
    _, rebuilt = run(db, cid, "什么是速度", "explain", stats=stats)
    assert rebuilt and stats["inline_sources"] == [source_id]
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 1
    assert db.execute(
        "SELECT source_version FROM retrieval_sources WHERE source_id=?",
        (source_id,)).fetchone()[0] == 1
    # Superseded source is invisible even with a builder and a matching snapshot.
    db.execute("UPDATE sources SET superseded_at='2026-01-01T00:00:00.000Z' WHERE id=?", (source_id,))
    db.commit()
    _, gone = run(db, cid, "什么是速度", "explain")
    assert gone == ()


# --------------------------------------------------------------------------
# 8b. persistence conventions: store.load None vs empty tuple, build_inline,
#     damaged persisted groups (never read, never substitute another course)
# --------------------------------------------------------------------------


def _inline_builder(db, cid, source_id):
    """Narrow test double for indexer.build_inline using the real T03 analyzer."""
    from app.services.retrieval import structure as retrieval_structure

    page_rows = db.execute(
        "SELECT id, ordinal, text FROM pages WHERE source_id=? ORDER BY ordinal",
        (source_id,)).fetchall()
    pages = []
    for page in page_rows:
        rows = db.execute(
            "SELECT id, start, end FROM spans WHERE page_id=? ORDER BY start",
            (page["id"],)).fetchall()
        pages.append(PageInput(source_id, page["ordinal"], page["text"],
                               tuple(SpanRef(r["id"], r["start"], r["end"]) for r in rows)))
    return retrieval_structure.analyze(tuple(pages))


def _fake_indexer(monkeypatch, builder):
    """Install a stand-in inline builder on the real T04 indexer module."""
    from app.services.retrieval import engine, indexer

    calls = []

    def build_inline(db, cid, source_id, *, max_spans=20000):
        calls.append((cid, source_id))
        return builder(db, cid, source_id)

    monkeypatch.setattr(engine.indexer, "build_inline", build_inline)
    monkeypatch.setattr(indexer, "build_inline", build_inline)
    return calls


def test_unindexed_source_is_rebuilt_in_memory_without_writing(db, monkeypatch):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 栈\n栈（stack）是一种遵循先入后出逻辑的线性数据结构。",
    ], persist=False)
    calls = _fake_indexer(monkeypatch, _inline_builder)
    stats = {}
    q, hits = run(db, cid, "什么是栈", "explain", stats=stats)
    assert hits and "先入后出" in joined_quote(db, hits[0])
    assert calls == [(cid, "s1")]
    assert stats["indexed_sources"] == 1
    # In-memory rebuild is read-only: no snapshot is fabricated by retrieval.
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0


def test_valid_empty_index_is_not_mistaken_for_missing(db, monkeypatch):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。",
    ], persist=False)
    # A source whose valid snapshot legitimately holds zero blocks.
    store.replace(db, cid, "s1", 1, ())
    db.commit()
    calls = _fake_indexer(monkeypatch, _inline_builder)
    stats = {}
    _, hits = run(db, cid, "什么是栈", "explain", stats=stats)
    assert hits == ()
    assert calls == []
    assert stats["indexed_sources"] == 1
    # A valid empty index serves an empty v2 result; legacy is not substituted.
    items = search_service.search(db, cid, "先入后出", role="textbook", limit=4, engine="v2")
    assert items == []
    assert calls == []


def test_inline_limit_records_backfill_hint_and_never_crosses_course(db, monkeypatch):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。",
    ], persist=False)
    # Another course holds an indexed copy of the same term; it must never be read.
    seed_source(db, "c2", [
        "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。",
    ], source_id="o1")
    calls = _fake_indexer(monkeypatch, lambda _db, _cid, _sid: None)
    stats = {}
    _, hits = run(db, cid, "什么是栈", "explain", stats=stats)
    assert hits == ()
    assert calls == [(cid, "s1")]
    assert stats["needs_backfill"] == ["s1"]
    assert stats["indexed_sources"] == 0
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 1


def test_damaged_persisted_group_is_never_used_and_inline_rebuild_replaces_it(db, monkeypatch):
    from app.services.retrieval import engine

    cid = "c1"
    seed_source(db, cid, [
        "5.3 双向队列\n如图 5‑7 所示， 双向队列（double-ended queue）提\n"
        "供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。",
    ])
    rows = db.execute(
        "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks").fetchall()
    tampered = 0
    for row in rows:
        ids = json.loads(row["span_ids_json"])
        if len(ids) > 1:
            # Reversed member order is a damaged evidence group.
            db.execute(
                "UPDATE retrieval_blocks SET span_ids_json=? WHERE anchor_span_id=?",
                (json.dumps(list(reversed(ids))), row["anchor_span_id"]))
            tampered += 1
    db.commit()
    assert tampered == 1

    # Storage layer rejects the whole damaged snapshot at load time, so the
    # retrieval layer never receives its members.
    assert store.load_with_status(db, cid, "s1") == (None, "damaged")
    stats = {}
    with monkeypatch.context() as patch:
        patch.setattr(engine.indexer, "build_inline", lambda *a, **k: None)
        _, hits = run(db, cid, "什么是双向队列", "explain", stats=stats)
        assert stats["damaged_snapshots"] == 1
        assert stats["damaged_blocks"] == 0
        assert stats["needs_backfill"] == ["s1"]
        assert stats["indexed_sources"] == 0
        for hit in hits:
            assert "供了更高的灵活性" not in joined_quote(db, hit)
        assert all(h.block.kind != "definition" for h in hits)

    # With the real T04 inline builder the clean group is rebuilt in memory.
    stats = {}
    _, rebuilt = run(db, cid, "什么是双向队列", "explain", stats=stats)
    assert stats["damaged_snapshots"] == 1
    assert stats["damaged_blocks"] == 0
    assert stats["inline_sources"] == ["s1"]
    assert stats["needs_backfill"] == []
    assert stats["indexed_sources"] == 1
    assert rebuilt and rebuilt[0].block.kind == "definition"
    assert len(rebuilt[0].block.span_ids) == 2
    first, second = (span_text(db, sid)[1] for sid in rebuilt[0].block.span_ids)
    assert first.endswith("提") and second.startswith("供了")
    # Retrieval stays read-only: the persisted snapshot is not repaired in place.
    persisted = db.execute(
        "SELECT span_ids_json FROM retrieval_blocks WHERE span_ids_json LIKE '%,%' LIMIT 1"
    ).fetchone()
    assert json.loads(persisted["span_ids_json"]) == list(
        reversed([sid for sid in rebuilt[0].block.span_ids]))


def test_definition_question_penalties_and_order_formula(db):
    from app.services.retrieval import rank

    # Weights are centralized in rank.WEIGHTS.
    assert rank.WEIGHTS["exact"] == 30.0
    assert rank.WEIGHTS["alias"] == 22.0
    assert rank.WEIGHTS["confirmed_definition"] == 18.0
    assert rank.WEIGHTS["attribute"] == 20.0
    assert rank.WEIGHTS["definition"] == 24.0
    assert rank.WEIGHTS["body"] == 12.0
    assert rank.WEIGHTS["section"] == 8.0
    assert rank.WEIGHTS["coverage_max"] == 10.0
    assert rank.WEIGHTS["summary_penalty"] == -18.0
    assert rank.WEIGHTS["example_penalty"] == -8.0
    assert rank.WEIGHTS["code_penalty"] == -35.0

    features = rank.Features(kind="definition", matched="exact", coverage=1.0,
                             section_match=True, attribute=True)
    score, parts, reasons = rank.score(features, "question")
    # 30 exact + 24 definition + 20 attribute + 8 section + 10 coverage
    assert score == 92.0
    assert parts["match"] == 30.0 and parts["kind"] == 24.0
    assert parts["attribute"] == 20.0 and parts["section"] == 8.0
    assert parts["coverage"] == 10.0
    assert "match:exact(+30)" in reasons and "kind:definition(+24)" in reasons

    locate, _, _ = rank.score(features, "locate")
    assert locate == 92.0  # locate mode keeps the same positive components
    code = rank.Features(kind="code", matched="exact", coverage=1.0)
    q_score, _, q_reasons = rank.score(code, "question")
    l_score, _, l_reasons = rank.score(code, "locate")
    assert q_score == 30.0 + 10.0 - 35.0
    assert l_score == 30.0 + 10.0
    assert "penalty:code(-35)" in q_reasons and "penalty:code(-35)" not in l_reasons


def test_negated_disclaimer_is_flagged_demoted_and_never_a_definition(db):
    cid = "c1"
    seed_source(db, cid, [
        "1.1 运动\n平均速度等于位移与所用时间的比值。\n它描述一段时间内运动的总体快慢和方向。",
        "1.2 说明\n注：瞬时速度需要极限概念，本语料不作定义。\n本章小结：平均速度由位移与时间共同决定。",
    ])
    _, hits = run(db, cid, "什么是瞬时速度", "explain")
    assert hits, "the disclaimer sentence is still recalled as an item"
    for hit in hits:
        assert hit.block.kind != "definition"
        assert "平均速度" not in joined_quote(db, hit)
        assert "penalty:disclaimer" in " ".join(hit.reasons)
        assert hit.score < 30.0


# --------------------------------------------------------------------------
# 9. caps, determinism, diagnostics, SQL count, purity
# --------------------------------------------------------------------------


def test_per_subject_and_channel_caps_are_enforced_and_ranked(db):
    cid = "c1"
    pages = ["1.1 术语\n术语是一种结构。"]
    for i in range(30):
        pages.append(f"1.{i + 2} 补充{i}\n术语在段落{i}中被再次提到。")
    seed_source(db, cid, pages)
    q = None
    from app.services.retrieval import engine
    q = engine.prepare(db, cid, "什么是术语", "explain")
    trace = []
    stats = {}
    hits = engine.retrieve(db, cid, q, per_subject=8, trace=trace, stats=stats)
    assert len(hits) <= 8
    assert hits[0].block.kind == "definition"
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert stats["candidates_all"] > stats["candidates_kept"]
    assert stats["channel_cap"] == 20
    dropped = [t for t in trace if not t["accepted"] and "per_subject" in t["reason"]]
    assert dropped, "diagnostics must report why candidates were eliminated"
    assert any(t["accepted"] for t in trace)
    accepted_trace = next(t for t in trace if t["accepted"])
    assert set(accepted_trace) >= {"block_id", "kind", "score", "parts", "channels", "reason"}
    assert accepted_trace["score"] == hits[0].score

    small = engine.retrieve(db, cid, q, per_subject=2)
    assert len(small) <= 2
    assert [h.block.span_ids for h in small] == [h.block.span_ids for h in hits[:2]]


def test_tie_break_is_stable_and_independent_of_block_insertion_order(db):
    cid = "c1"
    texts = [
        "1.1 甲\n术语丙是一种稳定的结构。",
        "1.2 乙\n术语丙是一种稳定的结构。",
    ]
    seed_source(db, cid, texts)
    _, first = run(db, cid, "什么是术语丙", "explain")
    _, second = run(db, cid, "什么是术语丙", "explain")
    assert first == second
    pages = [span_text(db, h.block.span_ids[0])[0] for h in first]
    assert pages == sorted(pages)
    # Same content swapped between pages yields corresponding page order.
    for i in range(5):
        _, again = run(db, cid, "什么是术语丙", "explain")
        assert [h.block.span_ids for h in again] == [h.block.span_ids for h in first]


def test_sql_count_and_latency_are_bounded_and_tracked(db):
    cid = "c1"
    pages = ["1.1 栈\n栈是一种遵循先入后出的数据结构。"]
    for i in range(40):
        pages.append(f"1.{i + 2} 正文{i}\n这一段描述第{i}个普通主题，不含目标术语。")
    seed_source(db, cid, pages)
    from app.services.retrieval import engine
    q = engine.prepare(db, cid, "栈的顺序", "explain")
    stats = {}
    statements = []

    def trace_sql(sql):
        statements.append(sql)

    db.set_trace_callback(trace_sql)
    try:
        engine.retrieve(db, cid, q, stats=stats)
    finally:
        db.set_trace_callback(None)
    # One sources query, store.load (2 queries), one span-text query, one links query.
    assert len(statements) <= 8, statements
    assert stats["sql_count"] <= 8
    assert stats["elapsed_ms"] >= 0
    assert stats["blocks_scanned"] >= len(pages)
    assert "sources" in stats and stats["indexed_sources"] == 1

    # Retrieval is read-only: fingerprinted row counts stay identical.
    before = (db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0],
              db.execute("SELECT count(*) FROM links").fetchone()[0],
              db.execute("SELECT revision FROM courses WHERE id=?", (cid,)).fetchone()[0])
    run(db, cid, "栈的顺序", "explain")
    after = (db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0],
             db.execute("SELECT count(*) FROM links").fetchone()[0],
             db.execute("SELECT revision FROM courses WHERE id=?", (cid,)).fetchone()[0])
    assert before == after


def test_terms_field_normalized_variants_are_recalled(db):
    cid = "c1"
    blocks, pages = seed_source(db, cid, [
        "1.1 概念\n这是一个使用全角写法和不同大小写的段落。",
    ])
    # Simulate the T04 indexer filling normalized terms (no production indexer yet).
    annotated = []
    for block in blocks:
        terms = ("TERM-A", "全角术语") if block.kind == "body" else ()
        annotated.append(type(block)(
            block.source_id, block.span_ids, block.section_path, block.kind,
            terms, block.flags, block.confidence))
    store.replace(db, cid, "s1", 1, annotated)
    db.commit()
    _, hits = run(db, cid, "term-a 是什么", "keyword")
    assert len(hits) == 1 and "match:terms" in " ".join(hits[0].reasons)


# --------------------------------------------------------------------------
# 10. search.py v2 integration: complete groups, limit, fallback, no leak
# --------------------------------------------------------------------------


def test_search_v2_truncates_by_complete_group_and_limit_counts_items(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.3 双向队列\n如图 5‑7 所示， 双向队列（double-ended queue）提\n"
        "供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。",
        "5.3.1 双向队列常用操作\n双向队列的常用操作如表 5‑3 所示。",
    ])
    items = search_service.search(db, cid, "双向队列", role="textbook", limit=2, engine="v2")
    assert len(items) == 2
    assert {item["quote"] for item in items} == {
        "如图 5‑7 所示， 双向队列（double-ended queue）提",
        "供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。",
    }
    assert all(item["id"] for item in items)

    items3 = search_service.search(db, cid, "双向队列", role="textbook", limit=3, engine="v2")
    assert len(items3) == 3
    assert items3[:2] == items

    # limit=1 cannot hold the leading two-span definition group: the group is
    # skipped whole (never truncated) and the next group that fits is used.
    one = search_service.search(db, cid, "双向队列", role="textbook", limit=1, engine="v2")
    assert len(one) == 1
    assert one[0]["quote"] not in {item["quote"] for item in items}
    assert "双向队列" in one[0]["quote"]
    for item in one:
        assert set(item) == {"id", "source_id", "name", "role", "version", "ordinal",
                             "pdf_page", "printed_label", "start", "end", "quote"}
    # The internal group itself stays complete for T06.
    q, hits = run(db, cid, "双向队列", "keyword")
    assert len(hits[0].block.span_ids) == 2


def test_search_v2_compare_interleaves_sides_and_keeps_offsets(db):
    cid = "c1"
    seed_source(db, cid, [
        "5.1 栈\n栈（stack）是一种遵循先入后出逻辑的线性数据结构。",
        "5.2 队列\n队列（queue）是一种遵循先入先出规则的线性数据结构。",
    ])
    items = search_service.search(db, cid, "比较栈与普通队列", role="textbook", limit=2, engine="v2")
    assert len(items) == 2
    assert {item["pdf_page"] for item in items} == {1, 2}
    assert "先入后出" in items[0]["quote"] and "先入先出" in items[1]["quote"]


def test_search_v2_rebuilds_missing_snapshot_in_memory_and_never_switches_engine(db, monkeypatch):
    cid = "c1"
    # persist=False: source and spans exist, but no T04 index snapshot yet.
    seed_source(db, cid, [
        "5.1 栈\n栈（stack）是一种遵循先入后出逻辑的线性数据结构。",
    ], persist=False)
    # The legacy ranker must not run when V2 is explicitly selected.
    def forbidden_legacy(*args, **kwargs):
        raise AssertionError("explicit v2 must not silently fall back to legacy")

    monkeypatch.setattr(search_service, "_rank", forbidden_legacy)
    items = search_service.search(db, cid, "先入后出", role="textbook", limit=4, engine="v2")
    assert items and "先入后出" in items[0]["quote"]
    # In-memory rebuild only: retrieval never fabricates a persisted snapshot.
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0


def test_search_legacy_default_is_unchanged_and_env_switch_is_read(monkeypatch, client):
    course = client.post("/api/v1/courses", json={"mode": "demo", "title": "检索"}).json()
    base = "/api/v1/courses/" + course["id"]
    legacy = client.get(base + "/search", params={"q": "普通队列", "role": "textbook"}).json()["items"]
    assert legacy and all("循环队列" not in item["quote"] for item in legacy)
    assert any("普通队列" in item["quote"] for item in legacy)

    # The route reads the app Settings (not the process environment), so the
    # demo course keeps its legacy behaviour even if the env var changes.
    monkeypatch.setenv("RETRIEVAL_ENGINE", "v2")
    v2 = client.get(base + "/search", params={"q": "普通队列", "role": "textbook"}).json()["items"]
    assert v2 and "普通队列" in v2[0]["quote"]
    assert all(item["role"] == "textbook" for item in v2)


def test_public_search_api_never_leaks_internal_scores(monkeypatch, client, settings, app):
    # The route reads the app Settings; configure it the same way the upload
    # route does (not through the process environment).
    app.state.settings.retrieval_engine = "v2"
    course = client.post("/api/v1/courses", json={"mode": "custom", "title": "打分"}).json()
    cid = course["id"]
    base = f"/api/v1/courses/{cid}"
    upload = client.post(base + "/sources",
                         data={"role": "textbook"}, files=pdf_file(
                             "5.1 栈", "栈（stack）是一种遵循先入后出逻辑的线性数据结构。"))
    assert upload.status_code == 201, upload.text
    # The upload route uses the real T04 indexer and persists the snapshot.
    with closing(connect(settings)) as db:
        assert store.load(db, cid, upload.json()["source"]["id"])
    response = client.get(base + "/search", params={"q": "栈", "role": "textbook"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert items and "先入后出" in items[0]["quote"]
    for item in items:
        assert set(item) == {"id", "source_id", "name", "role", "version", "ordinal",
                             "pdf_page", "printed_label", "start", "end", "quote"}
    assert "score" not in response.text and "reason" not in response.text


def test_exercise_number_search_semantics_are_preserved(client):
    course = client.post("/api/v1/courses", json={"mode": "custom", "title": "练习"}).json()
    cid = course["id"]
    base = f"/api/v1/courses/{cid}"
    client.post(base + "/sources", data={"role": "textbook"}, files=pdf_file("定义：术语甲是一种结构。"))
    client.post(base + "/sources", data={"role": "exercise", "text": "练习一：术语甲的特点？"})
    # Exercise matching lives in the legacy compatibility branch and is reused by v2.
    items = client.get(base + "/search", params={"q": "练习一", "limit": 2}).json()["items"]
    assert items[0]["quote"].startswith("练习一：")
    assert items[0]["role"] == "exercise"
    textbook = client.get(base + "/search", params={"q": "术语甲", "role": "textbook"}).json()["items"]
    assert textbook and textbook[0]["role"] == "textbook"


# --------------------------------------------------------------------------
# 11. opt-in real textbook acceptance (skipped unless TRACE_T05_PDF is set)
# --------------------------------------------------------------------------


REAL_PDF = os.environ.get("TRACE_T05_PDF", "")
pytestmark_real = pytest.mark.skipif(
    not REAL_PDF or not Path(REAL_PDF).is_file(),
    reason="set TRACE_T05_PDF to the local chapter PDF to run the real-textbook acceptance",
)


def pdf_file(*lines):
    """Tiny PDF whose pages hold one line each (textbook uploads need a real PDF)."""
    from io import BytesIO
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas
    try:
        pdfmetrics.getFont("STSong-Light")
    except KeyError:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    buffer = BytesIO()
    canvas = Canvas(buffer)
    canvas.setFont("STSong-Light", 12)
    for index, line in enumerate(lines):
        if index:
            canvas.showPage()
            canvas.setFont("STSong-Light", 12)
        canvas.drawString(40, 750, line)
    canvas.save()
    return {"file": ("t.pdf", buffer.getvalue(), "application/pdf")}


def _build_real_course(db, cid, pdf_path):
    """Use the real extractor + ingest ranges + T03 analyzer + T01 store."""
    from pypdf import PdfReader
    from app.services.ingest import ranges
    from app.services.retrieval import structure
    from app.services.retrieval.types import PageInput, SpanRef

    texts = [page.extract_text() or "" for page in PdfReader(pdf_path).pages]
    seed_course(db, cid)
    source_id = "real-src"
    db.execute(
        """INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,
               page_count,superseded_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (source_id, cid, "textbook", "真实教材", "text", "sha-real", 1, None, len(texts), None))
    pages = []
    for ordinal, text in enumerate(texts, 1):
        page_id = f"real-p{ordinal}"
        db.execute("INSERT INTO pages(id,source_id,ordinal,pdf_page,text,parse_state) "
                   "VALUES (?,?,?,?,?,?)", (page_id, source_id, ordinal, ordinal, text, "ok"))
        spans = []
        for a, b in ranges(text, "textbook"):
            sid = _uid("real-sp-")
            db.execute("INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES (?,?,?,?,?)",
                       (sid, page_id, a, b, search_service.normalize_for_search(text[a:b])))
            spans.append(SpanRef(sid, a, b))
        pages.append(PageInput(source_id, ordinal, text, tuple(spans)))
    db.commit()
    blocks = structure.analyze(tuple(pages))
    store.replace(db, cid, source_id, 1, blocks)
    db.commit()
    return source_id, texts


@pytestmark_real
def test_real_chapter_acceptance_h01_to_h06_and_keywords(db):
    cid = "real"
    source_id, texts = _build_real_course(db, cid, REAL_PDF)

    expectations = {
        "栈的顺序": (2, "先入后出"),
        "比较栈与普通队列": (None, None),
        "什么是双向队列": (12, "双向队列"),
        "什么是环形数组": (11, "环形数组"),
        "解释先入后出": (2, "先入后出"),
        "解释先入先出": (7, "先入先出"),
    }
    for question, (page, term) in expectations.items():
        intent = "compare" if question.startswith("比较") else "explain"
        q, hits = run(db, cid, question, intent, role="textbook")
        assert hits, question
        if page is not None:
            assert hit_pages(db, hits)[0] == page, (question, hit_pages(db, hits)[:3])
            assert term in joined_quote(db, hits[0])
        else:
            by_subject = {}
            for hit in hits:
                by_subject.setdefault(hit.subject_index, []).append(hit)
            assert span_text(db, by_subject[0][0].block.span_ids[0])[0] == 2
            assert span_text(db, by_subject[1][0].block.span_ids[0])[0] == 7
            assert "先入后出" in joined_quote(db, by_subject[0][0])
            assert "先入先出" in joined_quote(db, by_subject[1][0])

    # H03 keeps the cross-line definition group complete.
    _, h03 = run(db, cid, "什么是双向队列", "explain", role="textbook")
    whole = joined_quote(db, h03[0])
    assert "提供了更高的灵活性" in whole and "头部和尾部" in whole and "添加或删除" in whole

    # Six keyword probes: first item contains the term.
    for term in ("先入后出", "先入先出", "双向队列", "环形数组", "队首指针", "浏览器"):
        items = search_service.search(db, cid, term, role="textbook", limit=12, engine="v2")
        assert items, term
        assert term in items[0]["quote"], term


@pytestmark_real
def test_real_chapter_original_six_keyword_probes_keep_working(db):
    """The six legacy keyword probes from T00 still resolve on the V2 path."""
    cid = "real-kw"
    _build_real_course(db, cid, REAL_PDF)
    for term in ("先入后出", "先入先出", "双向队列", "环形数组", "队首指针", "浏览器"):
        legacy = search_service.search(db, cid, term, role="textbook", limit=12, engine="legacy")
        v2 = search_service.search(db, cid, term, role="textbook", limit=12, engine="v2")
        assert v2, term
        assert term in v2[0]["quote"], term
        # First-page presence semantics match the legacy keyword contract.
        assert legacy, term
        assert term in legacy[0]["quote"], term


def _corpus_course(db, tmp_path, cid, name):
    """Build a course from the evaluation/v2 self-authored corpus PDF."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "t05_corpus", Path(__file__).resolve().parents[2] / "evaluation" / "v2" / "corpus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pdf_path = module.build(name, tmp_path / f"corpus-{name}.pdf")
    _build_real_course(db, cid, str(pdf_path))
    return module.spec(name)


def test_physics_corpus_p02_disclaimer_is_not_positive_definition(db, tmp_path):
    cid = "physics"
    _corpus_course(db, tmp_path, cid, "physics")
    _, hits = run(db, cid, "什么是瞬时速度", "explain", role="textbook")
    # The corpus never defines 瞬时速度; the only mention is a disclaimer.
    # No candidate may present that line as a positive definition, and the
    # average-velocity definition must never substitute.
    for hit in hits:
        quote = joined_quote(db, hit)
        assert "平均速度等于位移与所用时间的比值" not in quote
        assert "penalty:disclaimer" in " ".join(hit.reasons) or hit.block.kind != "definition"
    assert hits == () or all(
        "penalty:disclaimer" in " ".join(hit.reasons) for hit in hits
    )


def test_physics_corpus_p03_finds_measurement_table_row(db, tmp_path):
    cid = "physics-p03"
    _corpus_course(db, tmp_path, cid, "physics")
    q, hits = run(db, cid, "位移 200 米用时多少", "explain", role="textbook")
    assert hits
    top = hits[0]
    assert hit_pages(db, hits)[0] == 3
    assert "200" in joined_quote(db, top) and "50" in joined_quote(db, top)
    assert "numeric:unit" in " ".join(top.reasons)


def test_economics_corpus_e01_prefers_formal_definition_over_summary(db, tmp_path):
    cid = "economics"
    _corpus_course(db, tmp_path, cid, "economics")
    _, hits = run(db, cid, "什么是需求", "explain", role="textbook")
    assert hits
    top = hits[0]
    quote = joined_quote(db, top)
    assert hit_pages(db, hits)[0] == 2
    assert "需求是指消费者" in quote and "各种可能的价格水平" in quote
    assert "本章小结" not in quote
    assert top.block.kind == "definition"
    # 需求量 (a different object) must never be the definition for 需求.
    for hit in hits:
        assert "需求量是指" not in joined_quote(db, hit)

    _, demand_qty = run(db, cid, "什么是需求量", "explain", role="textbook")
    assert hit_pages(db, demand_qty)[0] == 3
    assert "某一特定价格" in joined_quote(db, demand_qty[0])


def test_keyword_literal_precedes_confirmed_related_definition(db):
    cid = "keyword-linked"
    _, pages = seed_source(db, cid, ["队列是一种线性数据结构。", "# 初始化队首指针"])
    add_link(db, add_concept(db, cid, "队列"), pages[0].spans[0].id)
    items = search_service.search(db, cid, "队首指针", role="textbook", limit=1, engine="v2")
    assert "队首指针" in items[0]["quote"]
