import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn

from app.main import create_app
from app.settings import Settings


def serve():
    with TemporaryDirectory(prefix="trace-e2e-") as data, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        settings = Settings(app_mode="test", data_dir=Path(data), allowed_origins=(origin,),
                            generation_enabled=False)
        server = uvicorn.Server(uvicorn.Config(create_app(settings), log_level="warning"))

        def watch():
            sys.stdin.read()
            server.should_exit = True

        Thread(target=watch, daemon=True).start()
        sock.listen()
        print(origin, flush=True)
        server.run(sockets=[sock])


if __name__ == "__main__":
    serve()
