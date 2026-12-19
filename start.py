"""TraceReview installer and local launcher. Python 3.11 standard library only."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
VERSION = (ROOT / "VERSION").read_text().strip()
V2 = VERSION.startswith("2.")
SERIES = "v2-beta" if V2 else "v1"
DEFAULT_PORT = 8022 if V2 else 8021


def run():
    args = argparse.ArgumentParser(description="TraceReview " + VERSION)
    args.add_argument("--port", type=int, default=DEFAULT_PORT)
    args.add_argument("--no-browser", action="store_true")
    args.add_argument("--install-only", action="store_true")
    args.add_argument("--repair", action="store_true")
    opt = args.parse_args()
    if sys.version_info[:2] != (3, 11):
        args.error("请使用 Python 3.11 运行。")
    if not 1024 <= opt.port <= 65535:
        args.error("端口范围为 1024 到 65535。")
    if sys.platform == "win32":
        args.error("请在 WSL2 Ubuntu 中运行，原生 Windows 暂不支持 PDF 处理。")
    if not opt.install_only:
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", opt.port))
            except OSError:
                args.error(f"端口 {opt.port} 不可用，请指定 --port 8030 或其他空闲端口。")
    backend = ROOT / "backend"
    data = Path(os.environ.get("DATA_DIR") or Path.home()/".local/share/TraceReview"/SERIES).expanduser().resolve()
    env = dict(os.environ, APP_MODE="local", RETRIEVAL_ENGINE="v2" if V2 else "legacy",
               TRACEREVIEW_SERIES=SERIES, DATA_DIR=str(data), PYTHONNOUSERSITE="1")
    url = f"http://127.0.0.1:{opt.port}"
    env["ALLOWED_ORIGINS"] = url
    frontend = ROOT/"frontend"
    if not (frontend/"dist/index.html").is_file():
        if not shutil.which("npm"):
            args.error("源码版需要 Node.js 24。也可下载 Releases 里的 Local.zip 免前端构建包。")
        subprocess.run(["npm", "ci"], cwd=frontend, env=env, check=True)
        subprocess.run(["npm", "run", "build"], cwd=frontend, env=env, check=True)
    runtime = ROOT / ".runtime"
    python = runtime / "bin/python"
    req = backend / "requirements.txt"
    stamp = runtime / ".installed"
    digest = hashlib.sha256(req.read_bytes()).hexdigest()
    if not python.exists():
        print("创建独立 Python 环境…", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(runtime)], check=True)
    if opt.repair or not stamp.exists() or stamp.read_text() != digest:
        print("安装锁定依赖，首次需要联网…", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                        "-r", str(req)], check=True, env=env)
        stamp.write_text(digest)
    if opt.install_only:
        print("安装完成", VERSION)
        return
    data.mkdir(parents=True, exist_ok=True)
    print(f"TraceReview {VERSION}   {url}\n数据目录 {data}\n按 Ctrl+C 停止。", flush=True)

    def browse():
        for _ in range(60):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(url+"/api/v1/health", timeout=1) as res:
                    if VERSION.encode() in res.read():
                        webbrowser.open(url)
                        return
            except OSError:
                continue

    if not opt.no_browser:
        threading.Thread(target=browse, daemon=True).start()
    subprocess.run([str(python), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                    "--port", str(opt.port), "--no-access-log"], check=True, cwd=backend, env=env)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"启动失败，请查看上方错误。{error}")
