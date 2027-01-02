"""Read-only answer to a one-symbol question. Bias and a regular-session setup are independent."""
from collections import OrderedDict
import logging
import re
import threading
import time

import market
import multiframe as mt
import night_quotes
import strategy
import weekend

ALIASES = {"美光科技": "MU", "美光": "MU", "英伟达": "NVDA", "英特尔": "INTC", "特斯拉": "TSLA",
           "苹果": "AAPL", "微软": "MSFT", "台积电": "TSM", "闪迪": "SNDK", "谷歌": "GOOGL",
           "亚马逊": "AMZN", "博通": "AVGO", "三倍做空半导体": "SOXS", "三倍做多半导体": "SOXL"}
QUESTION = re.compile(r"(?<![A-Z0-9_.:-])(?:NASDAQ:|NYSE:|NYSEARCA:|AMEX:|BATS:)?[A-Z]+(?:[.-][A-Z]+)?(?![A-Z0-9_.:-])")
WORDS = set("IS SHOULD WOULD CAN I WE GO BUY SELL LONG SHORT OR THE FOR RIGHT NOW TODAY PLEASE".split())
# A display filter for off-hours moves, never a buy or sell threshold.
MOVE = 0.5


def parse(query):
    """Only a normalized ticker leaves the PC. Never guess between two symbols."""
    if set(query) not in ({"symbol"}, {"q"}):
        raise ValueError
    values = next(iter(query.values()))
    if len(values) != 1 or not 0 < len(values[0]) <= 80:
        raise ValueError
    raw = values[0].strip().upper().replace("：", ":")
    if "symbol" in query:
        return market.symbols([raw])[0]
    if raw.startswith("$"):
        raw = raw[1:]
    if market.SYMBOL.fullmatch(raw.replace(".", "-")):
        return market.symbols([raw])[0]
    for name, symbol in ALIASES.items():
        raw = raw.replace(name, " "+symbol+" ")
    if re.search(r"[0-9/\\@=]|[A-Z]:[A-Z]+:", raw):
        raise ValueError
    codes = [w for w in QUESTION.findall(raw) if w not in WORDS]
    if len(codes) != 1:
        raise ValueError
    return market.symbols(codes)[0]


def daily(row, clock):
    """Use the last finished day even when today's regular candle is still forming."""
    day = strategy.previous(clock["day"]) if clock["open"] else clock["day"]
    bar = next((b for b in reversed(row.get("daily", [])) if b[0] == day), None)
    if not bar or len(bar) < 8 or (row["day"] == day and row["asOf"] < clock["close"]):
        return None
    close, fast, slow = bar[4], bar[6], bar[7]
    bias = "wait"
    if market.positive(fast) and market.positive(slow):
        if min(close, fast) > slow:
            bias = "long"
        elif max(close, fast) < slow:
            bias = "short"
    return dict(day=day, close=close, high=bar[2], low=bar[3], fast=fast, slow=slow, bias=bias)


def outside(change, thirty):
    """Separate the move from a rebound/pullback inside it. Neither is a setup."""
    if change is None or abs(change) < MOVE:
        return dict(bias="wait", state="flat")
    counter = thirty is not None and change*thirty < 0
    return dict(bias="long" if change > 0 else "short", state="counter" if counter else "observe")


def regular(out, row, frame, clock, now):
    if market.stale(row, clock, now) or row["asOf"] > now:
        return dict(out, state="stale")
    out.update(basis="regular", price=row["price"], asOf=row["asOf"], change=row.get("change"),
               source="Yahoo Finance", state="pending")
    end = now//mt.BAR*mt.BAR
    if (not frame or frame.get("error") or frame.get("symbol") != out["symbol"]
            or frame.get("end") != end or not end <= (frame.get("stamp") or 0) <= now
            or row["asOf"] < end):
        return out
    out["frame"] = {k: frame.get(k) for k in ("end", "quarterEnd", "quarters", "price", "bar", "vwap",
                                               "ratio", "lead", "proxy", "long", "short")}
    if len(frame["quarters"]) < 2:
        return out
    # 15-minute structure and 5-minute close vs VWAP give the bias.
    # A v42 retest additionally needs the original daily, volume, breakout and sector checks.
    out["state"] = "mixed"
    for side, sign in mt.SIDES.items():
        test = frame[side]
        if test["structure"] != 2 or (frame["price"] - frame["vwap"])*sign <= 0:
            continue
        if (row["price"] - frame["vwap"])*sign <= 0:
            return dict(out, state="lost")
        out.update(bias=side, state="wait")
        confirmed = (test.get("limit") is not None and not test["why"] and test["status"] == "held"
                     and out["daily"] and out["daily"]["bias"] == side
                     and frame["daily"].get("prior") == out["daily"]["day"])
        if confirmed:
            # A level already through VWAP has no valid retest on this side.
            if (test["limit"]-frame["vwap"])*sign <= 0:
                return out
            inside = (row["price"]-test["limit"])*sign <= 0
            out.update(setup=side, state="zone" if inside else "retest",
                       level=test["limit"], invalidation=frame["vwap"])
        return out
    return out


def evaluate(symbol, row, now, *, frame=None, sample=None, night=None, error=None):
    clock = market.market_clock(now)
    phase = clock["phase"]
    out = dict(symbol=symbol, now=now, phase=phase, nextOpen=clock["nextOpen"], basis="none",
               bias="wait", setup=None, state="missing", daily=daily(row, clock) if row else None)
    if phase == "closed":
        if sample and symbol in sample["rows"]:
            stamp = sample["asOf"]
            if sample["stale"] or not clock["close"] < stamp <= now or now-stamp > weekend.MAX_AGE:
                return dict(out, state="stale")
            contract = sample["rows"][symbol]
            tape = next((t for t in sample.get("tapes", []) if t["symbol"] == symbol
                         and clock["close"] < t["end"] <= stamp and stamp-t["end"] <= weekend.STEP+15), {})
            thirty = tape.get("thirty") if tape else contract.get("recent")
            return dict(out, basis="contract", source="Hyperliquid · xyz", price=contract["mid"],
                        asOf=stamp, change=contract["change"], five=tape.get("five"), fifteen=tape.get("fifteen"),
                        thirty=thirty, tapeEnd=tape.get("end", stamp),
                        **outside(contract["change"], thirty))
        if out["daily"] and not error:
            return dict(out, basis="daily", source="Yahoo Finance", asOf=clock["close"],
                        price=out["daily"]["close"], bias=out["daily"]["bias"], state="closed")
    if error or not row:
        return dict(out, state=error or "missing")
    if phase == "regular":
        return regular(out, row, frame, clock, now)
    if phase == "closed":
        return out
    quote = market.current_extra(row, clock)
    if row.get("extraError") and quote:
        quote = dict(quote, late=True)
    if (phase == "night" and night and night.get("symbol") == symbol and night.get("sampled")
            and night.get("day") == market.phase_day(clock, phase)
            and (not quote or night["asOf"] > quote["asOf"] or quote.get("late"))):
        quote = night
    if not quote:
        return out
    if (quote.get("late") or not 0 <= now-quote["asOf"] <= mt.MAX_LAG
            or market.extra_period(quote["asOf"]) != (phase, market.phase_day(clock, phase))):
        return dict(out, state="stale")
    return dict(out, basis=phase, source=quote["source"], price=quote["price"],
                asOf=quote["asOf"], change=quote["change"], five=quote.get("m5"), thirty=quote.get("m30"),
                **outside(quote["change"], quote.get("m30")))


class Desk:
    """Share the watch feed. Named lookups have their own bounded cache, never saved as positions."""
    def __init__(self):
        self.cache = OrderedDict()
        self.lock = threading.Lock()
        self.tapes = {}

    def weekend_sample(self, watch, symbol, clock, now):
        sample = watch.news.weekend.view(now, clock["close"])
        if (not sample or sample["stale"] or symbol not in sample["rows"]
                or symbol in weekend.BENCHMARKS):
            return sample
        # Only the six benchmarks are polled in the background. Read a selected
        # contract once per completed interval, without changing the shared feed.
        end = sample["asOf"]//weekend.STEP*weekend.STEP
        if end <= clock["close"]:
            return sample
        with self.lock:
            if self.tapes.get(symbol, (0,))[0] != end:
                self.tapes[symbol] = end, weekend.tape(symbol, end)
            tape = self.tapes[symbol][1]
        return dict(sample, tapes=[tape]) if tape else sample

    def read(self, symbol, clock, now):
        key = symbol, clock["day"], clock["phase"]
        # Serialize cold lookups only, without holding the watchlist or news lock.
        with self.lock:
            if key in self.cache and now < self.cache[key][0]:
                return self.cache[key][1:]
            row = five = night = error = None
            ttl = 900 if clock["phase"] == "closed" else market.FAST_POLL
            try:
                feed = market.Feed()
                row = feed.regular_row(symbol) if clock["phase"] in ("regular", "closed") else feed.read(symbol)
                if clock["open"]:
                    five = mt.closed(market.fetch(symbol, "5m", "1d"), int(time.time()))
                    five["daily"] = mt.trend(feed.history[symbol][1], clock["day"])
                elif clock["phase"] == "night" and not market.current_extra(row, clock):
                    night = night_quotes.fetch(symbol, clock)
            except market.UnknownSymbol:
                error = "unknown"
            except market.RateLimited:
                ttl, error = 900, "limited"
            except Exception as exc:
                logging.warning("Direction %s unavailable: %s", symbol, type(exc).__name__)
                ttl, error = 30, "missing"
            self.cache[key] = (now+ttl, row, five, night, error)
            if len(self.cache) > 24:
                self.cache.popitem(last=False)
            return row, five, night, error

    def lookup(self, watch, symbol):
        now = int(time.time())
        clock = market.market_clock(now)
        with watch.lock:
            watched = symbol in watch.names
            row = watch.rows.get(symbol) if watched else None
            error = "stale" if watched and watch.errors.get(symbol) else None
        night = five = frame = None
        if not watched:
            row, five, night, error = self.read(symbol, clock, now)
            now = int(time.time())
            fresh = market.market_clock(now)
            if (clock["phase"], clock["day"]) != (fresh["phase"], fresh["day"]):
                return evaluate(symbol, None, now, error="pending")
        elif clock["phase"] == "night":
            night = watch.nights.snapshot([symbol], symbol, clock, now)["detail"]
        if clock["open"]:
            latest = watch.parallel.latest if watch.parallel else {}
            end = now//mt.BAR*mt.BAR
            if latest.get("day") == clock["day"] and latest.get("end") == end:
                frame = next((r for r in latest["rows"] if r["symbol"] == symbol), None)
            if not frame and five:
                sectors = {r["symbol"]: r for r in latest.get("sectors", [])} if latest.get("end") == end else {}
                frame = mt.study(symbol, five, end, sectors)
        sample = self.weekend_sample(watch, symbol, clock, now) if clock["phase"] == "closed" else None
        now = int(time.time())
        if market.market_clock(now)["phase"] != clock["phase"]:
            return evaluate(symbol, None, now, error="pending")
        result = evaluate(symbol, row, now, frame=frame, night=night, sample=sample, error=error)
        for bull, bear in (("SOXL", "SOXS"), ("TQQQ", "SQQQ")):
            if symbol in (bull, bear) and result["bias"] != "wait":
                up = (symbol == bull) == (result["bias"] == "long")
                result["exposure"] = dict(bias="long" if up else "short", inverse=symbol == bear,
                                          compare=bull if up else bear)
        return result
