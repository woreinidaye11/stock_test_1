"""Coalesced change notifications shared by the local and private listeners."""
from contextlib import contextmanager
from collections import Counter
import threading


class Updates:
    """Track the latest revision per topic. Slow readers never build up a queue."""
    def __init__(self):
        self.condition = threading.Condition()
        self.revision = 0
        self.topics = {}
        self.clients = 0
        self.symbols = Counter()
        self.korea_clients = 0

    def publish(self, *names):
        with self.condition:
            self.revision += 1
            for name in names:
                self.topics[name] = self.revision
            self.condition.notify_all()

    @contextmanager
    def subscribe(self, symbol="", korea=True):
        with self.condition:
            self.clients += 1
            self.korea_clients += int(korea)
            self.symbols[symbol] += 1
            cursor = self.revision
            self.condition.notify_all()
        try:
            yield cursor
        finally:
            with self.condition:
                self.clients -= 1
                self.korea_clients -= int(korea)
                self.symbols[symbol] -= 1
                if not self.symbols[symbol]:
                    del self.symbols[symbol]
                self.condition.notify_all()

    def focused(self):
        with self.condition:
            return set(self.symbols)

    def viewing(self, timeout=0, korea=False):
        with self.condition:
            return self.condition.wait_for(lambda: (self.korea_clients if korea else self.clients) > 0, timeout)

    def after(self, cursor, timeout=12):
        with self.condition:
            self.condition.wait_for(lambda: self.revision > cursor, timeout)
            return self.revision, [k for k, n in self.topics.items() if n > cursor]
