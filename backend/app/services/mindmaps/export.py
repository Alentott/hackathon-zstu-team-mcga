"""Export a snapshot without secrets, absolute paths or full source text."""
import json
import re

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_filename(title: str, suffix: str) -> str:
    name = _UNSAFE.sub("_", title).strip(" .") or "mindmap"
    if name.upper() in _RESERVED:
        name = f"_{name}"
    return f"{name[:60]}.{suffix}"


def export_json(snapshot: dict, include_quotes: bool = False) -> str:
    payload = json.loads(json.dumps(snapshot))
    if not include_quotes:
        for node in payload.get("nodes", []):
            for ref in node.get("refs", []):
                ref.pop("quote", None)
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def export_markdown(snapshot: dict, title: str) -> str:
    nodes = {node["id"]: node for node in snapshot["nodes"]}
    children = {}
    for node in snapshot["nodes"]:
        children.setdefault(node["parent_id"], []).append(node)
    lines = [f"# {_escape(title)}", "", f"模式：{snapshot['mode']} · 版本 {snapshot['revision']}", ""]

    def walk(node, depth):
        mark = {"verified": "原文", "pending": "待核", "conflict": "冲突",
                "supplement": "AI 补充", "structural": "分组"}[node["status"]]
        lines.append(f"{'  ' * depth}- {_escape(node['title'])} （{mark}）")
        if node["summary"]:
            lines.append(f"{'  ' * (depth + 1)}{_escape(node['summary'])}")
        for child in children.get(node["id"], []):
            walk(child, depth + 1)

    walk(nodes[snapshot["root_id"]], 0)
    return "\n".join(lines) + "\n"


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace("*", "\\*").replace("_", "\\_")
            .replace("[", "\\[").replace("]", "\\]").replace("<", "&lt;").replace(">", "&gt;"))
