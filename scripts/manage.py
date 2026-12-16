"""Cross-platform development entry point. Run with Python 3.11."""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACK = ROOT / "backend"
FRONT = ROOT / "frontend"
PY = BACK / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def backend(*args):
    subprocess.run([PY, "-m", *args], cwd=BACK, check=True)


def npm(*args):
    subprocess.run([shutil.which("npm") or "npm", *args], cwd=FRONT, check=True)


def schema():
    sys.path.insert(0, str(BACK))
    from app.main import app

    target = ROOT / "contracts" / "openapi.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                      encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "schema", "export", "build", "test", "start", "dev"])
    action = parser.parse_args().action
    if action == "init":
        if sys.version_info[:2] != (3, 11):
            parser.error("Python 3.11 required")
        subprocess.run([sys.executable, "-m", "venv", BACK / ".venv"], check=True)
        backend("pip", "install", "-r", "requirements.txt")
        npm("ci")
    elif action == "export":
        schema()
    elif action == "schema":
        subprocess.run([PY, __file__, "export"], check=True)
        npm("run", "schema")
    elif action == "build":
        npm("run", "build")
    elif action == "test":
        backend("pytest", "-q")
        npm("run", "typecheck")
        npm("run", "test")
    elif action == "start":
        backend("uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--no-access-log")
    elif action == "dev":
        npm("run", "dev")


if __name__ == "__main__":
    main()
