"""Deterministic simulator for the reviewed exercise bank."""


def simulate(kind: str, operations: list[dict]) -> list[dict]:
    if kind not in ("stack", "queue") or not isinstance(operations, list) or not 1 <= len(operations) <= 30:
        raise ValueError("结构或操作数无效")
    put, remove, read, index = (
        ("push", "pop", "peek", -1) if kind == "stack" else ("enqueue", "dequeue", "front", 0)
    )
    values: list[int] = []
    steps = []
    for operation in operations:
        if not isinstance(operation, dict):
            raise ValueError("必须使用结构化操作")
        op = operation.get("op")
        before = values.copy()
        returned = None
        if op == put and operation.keys() == {"op", "value"} and type(operation["value"]) is int:
            values.append(operation["value"])
        elif op in (remove, read) and operation.keys() == {"op"} and values:
            returned = values.pop(index) if op == remove else values[index]
        else:
            raise ValueError("操作无效或结构为空")
        steps.append({**operation, "before": before, "after": values.copy(), "returned": returned})
    return steps
