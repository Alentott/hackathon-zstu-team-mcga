"""Load only the reviewed PDF manifest. Every course gets its own IDs and files."""

import hashlib
import json
import sqlite3
from contextlib import ExitStack
from pathlib import Path

from app.repositories.files import store_pdf
from app.services.alignment import confirm
from app.services.ingest import insert_source
from app.services.pdf_extract import extract_pdf

ASSETS = Path(__file__).resolve().parents[2] / "fixtures" / "demo"

# (source key, one-based page, one-based sentence); exact quotes are in the
# reviewed manifest and must resolve uniquely within the given source.
STATIONS = [
    ("栈弹出", ["栈", "出栈"], "required", [("T", 3, 1), ("S", 1, 1), ("W", 1, 1)]),
    ("队列移出", ["普通队列", "出队"], "required", [("T", 4, 1), ("S", 1, 1), ("W", 1, 2)]),
    ("读取与移除", ["读取操作"], "understand",
     [("T", 3, 3), ("T", 4, 3), ("S", 1, 2), ("W", 2, 1), ("W", 2, 2)]),
]


def read_demo(assets: Path, key: str):
    meta = json.loads((assets / "manifest.json").read_text(encoding="utf-8"))[key]
    content = (assets / f"{key}.pdf").read_bytes()
    if hashlib.sha256(content).hexdigest() != meta["sha256"]:
        raise ValueError(f"样课 {key} 校验失败")
    pages = extract_pdf(content)
    if [page.splitlines() for page in pages] != meta["pages"]:
        raise ValueError(f"样课 {key} 提取结果不匹配")
    return content, pages, meta


def _map_spans(db, sid, meta):
    matches = {}
    for row in db.execute(
        """SELECT sp.id,sp.start,sp.end,p.text,p.ordinal FROM spans sp
           JOIN pages p ON p.id=sp.page_id WHERE p.source_id=?""", (sid,),
    ):
        quote = row["text"][row["start"]:row["end"]]
        if quote in matches:
            raise ValueError("样课引文存在多个匹配")
        matches[quote] = (row["ordinal"], row["id"])
    mapping = {}
    for ordinal, page in enumerate(meta["pages"], 1):
        for index, quote in enumerate(page, 1):
            if quote not in matches or matches[quote][0] != ordinal:
                raise ValueError("样课引文缺失或页序错误")
            mapping[ordinal, index] = matches[quote][1]
    return mapping


def seed_demo(db: sqlite3.Connection, cid: str, data_dir: Path) -> None:
    from app.services.questions import seed_questions

    with ExitStack() as batch:
        spans = {}
        for key in ("T", "S", "W"):
            content, pages, meta = read_demo(ASSETS, key)
            storage = batch.enter_context(store_pdf(data_dir, content))
            sid = insert_source(db, cid, meta["role"], meta["name"], "pdf",
                                meta["sha256"], 1, storage, pages, meta["labels"])
            spans[key] = _map_spans(db, sid, meta)
        for title, aliases, tag, refs in STATIONS:
            links = [
                {"span_id": spans[key][page, index],
                 "kind": {"T": "definition", "S": "scope", "W": "practice"}[key],
                 "scope_tag": tag if key == "S" else None}
                for key, page, index in refs
            ]
            confirm(db, cid, title, aliases, links)
        seed_questions(db, cid)
