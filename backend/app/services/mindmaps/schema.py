"""Frozen mind map snapshot types and structural validation."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.errors import ApiError

Kind = Literal["group", "concept", "condition", "example", "exercise", "supplement"]
Status = Literal["structural", "pending", "verified", "conflict", "supplement"]
Mode = Literal["strict", "tutor"]
FACT_KINDS = {"concept", "condition", "example", "exercise"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Ref(Strict):
    source_id: str = Field(min_length=1, max_length=128)
    version: int = Field(ge=1)
    ordinal: int = Field(ge=1)
    span_id: str = Field(min_length=1, max_length=128)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=500)


class Node(Strict):
    id: str = Field(min_length=1, max_length=64)
    parent_id: str | None
    kind: Kind
    title: str = Field(min_length=1, max_length=36)
    summary: str = Field(max_length=320)
    status: Status
    refs: list[Ref] = Field(max_length=4)


class Link(Strict):
    source: str
    target: str
    kind: Literal["prerequisite", "contrast", "cause"]
    evidence_ids: list[str] = Field(default_factory=list, max_length=4)
    status: Status = "pending"


class Coverage(Strict):
    selected: int = Field(ge=0)
    processed: int = Field(ge=0)
    filtered: int = Field(ge=0)
    pending: int = Field(ge=0)


class Snapshot(Strict):
    schema_version: Literal[1]
    mode: Mode
    revision: int = Field(ge=1)
    root_id: str
    nodes: list[Node] = Field(min_length=1, max_length=48)
    links: list[Link] = Field(default_factory=list, max_length=24)
    coverage: Coverage


def _fail(message: str) -> None:
    raise ApiError(422, "INVALID_SNAPSHOT", message)


def validate_snapshot(payload: dict) -> dict:
    try:
        tree = Snapshot.model_validate(payload)
    except ValidationError as exc:
        raise ApiError(422, "INVALID_SNAPSHOT", "导图结构不符合约定") from exc
    nodes = {node.id: node for node in tree.nodes}
    if len(nodes) != len(tree.nodes):
        _fail("节点编号重复")
    roots = [node for node in tree.nodes if node.parent_id is None]
    if len(roots) != 1 or roots[0].id != tree.root_id:
        _fail("必须有唯一根节点")
    for node in tree.nodes:
        if node.kind == "group":
            if node.summary or node.refs or node.status != "structural":
                _fail("分组节点不能写入事实")
        elif node.kind == "supplement":
            if tree.mode != "tutor" or node.refs or node.status != "supplement":
                _fail("辅导补充节点无效")
        else:
            if not 1 <= len(node.refs) <= 4:
                _fail("事实节点需要 1 到 4 条引用")
            if node.status == "structural":
                _fail("事实节点不能标为结构")
            if node.status == "verified" and not node.refs:
                _fail("已核节点必须有引用")
        if node.status == "verified" and node.kind == "supplement":
            _fail("辅导内容不能标为已核原文")
        seen = set()
        current = node.id
        depth = 0
        while current:
            if current in seen or current not in nodes:
                _fail("导图存在循环或断开的节点")
            seen.add(current)
            depth += 1
            if depth > 5:
                _fail("导图超过 5 层")
            current = nodes[current].parent_id
        if tree.root_id not in seen:
            _fail("存在无法到达根节点的节点")
        for ref in node.refs:
            if ref.end <= ref.start:
                _fail("引用区间无效")
    ids = set(nodes)
    for link in tree.links:
        if link.source not in ids or link.target not in ids:
            _fail("关系指向了不存在的节点")
    return tree.model_dump()
