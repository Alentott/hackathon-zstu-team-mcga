"""Single local worker. Never auto-sends after restart."""
import logging
from threading import Event, Thread

from app.services.mindmaps.jobs import process_queued

_log = logging.getLogger(__name__)


class MapWorker:
    def __init__(self, app):
        self.app = app
        self.stop = Event()
        self.thread = Thread(target=self.loop, name="mindmap-worker", daemon=True)

    def start(self):
        if not self.thread.is_alive():
            self.thread.start()

    def loop(self):
        while not self.stop.wait(0.15):
            try:
                process_queued(self.app)
            except Exception:
                _log.exception("mindmap worker failed")

    def close(self):
        self.stop.set()
