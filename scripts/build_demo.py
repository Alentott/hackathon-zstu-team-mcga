"""Regenerate the three approved PDFs with backend/.venv/bin/python scripts/build_demo.py."""

import hashlib
import io
import json
from pathlib import Path

from pypdf import PdfReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

OUT = Path(__file__).resolve().parents[1] / "backend" / "fixtures" / "demo"
FONT = "STSong-Light"  # Standard PDF CJK CID font; no external font files distributed.
MATERIALS = {
    "T": ("textbook", "教材.pdf", [None, None, "1", "2"], [
        ["数据结构·样课·第一版"],
        ["目录：栈、队列"],
        ["栈遵循后进先出。", "入栈和出栈都在栈顶进行。", "读取栈顶只返回栈顶元素，不移除它。",
         "对空栈执行出栈，本例返回错误。"],
        ["普通队列遵循先进先出。", "元素从队尾入队，从队首出队。", "读取队首不移除元素。",
         "本例从空结构开始，容量足够，除非题目另有说明。"],
    ]),
    "S": ("slides", "课件.pdf", [None] * 4, [
        ["掌握栈和普通队列的出入顺序。", "了解读取操作。", "本节不要求掌握双端队列。"],
        ["以下为两份未标明先后顺序的模拟复习通知，均针对本次期末，尚待教师澄清。"],
        ["通知甲：循环队列纳入考试范围。", "链栈不考。", "队列证明题为选做。", "栈的应用只需了解。"],
        ["通知乙：循环队列不考。", "链栈纳入考试范围。", "队列证明题为必做。", "栈的应用要求掌握。"],
    ]),
    "W": ("exercise", "作业.pdf", [None] * 2, [
        ["练习一：空栈依次压入 2、5、8，弹出一个，返回什么？",
         "练习二：普通空队列依次加入 2、5、8，移出一个，返回什么？"],
        ["练习三：空栈先压入 4、7，弹出一次，再压入 9，读取栈顶。",
         "练习四：普通空队列先加入 4、7，出队一次，再加入 9，读取队首。"],
    ]),
}


def build(key, pages):
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(720, 460), invariant=1)
    canvas.setTitle(MATERIALS[key][1])
    if key == "T":
        canvas.addPageLabel(0, style="roman_lower")
        canvas.addPageLabel(2, style="arabic", start=1)
    for page in pages:
        canvas.setFillColorRGB(0.12, 0.45, 0.4)
        canvas.rect(50, 390, 50, 5, fill=1, stroke=0)
        canvas.setFillColorRGB(0.1, 0.17, 0.22)
        canvas.setFont(FONT, 17)
        for i, sentence in enumerate(page):
            canvas.drawString(50, 340 - i * 52, sentence)
        canvas.showPage()
    canvas.save()
    content = buffer.getvalue()
    parsed = [page.extract_text().splitlines() for page in PdfReader(buffer).pages]
    if parsed != pages:
        raise ValueError(f"{key} did not round-trip: {parsed!r}")
    (OUT / f"{key}.pdf").write_bytes(content)
    return hashlib.sha256(content).hexdigest()


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    pdfmetrics.registerFont(UnicodeCIDFont(FONT))
    manifest = {
        key: {"role": role, "name": name, "labels": labels,
              "pages": pages, "sha256": build(key, pages)}
        for key, (role, name, labels, pages) in MATERIALS.items()
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
