"""Read public US news feeds. A headline can first enter research at seen, never at published."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email.utils import parsedate_to_datetime
import json
import logging
import math
import re
import sqlite3
import threading
import time
from urllib.parse import quote, urlsplit
import urllib.request
import xml.etree.ElementTree as ET

import conflict_news
import market
import setups
import weekend


POLL = 180
WINDOW = 48*3600
LIMIT = 1_500_000
SYMBOLS = ("SOXX", "SMH", "QQQ", "SOXL", "SOXS")
LEADERS = ("NVDA", "AMD", "MU")


def search(terms):
    return "https://news.google.com/rss/search?q="+quote("("+terms+") when:2d")+"&hl=en-US&gl=US&ceid=US:en"


# The same requests for everyone. No watchlist, positions, or trading signals go out.
FEEDS = (
    search('"AI chip" OR "chip export" OR Nvidia OR semiconductors OR Micron OR TSMC OR "AMD stock"'),
    search('"US strikes" OR "U.S. military" OR "Nasdaq futures" OR "Federal Reserve" OR "oil prices"'),
    search('Iran OR Hormuz OR "Middle East" OR "airstrikes"'),
    "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
)
SOURCES = {
    "reuters.com": "Reuters", "apnews.com": "AP", "bloomberg.com": "Bloomberg", "ft.com": "FT",
    "wsj.com": "WSJ", "bbc.com": "BBC", "bbc.co.uk": "BBC", "cnbc.com": "CNBC",
    "nbcnews.com": "NBC News", "npr.org": "NPR", "channelnewsasia.com": "CNA",
    "sec.gov": "SEC", "bis.gov": "BIS", "federalreserve.gov": "Federal Reserve",
}


def region(title):
    for name, pattern in (("Iran", r"\b(iran(ian)?s?|tehran|hormuz)\b"),
                          ("Cuba", r"\b(cubans?|cuba|havana)\b"),
                          ("Ukraine", r"\b(ukrain(e|ian)s?|kyiv)\b")):
        if re.search(pattern, title, re.I):
            return name
    return ""


def topic(title):
    """Group by subject, without inferring polarity, agreement, or truth from a headline."""
    t = title.lower()
    if re.search(r"\b(chips?|semiconductors?|nvidia|nvda|amd|micron|tsmc|broadcom|hynix|dram|megaspeed)\b", t):
        if re.search(r"\b(charg\w+|investigat\w+|prosecut\w+|smuggl\w+|illegal\w*|lawsuit|criminal|fraud)\b", t):
            return "legal"
        if re.search(r"\b(exports?|curbs?|bans?|rules?|bill|controls?|restrictions?|tariffs?|sanctions?)\b", t):
            return "policy"
        if re.search(r"\b(earnings|revenues?|profit\w*|forecasts?|guidance|outlook|results)\b", t):
            return "earnings"
        return "chips"
    if region(t) and re.search(r"\b(strikes?|struck|attacks?|war|retaliat\w*|conflict|drones?)\b", t):
        return "conflict"
    if re.search(r"\b(military|airstrikes?|missiles?|warship|ceasefire|invasion|bombing|air strikes?)\b", t) or (
            re.search(r"\b(strikes?|struck|attacks?|hit)\b", t) and re.search(r"\b(u\.s\.?|us|trump|drones?|naval)\b", t)):
        return "conflict"
    if re.search(r"\b(federal reserve|fed|inflation|cpi|payrolls|treasury yields?|interest rates?)\b", t):
        return "rates"
    if re.search(r"\b(nasdaq|stock futures|oil prices|crude oil|brent)\b", t):
        return "market"
    if conflict_news.identify(title):
        return "conflict"
    return None


def link_ok(link):
    return bool(re.fullmatch(r"https://(?:news\.google\.com/(?:rss/)?articles/|(?:www\.)?cnbc\.com/)[^\s\\]+", link))


def parse(data, now):
    if len(data) > LIMIT or b"<!DOCTYPE" in data.upper() or b"\x00" in data:
        raise ValueError("Unexpected news feed")
    root = ET.fromstring(data)
    if root.find("channel") is None:
        raise ValueError("Missing RSS channel")
    rows = []
    for item in root.findall("channel/item")[:150]:
        link = (item.findtext("link") or "").strip()
        if len(link) > 4096 or not link_ok(link):
            continue
        try:
            stamp = parsedate_to_datetime(item.findtext("pubDate") or "")
            if not stamp.tzinfo:
                continue
            published = int(stamp.timestamp())
            title = " ".join((item.findtext("title") or "").split())
            if urlsplit(link).hostname == "news.google.com":
                source = item.find("source")
                if source is None:
                    continue
                host = urlsplit(source.get("url", "")).hostname or ""
                publisher = SOURCES.get(host.removeprefix("www."))
                title = title.removesuffix(" - "+(source.text or ""))
            else:
                publisher = "CNBC"
        except (ValueError, TypeError, OverflowError, OSError):
            continue
        if not publisher or not now-WINDOW <= published <= now or not 5 <= len(title) <= 320:
            continue
        tag = topic(title)
        if tag:
            rows.append(dict(title=title, link=link, source=publisher, published=published, topic=tag))
    return rows


def fetch(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Kantu/1.0"})
        with urllib.request.urlopen(req, timeout=8) as response:
            data = response.read(LIMIT+1)
        return parse(data, int(time.time()))
    except Exception as exc:
        logging.warning("News feed %s: %s", urlsplit(url).hostname, type(exc).__name__)
        return None


def context(watch, screen):
    """Use only already received samples from this session. Don't synthesize leveraged quotes."""
    now = int(time.time())
    clock = market.market_clock(now)
    phase = clock["phase"]
    night = watch.nights.snapshot(SYMBOLS+LEADERS, "", clock, now) or {}
    prices = {}
    funds = []
    with watch.lock:
        # Outside overnight trading the sector ETFs may not be on the watchlist.
        # In that case show any available constituent quotes individually.
        for name in SYMBOLS+LEADERS:
            if name in LEADERS and ("SOXX" in prices or "SMH" in prices):
                continue
            row = watch.rows.get(name, {})
            candidates = [night.get("rows", {}).get(name)]
            if name not in watch.errors:
                if (name in setups.FUNDS and row.get("day") == clock["day"] and not clock["open"]
                        and row.get("asOf", 0) >= clock["close"]):
                    funds.append(dict(symbol=name, side=row.get("side"), confirmed=True))
                if phase == "regular" and row.get("day") == clock["day"]:
                    candidates.append(row)
                elif phase in ("night", "pre", "post") and not row.get("extraError"):
                    candidates.append(market.current_extra(row, clock))
            usable = [q for q in candidates if q and not q.get("late") and 0 <= now-q["asOf"] <= 120
                      and all(isinstance(q.get(k), (float, int)) and math.isfinite(q[k]) for k in ("price", "change"))]
            if usable:
                q = max(usable, key=lambda x: x["asOf"])
                prices[name] = {k: q[k] for k in ("asOf", "price", "change")}
    with screen.lock:
        model = screen.bounce
        rows = [r for r in model["rows"] if (r.get("next") if clock["open"] else r.get("day")) == clock["day"]] if model else None
    return dict(now=now, phase=phase, day=market.phase_day(clock, phase), prices=prices,
                boundary=clock["boundary"], close=clock["close"], nextOpen=clock["nextOpen"],
                closeDay=clock["day"], chips=setups.chip_context(funds), bounce=rows)


class News:
    """One background poller shared by desktop and phone. The archive is local and read-only to the UI."""
    def __init__(self, path):
        self.path = path
        self.last = self.checked = self.working = 0
        self.items = []
        self.events = []
        self.on_events = None
        self.weekend = weekend.Sample(path)

    def store(self, results, view):
        now = view["now"]
        working = sum(batch is not None for batch in results)
        payload = json.dumps(view, allow_nan=False, separators=(",", ":"))
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS stories (
                source TEXT, title TEXT, link TEXT, published INTEGER, topic TEXT, seen INTEGER, context TEXT,
                PRIMARY KEY (source, title, published))""")
            db.execute("CREATE INDEX IF NOT EXISTS by_date ON stories(published)")
            db.execute("DELETE FROM stories WHERE published < ?", (now-90*86400,))
            db.executemany("INSERT OR IGNORE INTO stories VALUES (:source,:title,:link,:published,:topic,:seen,:context)",
                           (dict(row, seen=now, context=payload) for batch in results if batch for row in batch
                            if now-WINDOW <= row["published"] <= now))
            db.row_factory = sqlite3.Row
            records = db.execute("""SELECT source,title,link,published,topic,seen,context FROM stories
                                     WHERE published BETWEEN ? AND ? AND seen<=?
                                     ORDER BY published DESC, seen DESC, source""", (now-WINDOW, now, now))
            chosen = {}
            for row in records:
                place = region(row["title"]) if row["topic"] == "conflict" else ""
                key = row["topic"], place
                if key not in chosen and link_ok(row["link"]):
                    article = dict(row)
                    first = json.loads(article.pop("context"))
                    article.update(atFirst=first["prices"], day=first["day"], phase=first["phase"], region=place)
                    chosen[key] = article
            # Keep the first corroborated event even after commentary displaces
            # the latest headline for a country. Older rows anchor deduplication.
            raw = db.execute("""SELECT source,title,link,published,seen FROM stories
                               WHERE topic='conflict' AND published<=seen AND seen<=?""", (now,))
            events = conflict_news.collect((r for r in raw if r["source"] in SOURCES.values()
                                            and link_ok(r["link"])),now)
        self.items = list(chosen.values())
        self.events = events
        self.working, self.checked = working, now
        if working:
            self.last = now
            if self.on_events and events:
                try:
                    self.on_events(events, now)
                except Exception:
                    logging.exception("Conflict notification unavailable")

    def snapshot(self, watch, screen):
        data = context(watch, screen)
        now = data["now"]
        if data["phase"] == "closed":
            data["weekend"] = self.weekend.view(now, data["close"])
        return dict(data, checked=self.checked, last=self.last, working=self.working, total=len(FEEDS),
                    events=[e for e in self.events if 0<=now-e["seen"]<conflict_news.DISPLAY
                            and all(s["seen"]<=now for s in e["sources"])],
                    items=[x for x in self.items if now-WINDOW <= x["published"] <= x["seen"] <= now])

    def run(self, watch, screen):
        while True:
            try:
                with ThreadPoolExecutor(len(FEEDS)+3) as pool:
                    now = int(time.time())
                    closed = market.market_clock(now)["phase"] == "closed"
                    quote = pool.submit(weekend.fetch) if closed else None
                    pending = [pool.submit(fetch,url) for url in FEEDS]
                    end = now//weekend.STEP*weekend.STEP
                    tapes = [pool.submit(weekend.tape,k,end) for k in weekend.BENCHMARKS] if closed else []
                    results = [job.result() for job in pending]
                    # Queue news immediately. Illiquid weekend symbols may time out.
                    view = context(watch, screen)
                    self.store(results, view)
                if quote and view["phase"] == "closed":
                    self.weekend.update(quote.result(), view["close"], [job.result() for job in tapes])
            except Exception:
                logging.exception("News refresh failed")
                self.working, self.checked = 0, int(time.time())
            # Resume quickly after Windows sleep even when a relative sleep
            # timer would otherwise still have several minutes left.
            due = time.time()+POLL
            while 0 < (remaining := due-time.time()) <= POLL:
                time.sleep(min(10,remaining))
