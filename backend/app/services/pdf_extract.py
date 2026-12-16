"""A one-shot interpreter contains pypdf's memory, CPU and parser failures."""

import io
import json
import subprocess
import sys
from pathlib import Path

MAX_BYTES = 10 * 1024**2
MAX_PAGES = 100
MAX_CHARS = 2_000_000
MAX_MEMORY = 512 * 1024**2


def _worker():
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (5, 6))
    if sys.platform == "darwin":
        # macOS maps a large shared cache and rejects a 512 MiB AS cap.
        # Its ru_maxrss is in bytes. The watchdog is best effort, local only.
        import os
        import threading
        import time

        def watch_rss():
            while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < MAX_MEMORY:
                time.sleep(0.025)
            os._exit(1)

        threading.Thread(target=watch_rss, daemon=True).start()
    else:
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(sys.stdin.buffer.read(MAX_BYTES + 1)))
    if reader.is_encrypted:
        return "encrypted"
    if len(reader.pages) > MAX_PAGES:
        return "limit"
    pages = []
    total = 0
    for page in reader.pages:
        text = page.extract_text() or ""
        total += len(text)
        if total > MAX_CHARS:
            return "limit"
        pages.append(text)
    return pages


def extract_pdf(content: bytes) -> list[str]:
    from app.errors import ApiError

    if len(content) > MAX_BYTES:
        raise ApiError(413, "SOURCE_TOO_LARGE", "文件不能超过 10 MiB")
    if not content:
        raise ApiError(422, "SOURCE_UNREADABLE", "文件为空")
    if not content.startswith(b"%PDF-"):
        raise ApiError(415, "UNSUPPORTED_MEDIA", "请上传 PDF 文件")
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve())],
            input=content, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=10, check=True,
        )
        result = json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        raise ApiError(422, "SOURCE_TIMEOUT", "PDF 解析超时，请拆分文件") from None
    except (subprocess.CalledProcessError, ValueError):
        raise ApiError(422, "SOURCE_UNREADABLE", "PDF 已损坏或解析超出资源限制") from None
    if result == "encrypted":
        raise ApiError(422, "SOURCE_ENCRYPTED", "不支持加密 PDF")
    if result == "limit":
        raise ApiError(413, "SOURCE_TOO_LARGE", "PDF 超过 100 页或文字总量过大")
    if not any(p.strip() for p in result):
        raise ApiError(422, "SOURCE_UNREADABLE", "没有可提取文字，请转换为文本 PDF")
    return result


if __name__ == "__main__":
    print(json.dumps(_worker()))
