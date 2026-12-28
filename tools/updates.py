"""Coalesced change notifications shared by the local and private listeners."""
from contextlib import contextmanager
import threading


class Updates:
    """Track the latest revision per topic. Slow readers never build up a queue."""
    def __init__(self):
        self.condition = threading.Condition()
        self.revision = 0
        self.topics = {}
        self.clients = 0

    def publish(self, *names):
        with self.condition:
            self.revision += 1
            for name in names:
                self.topics[name] = self.revision
            self.condition.notify_all()

    @contextmanager
    def subscribe(self):
        with self.condition:
            self.clients += 1
            cursor = self.revision
            self.condition.notify_all()
        try:
            yield cursor
        finally:
            with self.condition:
                self.clients -= 1
                self.condition.notify_all()

    def viewing(self, timeout=0):
        with self.condition:
            return self.condition.wait_for(lambda: self.clients > 0, timeout)

    def after(self, cursor, timeout=12):
        with self.condition:
            self.condition.wait_for(lambda: self.revision > cursor, timeout)
            return self.revision, [k for k, n in self.topics.items() if n > cursor]
