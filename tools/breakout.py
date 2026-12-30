"""Larry Williams' volatility breakout on fast 3x funds, one night at a time.

Only after a close under the close before. At the next session a buy stop waits at the opening price plus half of the
last session's range, until the close. If the fund trades there it is bought, and it is sold at the following opening,
whatever it stands at. The entry is the one of his 1999 book, Long-Term Secrets to Short-Term Trading. Waiting for a
lower close is the only thing added. A quarter of the account per fund, from money the dip rule of tools/bounce.py leaves
free. There is no stop: on ten years of minutes a stop on the first evening cost more than it saved.
TQQQ joins with half of that while QQQ is not over its 200-day average. Only then did it earn enough (docs/breakout.md).

The order needs nobody at the screen. Breakouts after the first two hours earned less than the early ones but still
earned, so it is not taken back when the owner goes to bed (docs/improve.md). Three other conditions are only watched,
for the first two hours. The dashboard never sends or cancels orders.
"""
from datetime import date
import json
import logging
import math
import threading
import time

import bounce
import entry_timing
import market
import strategy
import today
from updates import Updates

FUNDS = ("SOXL", "LABU")
EXTRA = ("TQQQ",)            # only in a weak market, and with half of the share
PART = .5                   # of the last session's range, on top of the opening price
SHARE = .25                 # of the account in each fund
COST = {"SOXL": .001, "TQQQ": .001}     # buying and selling together
WIDER = .002                # for a fund with less trading
WINDOW = 120                # minutes from the opening in which the three other conditions are watched
TRIALS = ("hold5", "range15", "reclaim")
READY = 900                 # seconds after a close until its prices no longer change
FRESH = 180                 # seconds the running price may be old. LABU has minutes without a trade
SEEN = 240                  # a breakout noticed later than this was found after a restart and does not count


def cost(fund):
    return COST.get(fund, WIDER)


def distance(before, high, low, close):
    """What the order waits above the next opening price, or None when the close was not lower than the one before."""
    return PART*(high-low) if close < before else None


def level(opening, step):
    """Stop price of the order in whole cents, never under the rule's."""
    return math.ceil(round(100*(opening+step), 4))/100


def sessions(symbol, last, period):
    """{day: (high, low, close)}, with the last finished session and the one before it."""
    data = market.fetch(symbol, "1d", period)
    meta = data["meta"]
    rows = {str(market.day_of(b[0])): b[2:5] for b in market.candles(data)}
    stamp, prices = meta.get("regularMarketTime"), [meta.get(k) for k in ("regularMarketDayHigh", "regularMarketDayLow", "regularMarketPrice")]
    # In the evening the source leaves the last daily bar empty. The quote still has it.
    if last not in rows and market.positive(stamp) and str(market.day_of(stamp)) == last and all(map(market.positive, prices)) \
            and stamp >= market.session(date.fromisoformat(last))[1] and prices[1] <= prices[2] <= prices[0]:
        rows[last] = prices
    if last not in rows or strategy.previous(last) not in rows:
        raise market.FeedError(f"缺少 {symbol} 最近两次收盘的价格")
    return rows


def weak(last):
    """Was QQQ not over its 200-day average at this close?"""
    rows = sessions(bounce.IDLE, last, "1y")
    closes = [rows[d][2] for d in sorted(rows) if d <= last]
    if len(closes) < bounce.TREND:
        raise market.FeedError(f"缺少 {bounce.IDLE} 的 200 日均线")
    return not bounce.rising(closes)[-1]


def reached(bars, price):
    """(time, price paid) of the first minute that trades there. A fund that opens above it is bought at that price."""
    return next(((b[0], max(b[1], price)) for b in bars if b[2] >= price), None)


def entries(bars, width, previous, step):
    """Threshold orders pay gaps. Decisions on bar closes must wait for a subsequent open."""
    opening = bars[0][1]
    target = level(opening, step)
    ordered = [bars[i] for i in sorted(bars)]
    hit = reached(ordered, target)
    result = {}
    if hit:
        result["all_day"] = hit
        if hit[0] < WINDOW:
            result["early"] = hit
            if hit[0] >= width:
                result["delay"] = hit
    if width == 60:
        return result  # hourly data supports only comparisons of the two stop-order windows
    if all(i in bars for i in range(0, 15, width)):
        trigger = level(max(bars[i][2] for i in range(0, 15, width)), .01)
        orb = reached([b for b in ordered if 15 <= b[0] < WINDOW], trigger)
        if orb:
            result["range15"] = orb
    amount = volume = 0.
    below = None
    for m, _, h, low, c, v in ordered:
        end = m+width
        if end >= WINDOW:
            break
        volume += v
        amount += v*(h+low+c)/3
        if not volume or end % 5 or not all(j in bars for j in range(end-5, end, width)):
            continue
        vwap = amount/volume
        if end in bars and c > vwap:
            paid = (end, bars[end][1])
            if c >= target:
                result.setdefault("hold5", paid)
            if end == 30 and c > previous:
                result["momentum30"] = paid
            if below == end-5 and c > opening:
                result.setdefault("reclaim", paid)
        below = end if c < vwap and c < opening else None
    return result


def settled(now):
    """The last session with final prices."""
    clock = market.market_clock(now)
    return clock["day"] if not clock["open"] and now >= clock["close"]+READY else strategy.previous(clock["day"])


def sale(item):
    """The session at whose opening it is sold."""
    return str(today.after(date.fromisoformat(item["day"])))


def due(item, now):
    """The session whose minutes are needed now: its own until nothing more can happen there, then the one of the sale."""
    if not item["step"] or item.get("over"):
        return None
    pending = "hit" in item or item.get("trials")
    day = sale(item) if pending and item.get("finished", True) else item["day"]
    return day if now >= market.session(date.fromisoformat(day))[0] else None


class Breakout:
    """Reads its funds by itself: the plan after a close, the opening price and the breakout while a session runs."""
    funds, trials, share, cost = (FUNDS[0], *EXTRA, *FUNDS[1:]), TRIALS, SHARE, staticmethod(cost)

    def __init__(self, path, updates=None):
        self.path = path
        self.updates = updates or Updates()
        self.lock = threading.Lock()
        self.items, self.failed, self.warning = {f: {} for f in self.funds}, False, ""
        self.running = {}           # last price and average price of the day, while an order waits
        if path.exists():
            try:
                saved = json.loads(path.read_bytes())
                self.items = {f: {d: x for d, x in saved.get(f, {}).items() if x["day"] == d and x["fund"] == f and "step" in x}
                              for f in self.funds or saved}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.failed = True          # do not overwrite what cannot be read
                logging.exception("Cannot load the breakout records")

    def save(self, item):
        with self.lock:
            rows = {**self.items.get(item["fund"], {}), item["day"]: item}
            self.items = {**self.items, item["fund"]: {d: rows[d] for d in sorted(rows)[-250:]}}
            if not self.failed:
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(self.items, allow_nan=False), encoding="utf-8")
                temp.replace(self.path)
        self.updates.publish("board")

    def prepare(self, fund, last, now):
        """The order for the session after this close."""
        rows, before = sessions(fund, last, "1mo"), strategy.previous(last)
        high, low, close = rows[last]
        step, days, day = distance(rows[before][2], high, low, close), 0, last
        while strategy.previous(day) in rows and rows[day][2] < rows[strategy.previous(day)][2]:
            days, day = days+1, strategy.previous(day)
        calm = bool(step) and fund in EXTRA and not weak(last)
        return dict(fund=fund, day=str(today.after(date.fromisoformat(last))), last=last, close=round(close, 4), before=round(rows[before][2], 4),
                    step=None if calm else step and round(step, 4), fell=days, seen=now, **(dict(calm=True) if calm else {}))

    def watch_window(self, item, start, now, prints):
        """The order works until the close, the other conditions for two hours. A late restart may reconstruct a breakout, never a new order."""
        close, early = market.session(date.fromisoformat(item["day"]))[1], start+WINDOW*60
        bars = {}
        for t, o, h, low, c, v in prints:
            if not start <= t < close or t > now or not v or (t-start) % 60:
                continue
            m = (t-start)//60
            bars[m] = (m, o, h, low, c, v)
        if 0 in bars:
            opening = bars[0][1]
            if "level" not in item:
                item.update(opening=round(opening, 4), level=level(opening, item["step"]))
            last, volume = bars[max(bars)], sum(b[5] for b in bars.values())
            self.running[item["fund"]] = dict(day=item["day"], time=min(now, start+(last[0]+1)*60), price=round(last[4], 4),
                average=round(sum((b[2]+b[3]+b[4])/3*b[5] for b in bars.values())/volume, 4))
            signals = entries(bars, 1, item["close"], item["step"])
            if "all_day" in signals and "hit" not in item:
                minute, paid = signals["all_day"]
                item.update(hit=start+60*minute, paid=round(paid, 4), detected=now)
            if "hit" in item and item["hit"] < early:
                # Benchmark theoretical fills from the trigger minute, never the delayed receipt time.
                prior = item.get("timing", {})
                alternatives = entry_timing.decision(bars, (item["hit"]-start)//60,
                                                     item["level"], (now-start)//60, WINDOW)
                item["timing"] = {key: prior[key] if prior.get(key, {}).get("state") == "filled" else result
                                  for key, result in alternatives.items()}
            trials = dict(item.get("trials", {}))
            for name in self.trials:
                if name not in signals or name in trials:
                    continue
                minute, paid = signals[name]
                trials[name] = dict(time=start+minute*60, paid=round(paid, 4), detected=now)
            if trials:
                item["trials"] = trials
            if "rangeLevel" not in item and all(i in bars for i in range(15)) and now >= start+900:
                item["rangeLevel"] = level(max(bars[i][2] for i in range(15)), .01)
        # Allow the last minute to arrive. LABU often has no trade in it, so do not wait for it for ever.
        def through(end):
            return now >= end+60 and 0 in bars and (end-start)//60-1 in bars or now >= end+600
        item["finished"] = through(close) or "hit" in item and through(early)
        if item["finished"] and "hit" not in item and not item.get("trials"):
            item["over"] = True

    def follow(self, fund, now):
        """Use one request for the running session and any unsettled observations."""
        waiting = {x["day"]: d for x in self.items[fund].values() if (d := due(x, now))}
        if not waiting:
            return
        running = market.market_clock(now)["day"]
        days = {}
        for b in market.candles(market.fetch(fund, "1m", "1d" if set(waiting.values()) == {running} else "5d")):
            if b[0] <= now:
                days.setdefault(str(market.day_of(b[0])), []).append(b)
        for day in sorted(waiting):
            old = self.items[fund][day]
            item = dict(old)
            if day == waiting[day]:
                start = market.session(date.fromisoformat(day))[0]
                self.watch_window(item, start, now, days.get(day, []))
            if "hit" in item or item.get("trials"):
                opened = market.session(date.fromisoformat(sale(item)))[0]
                first = next((b for b in days.get(sale(item), []) if opened <= b[0] < opened+300), None)
                if first:
                    sold = first[1]
                    if "hit" in item:
                        item.update(sold=round(sold, 4), net=round(sold/item["paid"]-1-self.cost(fund), 6))
                        if item.get("timing"):
                            item["timing"] = {k: dict(r, net=round(sold/r["price"]-1-self.cost(fund), 6))
                                              if r["state"] == "filled" else r for k, r in item["timing"].items()}
                    if item.get("trials"):
                        item["trials"] = {name: dict(r, sold=round(sold, 4), net=round(sold/r["paid"]-1-self.cost(fund), 6))
                                          for name, r in item["trials"].items()}
                    item["over"] = True
                elif now >= opened+5*86400:
                    item["over"] = True
            if item != old:
                self.save(item)

    def step(self, now):
        """Whatever is due. Returns the seconds until the next look."""
        last, clock = settled(now), market.market_clock(now)
        day = str(today.after(date.fromisoformat(last)))
        for fund in self.funds:
            if day not in self.items[fund]:
                self.save(self.prepare(fund, last, now))
            self.follow(fund, now)
        return self.pause(now, clock)

    def pause(self, now, clock):
        rows = [x for group in self.items.values() for x in group.values() if due(x, now)]
        if clock["open"]:
            start = market.session(date.fromisoformat(clock["day"]))[0]
            soon = now < start+900 and any("hit" in x or "level" not in x for x in rows)        # the opening price is still missing
            watched = now < start+WINDOW*60 and any("hit" not in x for x in rows)       # the hours the owner sits in front of it
            return min(clock["close"]-now+61, 10 if soon else 20 if watched else 60 if rows else 600)
        if rows:
            return 60 if now < clock["close"]+3600 else 900
        return max(5, min(600, clock["nextOpen"]-now+5, clock["close"]+READY-now+5 if now < clock["close"]+READY else 600))

    def run(self):
        while True:
            pause = 60
            try:
                pause = self.step(int(time.time()))
                self.warning = ""
            except market.FeedError as exc:
                pause, self.warning = 120 if isinstance(exc, market.RateLimited) else 20, str(exc)
            except Exception:
                logging.exception("Breakout rule suspended for a minute")
                self.warning = "计算出错，一分钟后重试"
            time.sleep(pause)

    def shown(self, day):
        """Names on the page for this session."""
        return self.funds

    def view(self, now, busy=None):
        """For the page: tonight's orders, and what was bought last night. busy says what already uses the account."""
        clock = market.market_clock(now)
        day = clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))
        start, close = market.session(date.fromisoformat(day))
        with self.lock:
            items = self.items
        rows, funds = [], self.shown(day)
        for fund in funds:
            item = items[fund].get(day)
            state = ("loading" if not item else "none" if not item["step"] else "hit" if "hit" in item else
                     "before" if now < start else "opening" if "level" not in item else "waiting")
            held = next((x for x in items[fund].values() if sale(x) == day and "hit" in x), None)
            live = self.running.get(fund)
            rows.append(dict(item or dict(fund=fund), half=fund in EXTRA, state=state, late=bool(item) and item["seen"] >= start, held=held,
                             live=live if live and live["day"] == day and 0 <= now-live["time"] <= FRESH else None))
        past, study = [], {}
        for f in items:
            results = {key: [] for key in ("early", *self.trials)}
            for x in items[f].values():
                opening = market.session(date.fromisoformat(x["day"]))[0]
                if x["seen"] >= opening or x.get("rank"):
                    continue
                if "net" in x and x.get("detected", x["hit"])-x["hit"] <= SEEN:
                    past.append(x)
                    results["early"].append(x["net"])
                for key, row in x.get("trials", {}).items():
                    if key in results and "net" in row and row["detected"]-row["time"] <= SEEN:
                        results[key].append(row["net"])
            study[f] = {k: dict(count=len(v), won=sum(x>0 for x in v), mean=round(sum(v)/len(v), 6) if v else None)
                        for k, v in results.items()}
        account = 1.
        returns = {}
        for x in past:
            returns[x["day"]] = returns.get(x["day"], 0)+self.share*x["net"]/(2 if x["fund"] in EXTRA else 1)
        for net in returns.values():
            account *= 1+net
        return dict(day=day, open=clock["open"], start=start, early=start+WINDOW*60, close=close, sale=sale(dict(day=day)),
                    next=market.session(today.after(date.fromisoformat(day)))[0],
                    rows=rows, share=self.share, busy=busy, study=study,
                    warning=self.warning or ("本机记录读取失败，不再保存" if self.failed else ""),
                    record=dict(trades=len(past), won=sum(x["net"] > 0 for x in past), account=round(account-1, 6)))
