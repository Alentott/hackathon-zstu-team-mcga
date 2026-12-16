"""Only server-generated storage keys can designate files in the data root."""

import re
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4


_pending: ContextVar[ExitStack | None] = ContextVar("pending_pdfs", default=None)


@contextmanager
def pending_pdfs():
    """Keep request-local cleanup callbacks until SQLite commits, including in sync endpoints."""
    with ExitStack() as stack:
        token = _pending.set(stack)
        try:
            yield stack
        finally:
            _pending.reset(token)


def file_path(data_dir: Path, storage_key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}\.pdf", storage_key):
        raise ValueError("Invalid source key")
    path = data_dir.resolve() / storage_key
    if path.is_symlink():
        raise ValueError("Invalid source path")
    return path


@contextmanager
def store_pdf(data_dir: Path, content: bytes):
    data_dir.mkdir(parents=True, exist_ok=True)
    key = f"{uuid4().hex}.pdf"
    path = file_path(data_dir, key)
    stream = path.open("xb")
    try:
        if (stack := _pending.get()) is not None:
            stack.callback(path.unlink, missing_ok=True)
        with stream:
            stream.write(content)
        yield key
    except BaseException:
        path.unlink(missing_ok=True)
        raise
