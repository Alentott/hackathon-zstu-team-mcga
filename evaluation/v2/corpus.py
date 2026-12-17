"""Self-authored two-subject corpora for V2 mechanism checks (task T00).

These are synthetic and deliberately small. They exist to prove the retrieval
pipeline *migrates* to other subjects - that nothing is keyed to Hello-algo
chapter 5, its page numbers or its question wording. They are explicitly NOT
evidence of accuracy on real teaching material; that claim needs a real chapter
the team is licensed to use (see 02-验收与交接.md).

Each corpus declares, per case, the facts a correct answer may cite and the
fragments that must never be counted as support. The scorer enforces both.

Two traps are built in on purpose:

physics    The corpus defines 平均速度 and never defines 瞬时速度. A correct
           engine returns insufficient. Substituting the average-velocity
           definition is the failure being hunted.

economics  需求 and 需求量 coexist on different pages with genuinely different
           definitions. A compare answer must support both sides separately;
           answering with one side, or with a sentence that merely mentions
           both, is a failure.

Every page also carries a running header, so a header that happens to contain
the term cannot be mistaken for a definition.

Text is authored here, rendered with reportlab using the standard CJK CID font
(no external font files are distributed) and round-trip verified against pypdf
before use, following scripts/build_demo.py.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

from pypdf import PdfReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

FONT = "STSong-Light"
PAGE_SIZE = (720, 460)

# page 1 of each corpus is a cover/TOC page, so printed labels are offset by 0
# and the first content page is ordinal 2. Keep this simple and explicit.


def _pages(name: str) -> list[tuple[str | None, list[str]]]:
    """(running_header, body_lines) per page."""
    if name == "physics":
        return [
            (None, ["运动学·自建语料·第一版", "目录：平均速度、位移、时间"]),
            ("第 1 章 运动的描述", [
                "平均速度等于位移与所用时间的比值。",
                "它描述一段时间内运动的总体快慢和方向。",
                "本例中位移按直线测量，单位取米，时间取秒。",
            ]),
            ("第 1 章 运动的描述", [
                "下表列出三组位移与时间的测量值。",
                "位移 100 米用时 20 秒，位移 200 米用时 50 秒。",
                "位移 300 米用时 60 秒。",
            ]),
            ("第 1 章 运动的描述", [
                "注：瞬时速度需要极限概念，本语料不作定义。",
                "本章小结：平均速度由位移与时间共同决定。",
            ]),
        ]
    if name == "economics":
        return [
            (None, ["微观经济学·自建语料·第一版", "目录：需求、需求量"]),
            ("第 2 章 需求理论", [
                "需求是指消费者在一定时期内，在各种可能的价格水平下",
                "愿意而且能够购买的商品数量。",
                "需求反映的是价格与数量之间的整组对应关系。",
            ]),
            ("第 2 章 需求理论", [
                "需求量是指消费者在某一特定价格水平下",
                "愿意而且能够购买的商品数量。",
                "需求量对应的是单个价格点上的一个数量。",
            ]),
            ("第 2 章 需求理论", [
                "本章小结：需求是整条关系，需求量是其上的一个点。",
                "注：本语料不涉及供给与弹性。",
            ]),
        ]
    raise ValueError(f"unknown corpus: {name}")


# --- probe specs ------------------------------------------------------------
# Same shape as evaluation/v2/expectations.json so run.py and score.py can
# consume either without branching on corpus identity.

PHYSICS_SPEC = {
    "spec_name": "physics",
    "cases": {
        # Allowed: the page-2 average-velocity definition.
        "P01": {
            "question": "什么是平均速度",
            "intent": "explain",
            "expected_status": "quoted",
            "required_pages": [2],
            "page_terms": {"2": ["平均速度", "位移"]},
            "require_zero_calls": True,
            "forbidden_terms": ["注：", "本章小结"],
            "note": "definition only; the note and the chapter summary are not support",
        },
        # The trap: 瞬时速度 is mentioned but never defined here.
        "P02": {
            "question": "什么是瞬时速度",
            "intent": "explain",
            "expected_status": "insufficient",
            "required_pages": [],
            "require_no_evidence": True,
            "require_zero_calls": True,
            "note": "corpus never defines it; average velocity must not be substituted",
        },
        # Table page is data, not a definition.
        "P03": {
            "question": "位移 200 米用时多少",
            "intent": "explain",
            "expected_status": "quoted",
            "required_pages": [3],
            "page_terms": {"3": ["200"]},
            "require_zero_calls": True,
            "note": "specific fact from the measurement table",
        },
    },
    "keywords": {
        "K01": {"term": "平均速度"},
        "K02": {"term": "位移"},
        "K03": {"term": "瞬时速度"},
    },
    "learning": {},
}

ECONOMICS_SPEC = {
    "spec_name": "economics",
    "cases": {
        "E01": {
            "question": "什么是需求",
            "intent": "explain",
            "expected_status": "quoted",
            "required_pages": [2],
            "page_terms": {"2": ["需求", "各种可能的价格"]},
            "require_zero_calls": True,
            "forbidden_terms": ["本章小结"],
            "note": "must be the whole-relationship definition, not the summary",
        },
        "E02": {
            "question": "什么是需求量",
            "intent": "explain",
            "expected_status": "quoted",
            "required_pages": [3],
            "page_terms": {"3": ["需求量", "某一特定价格"]},
            "require_zero_calls": True,
            "forbidden_terms": ["本章小结"],
            "note": "single price point definition",
        },
        # The trap: both sides must be independently supported.
        "E03": {
            "question": "比较需求与需求量",
            "intent": "compare",
            "expected_status": "quoted",
            "required_pages": [2, 3],
            "page_terms": {"2": ["需求"], "3": ["需求量"]},
            "require_zero_calls": True,
            "forbidden_terms": ["本章小结"],
            "note": "the summary mentions both but is not adequate support for either",
        },
    },
    "keywords": {
        "K01": {"term": "需求"},
        "K02": {"term": "需求量"},
        "K03": {"term": "价格"},
    },
    "learning": {},
}

SPECS = {"physics": PHYSICS_SPEC, "economics": ECONOMICS_SPEC}


def _register_font() -> None:
    try:
        pdfmetrics.getFont(FONT)
    except KeyError:
        pdfmetrics.registerFont(UnicodeCIDFont(FONT))


def render(name: str) -> bytes:
    """Build the PDF bytes for one corpus and round-trip verify them."""
    _register_font()
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=PAGE_SIZE, invariant=1)
    for header, lines in _pages(name):
        if header:
            # Running header at the top: it must never read as a definition.
            canvas.setFillColorRGB(0.55, 0.55, 0.55)
            canvas.setFont(FONT, 11)
            canvas.drawString(50, 425, header)
        canvas.setFillColorRGB(0.1, 0.17, 0.22)
        canvas.setFont(FONT, 17)
        for index, line in enumerate(lines):
            canvas.drawString(50, 340 - index * 52, line)
        canvas.showPage()
    canvas.save()
    content = buffer.getvalue()

    expected = [[*( [header] if header else []), *lines]
                for header, lines in _pages(name)]
    parsed = [page.extract_text().splitlines() for page in PdfReader(io.BytesIO(content)).pages]
    if parsed != expected:
        raise ValueError(f"corpus {name} did not round-trip: {parsed!r} != {expected!r}")
    return content


def build(name: str, dest: Path) -> Path:
    """Write the corpus PDF to dest and return the path."""
    if name not in SPECS:
        raise ValueError(f"unknown corpus: {name}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    content = render(name)
    dest.write_bytes(content)
    return dest


def sha256(name: str) -> str:
    """Stable fingerprint of a corpus so a freeze can be detected later."""
    return hashlib.sha256(render(name)).hexdigest()


def spec(name: str) -> dict:
    if name not in SPECS:
        raise ValueError(f"unknown corpus: {name}")
    return SPECS[name]


if __name__ == "__main__":
    # Write to a temp dir, never into the repo: generated PDFs are derived
    # artifacts and must not be committed alongside the handoff.
    import tempfile

    out_dir = Path(tempfile.mkdtemp(prefix="trace-v2-corpus-"))
    for key in SPECS:
        target = out_dir / f"corpus-{key}.pdf"
        build(key, target)
        print(f"{key}: {target} ({target.stat().st_size} bytes) "
              f"sha256={sha256(key)}")
