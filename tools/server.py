"""Local watchlist service. Start with python tools/server.py --open."""
import argparse
import gzip
import http.client
import json
import logging
import logging.handlers
import mimetypes
import threading
import time
import webbrowser
from contextlib import ExitStack
from datetime import date
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import breakout
import briefings
import claude_reports
import courier
import classic
import daily_review
import daytrade
import direction
import double
import exit_desk
import hot
import market
import market_news
import mu_review
import korea
import night_quotes
import open_panel
import order_flow
import parallel
import plan
import screener
import single_pick
import setups
import strength
import trend
import watch_bars
from journal import Journal
from universe import Universe
from updates import Updates

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".kantu-local"
HOST, PORT = "127.0.0.1", 8765
PHONE_PORT = 8766
URL = f"http://{HOST}:{PORT}"
PLAN_SYMBOLS = 8        # positions and the stocks under them do not use up the owner's own list
VERSION = 74  # raise it with every change to the service, so that --open replaces an older one
HOME_PATHS = {"/", "/live.html", "/index.html"}
PAGE_PATHS = HOME_PATHS | {"/practice", "/practice/", "/practice/index.html", "/storage.html"}
LANG_FILES = {"english.js", "language.js", "language.css"}
PRACTICE = {
    "index.html", "pools.js", "outside.js", "quarter.js", "quarter-data.js", "night.js", "night-data.js", "watching.js", "watching-data.js", "sw.js", "app.webmanifest", "today.json",
    "icon-180.png", "icon-192.png", "icon-512.png", "icon-mask.png",
}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(encode(value))
    tmp.replace(path)


class Watch:
    def __init__(self, folder, feed, journal=None, updates=None):
        self.folder = folder
        self.feed = feed
        self.journal = journal
        self.intraday = None
        self.archive = None
        self.openings = None
        self.parallel = None
        self.mu_review = None
        self.audit = None
        self.exits = None
        self.strength = None
        self.briefings = None
        self.claude_reports = None
        self.updates = updates or Updates()
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.names = market.DEFAULT.copy()
        self.rows, self.errors = {}, {}
        self.years = {}         # ten years of days for the chart, read when somebody scrolls back
        self.busy = False
        self.due = self.started = self.saved = 0
        self.failures = {}          # consecutive ones of each symbol, so that one does not hold up the others
        self.retry = {}
        self.last_poll = {}
        self.nights = night_quotes.NightQuotes(folder/"night.json")
        self.news = market_news.News(folder/"market-news.sqlite3")
        self.direction = direction.Desk()
        self.warning = ""
        try:
            if (folder/"watchlist.json").exists():
                self.names = market.symbols(json.loads((folder/"watchlist.json").read_bytes()), market.MAX_SYMBOLS+PLAN_SYMBOLS)
            if (folder/"cache.json").exists():
                cache = json.loads((folder/"cache.json").read_bytes())
                self.rows = {key: cache[key] for key in self.names if key in cache and cache[key].get("minutes")}
                self.errors = {key: "上次缓存，等待更新" for key in self.rows}
        except (OSError, ValueError, AttributeError, TypeError):
            logging.exception("Could not load local data")
            self.warning = "本机记录读取失败，已重新拉取行情。"

    def edit(self, names, most=market.MAX_SYMBOLS):
        names = market.symbols(names, most)
        with self.lock:
            save(self.folder/"watchlist.json", names)
            self.names = names
            self.rows = {k: v for k, v in self.rows.items() if k in names}
            self.errors = {k: v for k, v in self.errors.items() if k in names}
            self.retry.clear()
            self.last_poll.clear()
            self.due = 0
            self.saved = 0
            self.wake.set()
        if self.archive:
            self.archive.wake.set()
        self.updates.publish("board")

    def request(self):
        with self.lock:
            if not self.busy:
                self.due = min(self.due, max(self.started+market.FAST_POLL, time.time()))
                self.retry.clear()
                self.last_poll.clear()
                self.wake.set()
                self.updates.publish("board")

    def connected(self):
        """Recalculate the next fetch when a page opens or switches tickers."""
        with self.lock:
            if not self.busy and self.last_poll:
                now = time.time()
                earliest = min(self.schedule(market.market_clock(now), now).values())
                if earliest < self.due:
                    self.due = earliest
                    self.wake.set()

    def schedule(self, clock, now):
        """One request per symbol across all pages. Don't accelerate missing overnight bars."""
        if clock["phase"] == "closed":
            return {name: self.retry.get(name, clock["boundary"]+2) for name in self.names}
        selected = self.updates.focused()
        normal = market.delay(clock, now, bool(selected))
        focus = selected.union(setups.FUNDS) if selected else set()
        due = {}
        for name in self.names:
            priority = name in focus
            if clock["phase"] == "night":
                night = market.current_extra(self.rows.get(name, {}), clock)
                priority = priority and bool(night and now-night["asOf"] <= 120)
            interval = market.FOCUS_POLL if priority else normal
            due[name] = self.retry.get(name, self.last_poll.get(name, 0)+interval)
        return due

    def snapshot(self, selected):
        now = int(time.time())
        clock = market.market_clock(now)
        with self.lock:
            selected = selected if selected in self.names else self.names[0]
            night = self.nights.snapshot(self.names, selected, clock, now)
            quotes = []
            for symbol in self.names:
                row = self.rows.get(symbol)
                q = dict(symbol=symbol, error=self.errors.get(symbol))
                if row:
                    q.update({k: row[k] for k in ("price", "change", "day", "asOf", "signal", "fetched")})
                    q["side"] = row.get("side")
                    points = row["minutes"]
                    q["spark"] = [x[4] for x in points[::max(1, len(points)//36)]] + [row["price"]]
                    q["stale"] = market.stale(row, clock, now)
                    extra = market.current_extra(row, clock)
                    if extra:
                        q["outer"] = {k: extra[k] for k in ("phase","price","change","asOf","source")}
                        q["outer"]["ref"] = extra.get("ref", row["price"])
                        q["outer"]["late"] = now-extra["asOf"] > 120 or bool(row.get("extraError"))
                    sample = night and night["rows"].get(symbol)
                    if sample and (not extra or sample["asOf"] > extra["asOf"]):
                        q["outer"] = sample
                quotes.append(q)
            detail = self.rows.get(selected)
            funds = [dict(q, confirmed=not clock["open"] and q["asOf"] >= clock["close"])
                     for q in quotes if q["symbol"] in setups.FUNDS and not q.get("error")
                     and q.get("stale") is False and q["day"] == clock["day"]]
            return dict(clock=clock, now=now, due=int(self.due), busy=self.busy, quotes=quotes,
                        boats=market.overnight.enabled(), night=night,
                        chips=setups.chip_context(funds), funds=funds,
                        selected=selected, detail=market.with_readings(detail, now) if detail else None,
                        flow=order_flow.reading(detail,clock,now,self.errors.get(selected)),
                        warning=self.warning)

    def quote(self, symbol, clock, now):
        """Latest price and daily bars of one symbol, for the plan."""
        with self.lock:
            row = self.rows.get(symbol)
        if not row or not row.get("daily"):
            return None
        # The broker's value contains the last trade of any session, also hours after it.
        extra = None
        if not clock["open"]:
            extra = max([*row.get("extra", {}).values(), *filter(None, [self.nights.last(symbol, clock)])], key=lambda x: x["asOf"], default=None)
        newer = extra and extra["asOf"] > row["asOf"]
        # The last bar is final once its own session is over. Thin funds have no trade at the bell, so a reading of
        # one twenty minutes later counts as well, but only while other symbols show that the source did not hang.
        end = market.session(date.fromisoformat(row["day"]))[1]
        final = row["asOf"] >= end
        if not final and row.get("leveraged") and row.get("fetched", 0) >= end+1200:
            with self.lock:
                final = any(r["day"] == row["day"] and r["asOf"] >= end for r in self.rows.values())
        late = market.stale(row, clock, now) if clock["open"] else row["day"] < clock["day"] or not final
        return dict(price=extra["price"] if newer else row["price"], regular=row["price"], day=row["day"],
                    pricedAt=extra["asOf"] if newer else row["asOf"],
                    basis=extra.get("phase", "extra") if newer else "regular",
                    final=final, late=late, leveraged=row.get("leveraged", False), range=row.get("regularRange"),
                    bars=[(b[0], b[3], b[4], b[6]) for b in row["daily"]])

    def candles(self, name, frame, extended=False):
        """Older bars for scrolling the chart back. Days come from the source once a session, minutes from the archive on this computer."""
        with self.lock:
            if name not in self.names or frame not in ("1d", "5m", "1m"):
                raise ValueError("只能看自选股的日线、5 分钟和 1 分钟")
        if frame != "1d":
            return self.archive.history(name, frame, extended) if self.archive else []
        day = market.market_clock(time.time())["day"]
        with self.lock:
            kept = self.years.get(name)
        if not kept or kept[0] != day:
            kept = day, market.years(name)
            with self.lock:
                self.years = {**{k: v for k, v in self.years.items() if k in self.names}, name: kept}
        return kept[1]

    def ensure(self, names):
        """Read symbols that have no quote yet, before a plan that depends on them is saved."""
        with self.lock:
            missing = [n for n in dict.fromkeys(names) if n not in self.rows]
        with ThreadPoolExecutor(max_workers=3) as pool:
            for name, task in [(n, pool.submit(self.feed.read, n)) for n in missing]:
                try:
                    row = task.result()
                except market.UnknownSymbol:
                    raise ValueError(f"查不到 {name}，请检查代码") from None
                except Exception as exc:     # offline or limited: save now, and follow it once quotes return
                    logging.warning("%s: %s", name, exc)
                    continue
                with self.lock:
                    self.rows.setdefault(name, row)

    def update(self):
        with self.lock:
            self.started, self.busy = time.time(), True
            clock = market.market_clock(self.started)
            due = self.schedule(clock, self.started)
            priority = self.updates.focused().union(setups.FUNDS)
            names = [name for name in self.names if self.retry.get(name, 0) <= self.started
                     and (clock["phase"] == "closed" or due[name] <= self.started)]
            names.sort(key=lambda name: name not in priority)
            self.last_poll.update(dict.fromkeys(names, self.started))
            self.due = self.started + (market.FAST_POLL if self.updates.viewing() else market.POLL)
        self.updates.publish("board")
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = {pool.submit(self.feed.read, symbol): symbol for symbol in names}
            for task in as_completed(tasks):
                symbol = tasks[task]
                try:
                    row = task.result()
                    with self.lock:
                        if symbol not in self.names:
                            continue
                        # Another server of the source may be a few seconds behind. Keep the newer quote and ask again as usual.
                        # If only old answers come, the age of the quote shows it.
                        if row["asOf"] >= self.rows.get(symbol, {}).get("asOf", 0):
                            self.rows[symbol] = row
                        else:
                            row = self.rows[symbol]
                        self.errors.pop(symbol, None)
                        self.retry.pop(symbol, None)
                        self.failures.pop(symbol, None)
                    self.updates.publish("board")
                    if self.journal:
                        self.journal.safely(self.journal.watch, row, int(time.time()))
                except Exception as exc:
                    msg = str(exc) if isinstance(exc, market.FeedError) else "行情数据暂时无法解析"
                    logging.warning("%s: %s", symbol, exc, exc_info=not isinstance(exc, market.FeedError))
                    with self.lock:
                        if symbol in self.names:
                            self.errors[symbol] = msg
                            count = self.failures.get(symbol, 0)
                            self.retry[symbol] = self.started + min(900, market.POLL * 2**count)
                            self.failures[symbol] = min(6, count+1)
        now = time.time()
        clock = market.market_clock(now)
        with self.lock:
            self.busy = False
            if not self.wake.is_set():
                due = min(self.schedule(clock, now).values())
                self.due = max(now+2, due)
            if self.rows and (now-self.saved >= 300 or clock["phase"] == "closed"):
                try:
                    save(self.folder/"cache.json", self.rows)
                    self.saved, self.warning = now, ""
                except OSError:
                    logging.exception("Saving local cache")
                    self.warning = "本机缓存写入失败，关闭后可能丢失本次行情。"
        if self.intraday:
            try:
                self.intraday.update(self, now)
            except Exception:
                self.intraday.failed = True
                logging.exception("Intraday observation suspended")
        self.updates.publish("board", "journal")

    def run(self):
        while True:
            self.wake.wait(max(0, min(self.due-time.time(), 30)))
            self.wake.clear()
            if self.due > time.time():
                continue
            try:
                self.update()
            except Exception:
                logging.exception("Polling failed")
                with self.lock:
                    self.due, self.busy = time.time()+60, False
                    self.warning = "本轮更新异常，一分钟后重试。"
                self.updates.publish("board")


class Server(ThreadingHTTPServer):
    request_queue_size = 64     # a page opens with a dozen requests at once, and Windows refuses what does not fit


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, mime="application/json", status=200):
        body = data if isinstance(data, bytes) else encode(data)
        self.send_response(status)
        if mime in ("application/json", "text/javascript") and len(body) >= 2048:
            self.send_header("Vary", "Accept-Encoding")
            encodings = self.headers.get("Accept-Encoding", "").lower().split(",")
            if any(token.strip() == "gzip" for token in encodings):
                body = gzip.compress(body, compresslevel=2)
                self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            pass

    def allowed(self):
        host = self.headers.get("Host")
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            # A link in another site can open a page. Keep API calls, embeds,
            # subresources and writes restricted to this app's own origin.
            if (self.command != "GET" or self.path.partition("?")[0] not in PAGE_PATHS
                    or self.headers.get("Sec-Fetch-Mode") != "navigate"
                    or self.headers.get("Sec-Fetch-Dest") != "document"):
                return False
        # This separate loopback listener is behind Tailscale Serve only. Serve
        # removes any client-supplied identity headers before adding its own.
        phone = getattr(self.server, "phone", None)
        if phone is not None:
            user = self.headers.get("Tailscale-User-Login", "")
            if not user or user.casefold() != phone["login"].casefold():
                return False
            if self.path == "/api/stop":
                return False
            hosts = {f"{name}:{PORT}" for name in (phone["ip"], phone["name"], phone["name"].split(".")[0])}
            origin = self.headers.get("Origin")
            return (host in (hosts | {f"{HOST}:{PHONE_PORT}"})
                    and (not origin or origin in {f"http://{h}" for h in hosts}))
        expected = f"{HOST}:{self.server.server_port}"
        return (host in (expected, f"localhost:{self.server.server_port}")
                and self.headers.get("Origin", f"http://{host}") == f"http://{host}"
                and "X-Forwarded-For" not in self.headers and "Tailscale-User-Login" not in self.headers)

    def stream(self):
        """One stream per page. The selected symbol and filters stay in the browser."""
        self.close_connection = True
        self.connection.settimeout(6)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        updates = self.server.updates
        try:
            self.end_headers()
            query = parse_qs(urlsplit(self.path).query)
            symbol = query.get("symbol", [""])[0][:10]
            show_korea = query.get("korea", ["1"])[0] != "0"
            with updates.subscribe(symbol, show_korea) as cursor:
                self.server.watch.connected()
                # A reconnect should read the latest state, never replay stale quotes.
                topics = ["board", "korea", "screen", "journal", "plan"]
                self.wfile.write(b"retry: 3000\n")
                while True:
                    if not show_korea and "korea" in topics:
                        topics.remove("korea")
                    message = dict(now=int(time.time()), topics=topics)
                    if "korea" in topics:
                        message["korea"] = self.server.korea.snapshot()
                    if "progress" in topics:
                        message["progress"] = self.server.screen.progress
                    # An empty topic list is a heartbeat, not a new market tick.
                    self.wfile.write(b"data: "+encode(message)+b"\n\n")
                    self.wfile.flush()
                    cursor, topics = updates.after(cursor)
        except OSError:
            pass  # the tab closed, the phone slept, or the connection was lost

    def do_GET(self):
        if not self.allowed():
            return self.reply({}, status=403)
        route = urlsplit(self.path)
        path = route.path
        if path == "/api/health":
            return self.reply({"service": "kantu-watch", "version": VERSION})
        if path == "/api/events":
            return self.stream()
        if path == "/api/korea":
            return self.reply(self.server.korea.snapshot())
        if path == "/api/news":
            return self.reply(self.server.watch.news.snapshot(self.server.watch, self.server.screen))
        if path == "/api/direction":
            query = parse_qs(route.query, keep_blank_values=True)
            try:
                symbol = direction.parse(query)
            except ValueError:
                return self.reply({"error": "oneSymbol"}, status=400)
            watch = self.server.watch
            return self.reply(watch.direction.lookup(watch, symbol))
        if path == "/api/bars":
            watch = self.server.watch
            if not watch.archive:
                return self.reply({}, status=503)
            query = parse_qs(route.query)
            with watch.lock:
                names = list(watch.names)
            try:
                report = watch.archive.report(names, frame=query.get("frame", ["5m"])[0],
                    phase=query.get("phase", [""])[0], symbol=query.get("symbol", [""])[0].upper(),
                    day=query.get("day", [""])[0], page=int(query.get("page", ["0"])[0]))
            except ValueError:
                return self.reply({}, status=400)
            return self.reply(report)
        if path == "/api/candles":
            query = parse_qs(route.query)
            try:
                rows = self.server.watch.candles(query.get("symbol", [""])[0].upper(), query.get("frame", [""])[0], query.get("extended") == ["1"])
            except ValueError:
                return self.reply({}, status=400)
            except market.FeedError as exc:
                return self.reply({"error": str(exc)}, status=503)
            return self.reply({"rows": rows})
        if path == "/api/journal":
            query = parse_qs(route.query)
            with self.server.watch.lock:
                names = list(self.server.watch.names) if query.get("scope")==["watch"] else None
            try:
                report = self.server.journal.report(
                    origin=query.get("origin", ["live"])[0], frame=query.get("frame", [""])[0],
                    side=query.get("side", [""])[0], symbol=query.get("symbol", [""])[0].upper(),
                    outcome=query.get("outcome", [""])[0], phase=query.get("phase", [""])[0],
                    page=int(query.get("page", ["0"])[0]), names=names)
            except ValueError:
                return self.reply({}, status=400)
            return self.reply(report)
        if path == "/api/screen":
            return self.reply(self.server.screen.snapshot())
        if path == "/api/parallel":
            observer = self.server.watch.parallel
            return self.reply(observer.latest if observer else {})
        if path == "/api/mu-review":
            review = self.server.watch.mu_review
            return self.reply(review.snapshot() if review else {})
        if path == "/api/daily-review":
            audit = self.server.watch.audit
            return self.reply(audit.latest if audit else {})
        if path in ("/api/briefings", "/api/claude-reports"):
            book = self.server.watch.briefings if path == "/api/briefings" else self.server.watch.claude_reports
            try:
                selected = int(parse_qs(route.query).get("slot", ["0"])[0])
            except ValueError:
                return self.reply({}, status=400)
            return self.reply(book.snapshot(int(time.time()),selected) if book else {})
        if path == "/api/exits":
            desk = self.server.watch.exits
            return self.reply(desk.snapshot() if desk else {})
        if path == "/api/messages":
            desk = getattr(self.server, "courier", None)
            return self.reply(desk.view(int(time.time())) if desk else {})
        if path == "/api/strength":
            scanner = self.server.watch.strength
            if scanner and parse_qs(route.query).get("brief")==["1"]:
                return self.reply(scanner.brief(int(time.time())))
            try:
                slot = int(parse_qs(route.query).get("slot", ["0"])[0])
            except ValueError:
                return self.reply({}, status=400)
            return self.reply(scanner.snapshot(int(time.time()), slot) if scanner else {})
        if path == "/api/plan":
            now = time.time()
            clock = market.market_clock(now)
            return self.reply(self.server.plan.view(lambda s: self.server.watch.quote(s, clock, now),
                                                    self.server.screen.outcome, self.server.screen.universe.fund,
                                                    self.server.screen.strategy(), clock, now))
        if path == "/api/board":
            selected = parse_qs(route.query).get("symbol", [""])[0]
            result = self.server.watch.snapshot(selected)
            if self.server.watch.parallel:
                result["parallelAt"] = self.server.watch.parallel.latest["updated"]
            if self.server.watch.mu_review:
                result["reviewAt"] = self.server.watch.mu_review.latest["updated"]
            if self.server.watch.audit:
                result["auditAt"] = self.server.watch.audit.latest["updated"]
                result["guards"] = self.server.watch.audit.live
                result["rebounds"] = self.server.watch.audit.rebounds
            if self.server.watch.exits:
                result["exitAt"] = self.server.watch.exits.updated
            if self.server.watch.strength:
                result["strengthAt"] = self.server.watch.strength.updated
            if self.server.watch.openings:
                result["openings"] = self.server.watch.openings.view(result["clock"], result["now"])
            if self.server.watch.intraday:
                try:
                    result["intraday"] = self.server.watch.intraday.view(self.server.watch, result["now"])
                    if self.server.watch.archive:
                        result["intraday"]["study"] = self.server.watch.archive.comparison([q["symbol"] for q in result["quotes"]])
                except Exception:
                    logging.exception("Intraday observation unavailable")
                    result["intraday"] = None
            day = result["clock"]["day"] if result["clock"]["open"] else str(market.day_of(result["clock"]["nextOpen"]))
            for name in ("trend", "breakout", "hot"):
                if getattr(self.server, name, None):
                    result[name] = getattr(self.server, name).view(result["now"], occupied(self.server, day))
            if getattr(self.server, "classic", None):
                result["classic"] = self.server.classic.view(result["now"])
            if getattr(self.server, "double", None):
                result["double"] = self.server.double.view(result["now"])
            result["dips"] = self.server.screen.bounce
            result["large"] = self.server.screen.large()
            result["cashPick"] = single_pick.choose(result)
            result["observation"] = self.server.screen.focus(result["detail"], result["clock"], result["now"])
            result["behind"] = self.server.screen.behind(result["detail"])
            if getattr(self.server, "mobile_url", None):
                result["mobile"] = self.server.mobile_url
            return self.reply(result)
        if path in HOME_PATHS:
            name = "live.html"
        elif path[1:] in LANG_FILES:
            name = path[1:]
        elif path in ("/live.js", "/chart.js", "/live.css", "/screen.js", "/journal.js", "/plan.js", "/stream.js", "/news.js", "/opening.js", "/double.js", "/icon-192.png",
                      "/parallel.js", "/mu-review.js", "/daily-review.js", "/briefings.js", "/claude-reports.js", "/rebound.js", "/exits.js", "/watching-results.json", "/fit-results.json", "/execution-results.json",
                      "/hybrid-results.json", "/hybrid.js", "/leverage.js", "/strength.js", "/surge-results.json", "/storage.html", "/storage.js", "/storage-cycle.json",
                      "/luk.js", "/luk-results.json", "/messages.js", "/leadership.js", "/leadership.css",
                      "/direction.js", "/direction.css"):
            name = path[1:]
        elif path == "/practice":
            self.send_response(302)
            self.send_header("Location", "/practice/" + ("?" + route.query if route.query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        elif path == "/practice/":
            name = "index.html"
        elif path.startswith("/practice/") and path[10:] in (PRACTICE | LANG_FILES):
            name = path[10:]
        else:
            return self.reply({}, status=404)
        body = (ROOT/name).read_bytes()
        if name == "index.html":
            body = body.replace(b"<h1>", '<p><a href="/">← 返回自选看板</a></p><h1>'.encode(), 1)
        mime = "text/javascript" if name.endswith(".js") else mimetypes.guess_type(name)[0]
        self.reply(body, mime or "application/octet-stream")

    def do_POST(self):
        if not self.allowed() or self.headers.get("X-Kantu") != "watch":
            return self.reply({}, status=403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 2048:
                return self.reply({}, status=413)
            if self.path == "/api/watchlist":
                names = market.symbols(json.loads(self.rfile.read(size)), market.MAX_SYMBOLS+PLAN_SYMBOLS)
                followed = self.server.plan.symbols() if hasattr(self.server, "plan") else set()
                # The plan's own do not count. What it left behind may stay, but a longer list only grows with them.
                own = lambda values: [n for n in values if n not in followed]
                market.symbols(own(names) or names, max(market.MAX_SYMBOLS, len(own(self.server.watch.names))))
                lost = sorted(followed.difference(names))
                if lost:
                    raise ValueError(f"{'、'.join(lost)} 是持仓或它的正股，要保留在自选中。已经卖出的话，先在「本轮计划」里点「已卖出」。")
                self.server.watch.edit(names, market.MAX_SYMBOLS+PLAN_SYMBOLS)
            elif self.path == "/api/plan":
                self.save_plan(json.loads(self.rfile.read(size)))
            elif self.path == "/api/exits":
                result = self.server.watch.exits.request(json.loads(self.rfile.read(size)),int(time.time()))
                return self.reply(result)
            elif self.path == "/api/double":
                self.server.double.update(json.loads(self.rfile.read(size)), time.time())
            elif self.path == "/api/refresh":
                self.server.watch.request()
            elif self.path == "/api/screen":
                if not self.server.screen.request():
                    return self.reply({"error":"扫描中或距上次扫描不足 3 分钟"}, status=429)
            elif self.path == "/api/stop":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                return self.reply({}, status=404)
        except plan.Conflict as exc:
            return self.reply({"error": str(exc)}, status=409)
        except ValueError as exc:
            return self.reply({"error": str(exc)}, status=400)
        except OSError:
            return self.reply({"error": "无法写入本机文件"}, status=500)
        self.reply({"ok": True})

    def save_plan(self, payload):
        """Positions are followed through the watchlist. A fund also needs the stock its rules look at."""
        watch, now = self.server.watch, time.time()
        clock = market.market_clock(now)
        if isinstance(payload, dict) and (payload.get("dismiss") is True or payload.get("leave") is True):
            (self.server.plan.dismiss if payload.get("dismiss") else self.server.plan.leave_out)(payload)
            return self.server.updates.publish("plan")
        if not isinstance(payload, dict):
            raise ValueError("格式不正确")
        held = plan.positions(payload.get("positions", []), clock["day"], self.server.plan.way(payload))
        watch.ensure([p["symbol"] for p in held])
        for p in held:
            plan.identify(p, watch.quote(p["symbol"], clock, now))
        watch.ensure([p["stock"] for p in held])
        needed = dict.fromkeys(s for p in held for s in (p["symbol"], p["stock"]))
        new = [s for s in needed if s not in watch.names]
        most = market.MAX_SYMBOLS+PLAN_SYMBOLS
        if len(watch.names)+len(new) > most:
            spare = [n for n in watch.names if n not in needed]
            raise ValueError(f"自选放不下了。请先移除 {len(watch.names)+len(new)-most} 只，再记录 {'、'.join(new)}。"
                             f"可以移除的有：{'、'.join(spare)}")
        if new:             # first, because a symbol too many does no harm if the save then fails
            watch.edit([*watch.names, *new], most)
        self.server.plan.update(payload, lambda s: watch.quote(s, clock, now), clock, now)
        self.server.updates.publish("plan")


def occupied(server, day):
    """What already uses the account today: funds of the dip rule, the round, or the bold trade. The other rules then have no room."""
    rows = (server.screen.bounce or {}).get("rows", [])
    funds = [r["fund"] for r in rows if r.get("next") == day and r.get("action") in ("buy", "hold")]
    with server.plan.lock:
        data = server.plan.data
    bold = getattr(server, "double", None)
    return dict(funds=funds, round=bool(data and (data["positions"] or data["open"])) or bool(bold and bold.running), double=bool(bold and bold.running))


def running(stop=False):
    """Version of the service on this port, or 0. With stop, ask it to end."""
    conn = http.client.HTTPConnection(HOST, PORT, timeout=2)
    try:
        conn.request("GET", "/api/health")
        health = json.loads(conn.getresponse().read())
        if health.get("service") != "kantu-watch":
            return 0
        if stop:
            conn.request("POST", "/api/stop", headers={"X-Kantu": "watch"})
            if conn.getresponse().status != 200:
                return 0
        return int(health.get("version", 1))
    except (OSError, ValueError, TypeError, http.client.HTTPException, AttributeError):
        return 0
    finally:
        conn.close()


def replace_older(version):
    """The desktop icon starts updated code even while the old service still runs."""
    if version >= VERSION or not running(stop=True):
        return False
    for _ in range(40):
        time.sleep(.25)
        if not running():
            time.sleep(.5)  # let the old process release both ports
            return True
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true", help="Open the dashboard in your browser")
    parser.add_argument("--stop", action="store_true", help="Stop the local watchlist service")
    args = parser.parse_args()
    if args.stop:
        running(stop=True)
        return
    version = running()
    if version and not (args.open and replace_older(version)):
        if args.open:
            webbrowser.open(URL)
        return
    LOCAL.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", handlers=[
        logging.handlers.RotatingFileHandler(LOCAL/"service.log", maxBytes=200000, backupCount=1, encoding="utf8")])
    try:
        with ExitStack() as stack:
            server = stack.enter_context(Server((HOST, PORT), Handler))
            server.journal = Journal(LOCAL/"signals.sqlite3")
            server.updates = Updates()
            server.korea = korea.KoreaFeed(server.updates)
            server.watch = Watch(LOCAL, market.Feed(), server.journal, server.updates)
            server.screen = screener.Screener(LOCAL/"screen.json", server.journal, server.updates, Universe(LOCAL/"names.json"))
            server.plan = plan.Plan(LOCAL/"plan.json")
            server.watch.intraday = daytrade.Observer(LOCAL/"daytrade.json", server.screen, server.plan)
            server.trend = trend.Trend(LOCAL/"trend.json", server.updates)
            server.classic = classic.Classic(LOCAL/"classic.json", server.updates)
            server.breakout = breakout.Breakout(LOCAL/"breakout.json", server.updates)
            server.double = double.Double(LOCAL/"double.json", server.updates)
            server.hot = hot.Hot(LOCAL/"hot.json", server.updates, lambda: list(server.watch.names))
            server.watch.parallel = parallel.Observer(LOCAL/"parallel.sqlite3")
            server.watch.mu_review = mu_review.Review(LOCAL)
            server.watch.audit = daily_review.Book(LOCAL)
            server.watch.exits = exit_desk.Desk(LOCAL,server.updates)
            server.watch.strength = strength.Scanner(LOCAL,server.updates)
            server.watch.briefings = briefings.Book(LOCAL,server.updates)
            server.watch.claude_reports = claude_reports.Reports(LOCAL)
            server.courier = courier.Courier(LOCAL, server.updates)
            server.watch.news.on_events = server.courier.conflicts
            try:
                server.watch.archive = watch_bars.Archive(LOCAL/"watch-bars.sqlite3")
            except Exception:
                logging.exception("Cannot open the watchlist archive")
            config = LOCAL / "phone.json"
            if config.exists():
                try:
                    phone = json.loads(config.read_text(encoding="utf-8-sig"))
                    if not all(isinstance(phone.get(k), str) and phone[k] for k in ("name","ip","login")):
                        raise ValueError("Missing Tailscale identity")
                    private = stack.enter_context(Server((HOST, PHONE_PORT), Handler))
                    private.phone, private.watch, private.screen = phone, server.watch, server.screen
                    private.journal = server.journal
                    private.plan = server.plan
                    private.courier = server.courier
                    private.korea = server.korea
                    private.updates = server.updates
                    private.trend, private.classic, private.breakout, private.double, private.hot = server.trend, server.classic, server.breakout, server.double, server.hot
                    threading.Thread(target=private.serve_forever, daemon=True).start()
                    stack.callback(private.shutdown)
                    server.mobile_url = f'http://{phone["name"]}:{PORT}/'
                except (OSError, ValueError, AttributeError):
                    logging.exception("Tailscale listener not started")
            threading.Thread(target=server.watch.run, daemon=True).start()
            if server.watch.archive:
                server.watch.openings = open_panel.Panel(LOCAL)
                for task in (server.watch.archive.run, server.watch.archive.warm, server.watch.openings.run):
                    threading.Thread(target=task, args=(server.watch,), daemon=True).start()
            threading.Thread(target=server.watch.nights.run, args=(server.watch,), daemon=True).start()
            threading.Thread(target=server.watch.news.run, args=(server.watch, server.screen), daemon=True).start()
            threading.Thread(target=server.screen.run, daemon=True).start()
            threading.Thread(target=server.screen.universe.run, daemon=True).start()
            threading.Thread(target=server.korea.run, daemon=True).start()
            threading.Thread(target=server.trend.run, daemon=True).start()
            threading.Thread(target=server.classic.run, daemon=True).start()
            threading.Thread(target=server.breakout.run, daemon=True).start()
            threading.Thread(target=server.double.run, daemon=True).start()
            threading.Thread(target=server.hot.run, daemon=True).start()
            threading.Thread(target=server.watch.parallel.run, args=(server,), daemon=True).start()
            threading.Thread(target=server.watch.mu_review.run, args=(server.updates,), daemon=True).start()
            threading.Thread(target=server.watch.audit.run, args=(server,), daemon=True).start()
            threading.Thread(target=server.watch.exits.run, args=(server,), daemon=True).start()
            threading.Thread(target=server.watch.strength.run, args=(server.watch,), daemon=True).start()
            threading.Thread(target=server.watch.briefings.run, args=(server,), daemon=True).start()
            threading.Thread(target=server.watch.claude_reports.run, args=(server,), daemon=True).start()
            server.courier.start(server.watch.strength)
            if args.open:
                webbrowser.open(URL)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception:
        logging.exception("Service failed")
        raise


if __name__ == "__main__":
    main()
