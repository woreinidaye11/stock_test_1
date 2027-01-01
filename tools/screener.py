"""Batched daily pullback screen, independent of the faster intraday watchlist."""
from datetime import date
import json
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import bounce
import market
import scan_rules
import setups
import strategy
import today
from universe import Universe
from updates import Updates


SHORT = "日线不足 131 根"       # a young stock, which no second try can change
QUIET = "本场没有成交"          # halted or taken over: the source answers, but its last trade is from an earlier session


def summarize(symbol, bars, stamp, running=False):
    if len(bars) < 131:
        raise market.FeedError(SHORT)
    s = today.study(bars)
    i = len(bars)-1
    p = today.pullback(s, i)
    signal = today.fit(s, i)
    price = bars[-1][4]
    return dict(symbol=symbol, asOf=stamp, price=round(price, 3), _recent=strategy.recent(s),
                change=round((price/bars[-2][4]-1)*100, 2),
                signal=signal["k"] if signal else None, ema=round(s[3][-1], 3),
                strong=p["strong"], trend=p["trend"], liquid=p["liquid"],
                touch=p["touch"], rebound=p["rebound"], ago=p["ago"], turnover=round(p["turnover"]),
                gain=round(max(p["g"]), 2), half=round(p["g"][2], 2), adr=round(p["adr"], 2), gap=round(p["gap"], 2),
                **scan_rules.reading([b[4] for b in bars], p["turnover"], [b[2]/b[3]-1 for b in bars[-5:]], running), **setups.metrics(s, i))


class Screener:
    """Re-evaluate regular rules and report other sessions in separate columns.

    Both lists are read: the fixed one behind the themes, and the quarterly one the round plan trades.
    """
    def __init__(self, path, journal=None, updates=None, universe=None):
        self.path = path
        self.journal = journal
        self.updates = updates or Updates()
        self.universe = universe or Universe()
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.history = {}
        self.latest = self.bounce = None        # bounce: the rule of tools/bounce.py, read apart from the list
        self.progress = self.due = self.started = self.again = 0
        self.busy = False
        self.warning = ""
        if path.exists():
            try:
                self.latest = json.loads(path.read_bytes())
                clock = market.market_clock(time.time())
                self.latest["strategy"]["strongest"]        # results of an older version are not reused
                self.bounce = self.latest["bounce"]
                if ("themes" in self.latest and not self.latest["strategy"]["incomplete"]
                        and clock["phase"] == self.latest.get("phase") == "closed"
                        and self.latest["day"] == clock["day"] and all("pick" in r for r in self.latest["rows"]) and any("large" in r for r in self.latest["rows"])):
                    self.due = clock["boundary"] + 60
                if self.fresh(clock) and len(self.bounce.get("inverses", [])) == 2 and all("price" in r for r in self.bounce["rows"]):
                    self.again = math.inf
            except (KeyError, ValueError, OSError, TypeError, AttributeError):
                self.latest = self.bounce = None

    def read(self, name, clock):
        day = clock["day"]
        prior = self.history.get(name)
        same_day = prior and prior[0] == day
        if same_day and not clock["open"] and prior[2] >= clock["close"]+1200 and prior[3] >= clock["close"]:
            bars,stamp = prior[1],prior[3]
        else:
            bars,stamp = self.daily(name, day, prior[1] if same_day else None)
        values = [bars[k] for k in sorted(bars)]
        row = summarize(name, values, stamp, clock["open"])
        phase = clock["phase"]
        if phase != "regular":
            try:
                if phase == "night" and market.overnight.enabled():
                    extra = market.overnight.bars(name, clock, int(time.time()))
                    source = "Alpaca BOATS"
                else:
                    extra = market.candles(market.fetch(name, "5m", "1d", extended=True))
                    source = "Yahoo Finance"
                data = market.extra_series(extra, values, time.time(), source, summary=True)
                target = phase if phase != "closed" else "post"
                quote = data.get(target)
                if quote and quote["day"] == market.phase_day(clock, target):
                    quote["gap"] = round(100*(quote["price"]/row["ema"]-1), 2)
                    row["outer"] = quote
            except market.RateLimited:
                raise
            except (market.FeedError, market.overnight.Unavailable, KeyError, TypeError, ValueError, OSError):
                row["outerError"] = True
        return row

    def daily(self, name, day, saved):
        doc = market.fetch(name, "1d", "5d" if saved else "1y")
        meta = doc["meta"]
        stamp = meta.get("regularMarketTime")
        price = meta.get("regularMarketPrice")
        if not market.positive(stamp) or not market.positive(price) or str(market.day_of(stamp)) != day:
            # In the first quarter of an hour a quote of the last session is only late.
            quiet = market.positive(stamp) and time.time() >= max(stamp, market.session(date.fromisoformat(day))[0])+900
            raise market.FeedError(QUIET if quiet and str(market.day_of(stamp)) < day else "报价日期不符")
        # In the evening the source blanks the close of the last daily bar for a while. The quote still has it.
        quote = doc["indicators"]["quote"][0]
        if doc.get("timestamp") and str(market.day_of(doc["timestamp"][-1])) == day and quote["close"][-1] is None:
            quote["close"][-1] = price
        bars = dict(saved or {})
        for t, *values in market.candles(doc):
            d = str(market.day_of(t))
            if d <= day:
                bars[d] = (d, *values)
        if day not in bars:
            raise market.FeedError("缺当日日线")
        _, o, h, l, _, v = bars[day]
        high, low = meta.get("regularMarketDayHigh"), meta.get("regularMarketDayLow")
        bars[day] = (day, o, max(h, price, high if market.positive(high) else h),
                     min(l, price, low if market.positive(low) else l), price, meta.get("regularMarketVolume") or v)
        self.history[name] = (day, bars, int(time.time()), stamp)
        return bars, stamp

    def dips(self, clock, before):
        """The rule of tools/bounce.py after the last confirmed close. Without fresh data an index keeps its last, dated result."""
        day, result, read = clock["day"], {k: v for k, v in (before or {}).items() if k in ("rows", "idle", "short")}, {}
        rows, waiting, short = {r["index"]: r for r in result.get("rows", [])}, result.get("idle"), result.get("short")
        inverse = {r["index"]: r for r in (before or {}).get("inverses", [])}
        for index in bounce.PAIRS:
            time.sleep(.3)
            try:
                prior = self.history.get(index)
                read[index] = self.daily(index, day, prior[1] if prior and prior[0] == day else None)
            except market.RateLimited:
                raise
            except Exception as exc:            # whatever is wrong with one answer must not cost the other
                logging.warning("%s: %s", index, exc if isinstance(exc, market.FeedError) else repr(exc))
        stocks = [bars for name, (newest, bars, *_) in list(self.history.items()) if newest == day and name not in bounce.PAIRS]
        for index, (bars, stamp) in read.items():
            fund = bounce.PAIRS[index]
            days = [d for d in sorted(bars) if d < day or not clock["open"] and stamp >= clock["close"]]
            if len(days) < 31 or index in rows and days[-1] < rows[index]["day"]:
                continue
            # The source sometimes leaves a session empty, which would shift the rule by a day. The calendar decides.
            # Only an older gap that many stocks share was a closure nobody could plan for.
            lost, end = [], max(days[-1], strategy.previous(day))
            for a, b in zip(days[-16:], [*days[-15:], str(today.after(date.fromisoformat(end)))]):
                d = str(today.after(date.fromisoformat(a)))
                while d < b:
                    if d >= days[-3] or sum(d not in bars for bars in stocks) < 20:
                        lost.append(d)
                    d = str(today.after(date.fromisoformat(d)))
            if lost:
                logging.warning("%s: no bar for %s", index, ", ".join(lost))
                self.history.pop(index, None)           # the next try reads the whole year again
                continue
            closes = [bars[d][4] for d in days]
            rows[index] = dict(bounce.state(days, closes), index=index, fund=fund, next=str(today.after(date.fromisoformat(days[-1]))))
            rows[index]["price"] = self.last(fund, day, days[-1])
            bear = bounce.short(days, closes, index)
            failed = bounce.failed_rallies(closes)
            inverse[index] = dict(bear, next=rows[index]["next"], price=self.last(bear["fund"], day, days[-1]),
                                  failed=failed[-1], previousFailed=failed[-2])
            if index == bounce.IDLE:
                waiting = bounce.idle(days, closes)
                short = inverse[index]
        return dict(rows=[rows[i] for i in bounce.PAIRS if i in rows], idle=waiting, short=short, inverses=list(inverse.values()))

    def last(self, fund, day, wanted):
        """The close of the 3x fund on the day of the signal, only to say the level in a price the owner sees. The rule works without it."""
        time.sleep(.3)
        try:
            prior = self.history.get(fund)
            bars, _ = self.daily(fund, day, prior[1] if prior and prior[0] == day else None)
        except Exception as exc:
            logging.warning("%s: %s", fund, exc if isinstance(exc, market.FeedError) else repr(exc))
            return None
        return round(bars[wanted][4], 4) if wanted in bars else None

    def fresh(self, clock):
        """Do both index funds have the last close that counts now?"""
        rows = (self.bounce or {}).get("rows", [])
        return {r["index"] for r in rows if r["next" if clock["open"] else "day"] == clock["day"]} == set(bounce.PAIRS)

    def renew(self):
        """Read the two index funds. The list can fail without them, they can fail without the list, and each is tried again by itself."""
        clock = market.market_clock(time.time())
        try:
            found = self.dips(clock, self.bounce)
        except market.RateLimited:
            logging.warning("Waiting for the two ETF closes after rate limiting")
            found = self.bounce
        with self.lock:
            self.bounce = found
            self.again = math.inf if self.fresh(clock) else time.time()+900
            if self.latest:
                self.latest = dict(self.latest, bounce=found)
                self.save(self.latest)

    def save(self, result):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.replace(self.path)

    def request(self):
        with self.lock:
            if self.busy or time.time()-self.started < 180:
                return False
            self.due = 0
            self.wake.set()
            return True

    def stocks(self):
        return sorted(self.universe.names.union(today.NAMES))

    def snapshot(self):
        with self.lock:
            stocks, chosen = len(self.stocks()), self.universe.data
            return dict(total=stocks, scanTotal=stocks+len(setups.FUNDS),
                        list=dict(quarter=chosen["quarter"], size=len(chosen["names"]), added=len(chosen["added"]), dropped=len(chosen["dropped"])),
                        busy=self.busy, progress=self.progress, latest=self.latest, bounce=self.bounce,
                        chips=setups.chip_context((self.latest or {}).get("funds", [])),
                        due=int(self.due), retry=int(self.started+180), warning=self.warning)

    def outcome(self, symbol, day, trigger, floor):
        """What an order met in one finished session, or None until a scan has the confirmed close.

        The prices of an order are rounded to cents, so a miss by less than a cent does not count as one.
        """
        newest, bars, _, stamp = self.history.get(symbol) or (day, {}, 0, 0)
        if day in bars and (day < newest or stamp >= market.session(date.fromisoformat(day))[1]):
            return strategy.outcome(bars[day][2]+.01, bars[day][3]-.01, trigger, floor, True)
        review = (self.strategy() or {}).get("review") or {}        # after a restart only the saved result is left
        state = review.get("target") == day and review["candidates"].get(symbol, {}).get("state")
        return state if state in ("expired", "hit", "both") else None

    def large(self):
        """The most traded stocks with what their rule says, for the first card, the panel of a stock and the nightly line."""
        with self.lock:
            rows = (self.latest or {}).get("rows", [])
        return [dict(r["large"], symbol=r["symbol"], price=r["price"], above=(r.get("long") or 0) > 0) for r in rows if r.get("large")]

    def strategy(self):
        with self.lock:
            return (self.latest or {}).get("strategy")

    def behind(self, detail):
        """Which long conditions the stock under a leveraged fund misses. The fund's own chart can mislead."""
        fund = detail and detail.get("leveraged")
        if not fund:
            return None
        code = fund["stock"]
        with self.lock:
            latest = self.latest or {}
        row = next((r for r in latest.get("rows", []) if r["symbol"] == code), None)
        if not row:
            return dict(symbol=code)
        return dict(symbol=code, day=latest["day"], provisional=latest["provisional"], signal=row["signal"],
                    failed=[k for k in ("strong", "trend", "liquid", "touch", "rebound") if not row[k]])

    def focus(self, detail, clock, now):
        """Use the faster watch feed for current-day high/low, never for breadth."""
        with self.lock:
            latest = self.latest
        if not detail or not latest or not latest.get("strategy"):
            return None
        plan = latest["strategy"]["plan"]
        item = plan["candidates"].get(detail["symbol"])
        target = clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))
        if not item or target != plan["target"]:
            return None
        state = item["state"]
        if clock["open"]:
            state = "unknown"
            if detail.get("regularRange") and not market.stale(detail, clock, now):
                state = strategy.outcome(*detail["regularRange"], item["high"], item["low"], False)
        return dict(day=plan["day"], target=target, count=plan["count"],
                    high=item["high"], low=item["low"], state=state)

    def batch(self):
        try:
            self.scan()
        finally:
            self.renew()

    def scan(self):
        with self.lock:
            self.busy, self.started, self.progress = True, int(time.time()), 0
            self.warning = ""
        self.updates.publish("screen")
        clock = market.market_clock(self.started)
        day = clock["day"]
        rows, funds, missed = [], [], {}
        self.universe.refresh(day if clock["open"] else str(market.day_of(clock["nextOpen"])))
        listed, stocks = self.universe.names, self.stocks()
        universe = [*stocks, *setups.FUNDS]
        consecutive = 0
        # Only three concurrent downloads. Do not queue the whole list after a rate-limit response.
        with ThreadPoolExecutor(3) as pool:
            for i in range(0, len(universe), 3):
                if i:
                    time.sleep(.65)
                chunk = universe[i:i+3]
                tasks = {n: pool.submit(self.read, n, clock) for n in chunk}
                for name, future in tasks.items():
                    try:
                        (funds if name in setups.FUNDS else rows).append(future.result())
                        consecutive = 0
                    except market.RateLimited:
                        raise
                    except Exception as exc:
                        missed[name] = str(exc) if isinstance(exc, market.FeedError) else "数据异常"
                        consecutive += 1
                        if consecutive >= 12:
                            raise market.FeedError("连续读取失败，暂停扫描") from exc
                self.progress = i + len(chunk)
                self.updates.publish("progress")
        for name in [n for n, why in missed.items() if n in listed and why != SHORT]:      # one failed download must not cost a place
            time.sleep(.65)
            try:
                rows.append(self.read(name, clock))
                del missed[name]
            except market.RateLimited:
                break               # what was read so far is enough
            except Exception as exc:
                missed[name] = str(exc) if isinstance(exc, market.FeedError) else "数据异常"
        if len(rows) < .8 * len(stocks):
            raise market.FeedError(f"仅 {len(rows)} 只有效，未达到 80% 覆盖率")
        for rank, row in enumerate(sorted((r for r in rows if r["symbol"] in listed-scan_rules.TWICE), key=lambda r: -r.get("turnover", 0))[:scan_rules.LARGE], 1):
            newest, bars, _, stamp = self.history.get(row["symbol"]) or (day, {}, 0, 0)
            days = [d for d in sorted(bars) if d < day or not clock["open"] and stamp >= clock["close"]]
            if len(days) > 130:
                row["large"] = dict(scan_rules.large(days, [bars[d][4] for d in days]), rank=rank, next=str(today.after(date.fromisoformat(days[-1]))))
        rows.sort(key=lambda r: ({"look": 0, "soon": 1, None: 2}[r["signal"]], -r["gain"]))
        end = int(time.time())
        if market.market_clock(end)["phase"] != clock["phase"]:
            # A scan straddling the bell mixes two different trading sessions.
            with self.lock:
                self.due = end + 2
            return
        chosen = [r for r in rows if r["symbol"] in listed]
        observation = dict(strategy.evaluate(chosen, clock), strongest=strategy.strongest(chosen, clock), read=end)
        # Nobody can buy a stock that does not trade, so it holds nothing up. Many at once mean that the source is behind.
        quiet = [n for n, why in missed.items() if why == QUIET]
        known = {SHORT, QUIET} if len(quiet) <= 3 else {SHORT}
        observation["incomplete"] += sum(n in listed and why not in known for n, why in missed.items())
        for row in rows + funds:
            row.pop("_recent", None)
        for row in rows + funds:
            confirmed = not clock["open"] and row["asOf"] >= clock["close"]
            row["confirmed"] = confirmed
            if confirmed and self.journal:
                name = row["symbol"]
                history = self.history[name][1]
                self.journal.safely(self.journal.days, name, [history[d] for d in sorted(history)[-8:]],
                                    {day: row["side"]})
        result = dict(day=day, started=self.started, finished=end, rows=rows, phase=clock["phase"], bounce=self.bounce,
                      missing=missed, provisional=clock["open"], strategy=observation,
                      funds=funds, themes=setups.ranking([r for r in rows if r["symbol"] in today.NAMES]))
        with self.lock:
            self.latest = result
            self.due = clock["boundary"]+60
            if clock["phase"] != "closed" or (observation["incomplete"] and end < clock["close"]+3600):
                self.due = min(self.due, self.started+900)
        self.save(result)

    def run(self):
        while True:
            self.wake.wait(max(0, min(self.due-time.time(), 30)))
            self.wake.clear()
            if self.due > time.time():
                if self.again <= time.time():
                    try:
                        self.renew()
                    except Exception:
                        logging.exception("Could not renew the two ETF closes")
                        self.again = time.time()+900
                    self.updates.publish("screen")
                continue
            try:
                self.batch()
            except Exception as exc:
                logging.exception("Batch screen failed")
                with self.lock:
                    self.warning = str(exc) if isinstance(exc, market.FeedError) else "批量更新异常"
                    self.due = time.time()+900
            finally:
                with self.lock:
                    self.busy = False
                self.updates.publish("screen", "board", "journal")
