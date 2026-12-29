"""Timestamped Yahoo Finance BOATS snapshots. Never treat samples as OHLCV bars."""
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.request

import market


BENCHMARKS = ("SOXX", "SMH", "QQQ")
SOURCE = "Yahoo Finance · BOATS"
MAX_AGE = 120
# Seconds between readings. Each one is a whole quote page, so poll slowly, and more so
# while no page is open or Yahoo lists no overnight trade for the symbol.
FOCUS, SECTOR, OTHERS, IDLE, EMPTY = 20, 30, 60, 300, 600
SCRIPT = re.compile(r'<script\b[^>]*\bdata-sveltekit-fetched\b[^>]*>(.*?)</script>', re.S)


def number(obj, key):
    value = obj.get(key)
    if isinstance(value, dict):
        value = value.get("raw")
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("Missing or invalid "+key)
    return value


def parse(page, name, clock, now):
    """Use only the requested security's price block, never related quotes on the page."""
    if clock["phase"] != "night":
        return None
    for match in SCRIPT.finditer(page):
        if "quoteSummary" not in match[1]:
            continue
        envelope = json.loads(match[1])
        if envelope.get("status") != 200:
            continue
        summary = json.loads(envelope["body"]).get("quoteSummary")
        if not summary or not summary.get("result"):
            continue
        item = summary["result"][0].get("price", {})
        if item.get("symbol") != name:
            continue
        if (item.get("marketState") != "OVERNIGHT" or item.get("currency") != "USD"
                or item.get("quoteType") not in ("EQUITY", "ETF")
                or item.get("overnightMarketSource") != "BOATS Real Time Price"):
            return None
        stamp = int(number(item, "overnightMarketTime"))
        if not clock["latestNight"] <= stamp < clock["boundary"] or stamp > now+30:
            return None
        stamp = min(stamp, now)  # this computer's clock may run a little behind
        regular = int(number(item, "regularMarketTime"))
        if not clock["close"]-120 <= regular <= clock["close"]+900:
            return None
        price, ref = number(item, "overnightMarketPrice"), number(item, "regularMarketPrice")
        return dict(symbol=name, price=price, ref=ref, asOf=stamp, source=SOURCE, sampled=True,
                    day=market.phase_day(clock, "night"), phase="night", change=round(100*(price/ref-1), 3))
    raise ValueError("Quote page missing symbol summary")


def fetch(name, clock):
    if market.symbols([name]) != [name]:
        raise ValueError("Invalid quote symbol")
    req = urllib.request.Request("https://finance.yahoo.com/quote/"+name+"/", headers={
        "Accept": "text/html", "Accept-Encoding": "gzip",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Kantu/1.0"})
    with urllib.request.urlopen(req, timeout=6) as response:
        if response.headers.get("Content-Encoding") == "gzip":
            with gzip.GzipFile(fileobj=response) as body:
                raw = body.read(3_000_000)
        else:
            raw = response.read(3_000_000)
    return parse(raw.decode("utf-8"), name, clock, int(time.time()))


def movement(points, minutes):
    """Closest earlier sample to the requested horizon, at most 40% older than asked."""
    end, last = points[-1]
    target = end-minutes*60
    for stamp, price in reversed(points):
        if stamp <= target:
            if target-stamp <= minutes*24:
                return round(100*(last/price-1), 3)
            break
    return None


def sector(rows):
    """Compare two underlying ETF observations, independently of leveraged ETF signals.

    SOXL and SOXS follow the index behind SOXX and reset at the regular close, so three
    times its overnight move is an estimate for them. It is never shown as a trade.
    """
    a, b, q = (rows.get(k) for k in BENCHMARKS)
    if not a or not b or a["late"] or b["late"] or abs(a["asOf"]-b["asOf"]) > 60:
        return None
    changes = [a["change"], b["change"]]
    mean = sum(changes)/2
    state = "up" if min(changes) > 0 else "down" if max(changes) < 0 else "mixed"
    relative = None
    if q and not q["late"] and max(abs(x["asOf"]-q["asOf"]) for x in (a,b)) <= 60:
        relative = round(mean-q["change"], 3)
    return dict(state=state, mean=round(mean, 3), relative=relative, asOf=min(a["asOf"], b["asOf"]),
                changes={k: rows[k]["change"] for k in BENCHMARKS if k in rows and not rows[k]["late"]},
                implied=dict(SOXL=round(3*a["change"], 3), SOXS=round(-3*a["change"], 3)))


def estimate(rows, now):
    """Where SOXL and SOXS stand, for which the source has no overnight trades: three times the move of SOXX, or of SMH when SOXX is older than ten minutes."""
    for name in ("SOXX", "SMH"):
        row = rows.get(name)
        if row and 0 <= now-row["asOf"] <= 600:
            return dict(by=name, asOf=row["asOf"], SOXL=round(3*row["change"], 3), SOXS=round(-3*row["change"], 3))
    return None


class NightQuotes:
    def __init__(self, path=None):
        self.path = path
        self.lock = threading.Lock()
        self.quotes = {}
        self.points = {}
        self.failed = set()
        self.empty = set()
        self.checked = {}
        self.pause = self.saved = 0
        self.load()

    def load(self):
        """Keep tonight's samples across a restart. Another night's are dropped by day."""
        try:
            kept = json.loads(self.path.read_bytes())
            points = {k: {int(t)//60: (int(t), float(p)) for t, p in rows} for k, rows in kept["points"].items()}
            quotes = {k: q for k, q in kept["quotes"].items()
                      if k in points and {"price", "ref", "change", "asOf", "day", "phase", "source"} <= q.keys()}
        except (AttributeError, OSError, ValueError, TypeError, KeyError):
            return  # no file yet, or an unreadable one
        self.points, self.quotes = points, quotes

    def save(self, now):
        if not self.path or now-self.saved < 60:
            return
        with self.lock:
            kept = dict(quotes=dict(self.quotes),
                        points={k: list(self.points[k].values()) for k in self.quotes})
        self.saved = now
        try:
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(kept, allow_nan=False, separators=(",", ":")), encoding="utf-8")
            temp.replace(self.path)
        except OSError:
            logging.exception("Saving overnight samples")

    def record(self, name, row, now, failed=False):
        with self.lock:
            self.checked[name] = now
            if failed:
                self.failed.add(name)
                return
            self.failed.discard(name)
            self.empty.discard(name)
            if not row:
                self.empty.add(name)
                self.quotes.pop(name, None)
                return
            old = self.quotes.get(name)
            if old and old["asOf"] > row["asOf"]:
                self.failed.add(name)
                return
            if not old or old["day"] != row["day"]:
                self.points[name] = {}
            self.quotes[name] = row
            # Keep the last observed price per minute. Missing minutes remain empty.
            self.points[name][row["asOf"]//60] = (row["asOf"], row["price"])

    def last(self, name, clock):
        """The newest trade of the night before the coming session, however old, also during the pre-market."""
        with self.lock:
            q = self.quotes.get(name)
        return q if q and q["day"] == market.phase_day(clock, "night") else None

    def snapshot(self, names, selected, clock, now):
        if clock["phase"] != "night":
            return None
        day = market.phase_day(clock, "night")
        keys = set(names).union(BENCHMARKS)
        with self.lock:
            rows = {}
            for name in keys:
                q = self.quotes.get(name)
                if not q or q["day"] != day:
                    continue
                rows[name] = dict(q, late=name in self.failed or not 0 <= now-q["asOf"] <= MAX_AGE)
            points = list(self.points[selected].values()) if selected in rows else []
            state = ("ok" if selected in rows else "paused" if self.pause > now else "failed" if selected in self.failed
                     else "empty" if selected in self.empty else "waiting")
        detail = None
        if points:
            points.sort()
            prices = [p for _,p in points]
            detail = dict(rows[selected], points=points, high=max(prices), low=min(prices),
                          m5=movement(points, 5), m30=movement(points, 30))
        return dict(rows=rows, detail=detail, sector=sector(rows), estimate=estimate(rows, now), state=state)

    def read(self, name, clock):
        if self.pause > time.time():
            return
        try:
            row = fetch(name, clock)
        except Exception as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code in (403, 429):
                with self.lock:
                    self.pause = time.time()+600
            logging.warning("Night quote %s: %s", name, type(exc).__name__)
            self.record(name, None, time.time(), failed=True)
        else:
            self.record(name, row, time.time())

    def due(self, names, focused, now):
        """Focused symbol first, then the sector. Idle pages only collect samples."""
        def interval(name):
            if name in self.empty:
                return EMPTY  # Yahoo lists no overnight trade, as for SOXL and SOXS
            if not focused:
                return IDLE
            if name in self.failed:
                return OTHERS
            return FOCUS if name in focused else SECTOR if name in BENCHMARKS else OTHERS
        with self.lock:
            waiting = [k for k in set(names).union(BENCHMARKS) if self.checked.get(k, 0)+interval(k) <= now]
        return sorted(waiting, key=lambda k: (k not in focused, k not in BENCHMARKS, k))

    def run(self, watch):
        """Share a bounded poller across pages. Never download the entire screen as HTML."""
        while True:
            now = time.time()
            clock = market.market_clock(now)
            if clock["phase"] != "night" or self.pause > now:
                time.sleep(10)
                continue
            with watch.lock:
                names = watch.names.copy()
            waiting = self.due(names, watch.updates.focused(), now)
            if not waiting:
                time.sleep(1)
                continue
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda name: self.read(name, clock), waiting))
            self.save(time.time())
            watch.updates.publish("board")
