"""Offline regression. The QA sheet never enters the app's data directory."""
import hashlib
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.main import create_app
from app.settings import Settings


def run():
    sheet = next((ROOT / "docs/fixtures").glob("*.md")).read_text(encoding="utf-8")
    cases = re.findall(r"^\|(\d{2})\|([^|]+)\|", sheet, re.MULTILINE)
    if len(cases) != 20:
        raise ValueError("Expected 20 regression questions")
    manifest = ROOT / "backend/fixtures/demo/manifest.json"
    fingerprint = hashlib.sha256(manifest.read_bytes()).hexdigest()
    with TemporaryDirectory(prefix="trace-regression-") as tmp:
        app = create_app(Settings(app_mode="test", data_dir=Path(tmp), generation_enabled=False))
        with TestClient(app, headers={"Origin": "http://testserver"}) as client:
            session = client.post("/api/v1/session").raise_for_status().json()
            client.headers["X-CSRF-Token"] = session["csrf_token"]

            def post(path, body):
                return client.post("/api/v1" + path, json=body,
                                   headers={"Idempotency-Key": uuid4().hex}).raise_for_status().json()

            demo = post("/courses", {"mode": "demo", "title": "本地回归"})
            path = "/courses/" + demo["id"]
            for case, question in cases:
                started = perf_counter()
                intent = "compare" if case == "11" else "scope" if int(case) >= 17 else "explain"
                result = post(path + "/ask", {"question": question, "intent": intent,
                              "revision": demo["revision"], "allow_remote": False})
                elapsed = round((perf_counter() - started) * 1000)
                evidence = result["evidence"]
                resolved = all(client.get("/api/v1" + path + "/evidence/" + item["id"])
                               .raise_for_status().json() == item for item in evidence)
                print(json.dumps({
                    "group": "local-regression", "case": case, "manifest": fingerprint,
                    "model": None, "latency_ms": elapsed, "status": result["status"],
                    "request_id": result["request_id"], "cache": result["cache"], **result["usage"],
                    "evidence_ids": [item["id"] for item in evidence],
                    "pages": [(item["role"], item["pdf_page"]) for item in evidence],
                    "resolved": resolved, "claims": len(result["claims"]), "human_verified": None,
                }, ensure_ascii=False))


if __name__ == "__main__":
    run()
