"""Larry Williams' volatility breakout on two fast 3x funds, one night at a time.

Only after a close under the close before. At the next session a buy stop waits at the opening price plus half of the
last session's range. If the fund trades there it is bought, and it is sold at the opening of the session after,
whatever it stands at. The entry is the one of his 1999 book, Long-Term Secrets to Short-Term Trading. Waiting for a
lower close is the only thing added. A quarter of the account per fund, from money the dip rule of tools/bounce.py leaves
free. There is no stop: on ten years of minutes a stop on the first evening cost more than it saved.

tools/breakout_study.py replays the rule with the functions here. The dashboard sends no orders.
"""
from datetime import date
import json
import logging
import math
import threading
import time

import market
import strategy
import today
from updates import Updates

FUNDS = ("SOXL", "LABU")
PART = .5                   # of the last session's range, on top of the opening price
SHARE = .25                 # of the account in each fund
COST = {"SOXL": .001}       # buying and selling together
WIDER = .002                # for a fund with less trading
READY = 900                 # seconds after a close until its prices no longer change


def cost(fund):
    return COST.get(fund, WIDER)


def distance(before, high, low, close):
    """What the order waits above the next opening price, or None when the close was not lower than the one before."""
    return PART*(high-low) if close < before else None


def level(opening, step):
    """Stop price of the order in whole cents, never under the rule's."""
    return math.ceil(round(100*(opening+step), 4))/100


def reached(bars, price):
    """(time, price paid) of the first minute that trades there. A fund that opens above it is bought at that price."""
    return next(((b[0], max(b[1], price)) for b in bars if b[2] >= price), None)


def settled(now):
    """The last session with final prices."""
    clock = market.market_clock(now)
    return clock["day"] if not clock["open"] and now >= clock["close"]+READY else strategy.previous(clock["day"])


def sale(item):
    """The session at whose opening it is sold."""
    return str(today.after(date.fromisoformat(item["day"])))


def due(item, now):
    """The session whose minutes this order needs now, if any: its own until the breakout, then the one of the sale."""
    if not item["step"] or item.get("over"):
        return None
    day = sale(item) if "hit" in item else item["day"]
    return day if now >= market.session(date.fromisoformat(day))[0] else None


class Breakout:
    """Reads the two funds by itself: the plan after a close, the opening price and the breakout while a session runs."""
    def __init__(self, path, updates=None):
        self.path = path
        self.updates = updates or Updates()
        self.lock = threading.Lock()
        self.items, self.failed, self.warning = {f: {} for f in FUNDS}, False, ""
        self.running = {}           # last price and average price of the day, while an order waits
        if path.exists():
            try:
                saved = json.loads(path.read_bytes())
                self.items = {f: {d: x for d, x in saved.get(f, {}).items() if x["day"] == d and x["fund"] == f and "step" in x} for f in FUNDS}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.failed = True          # do not overwrite what cannot be read
                logging.exception("Cannot load the breakout records")

    def save(self, item):
        with self.lock:
            rows = {**self.items[item["fund"]], item["day"]: item}
            self.items = {**self.items, item["fund"]: {d: rows[d] for d in sorted(rows)[-250:]}}
            if not self.failed:
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(self.items, allow_nan=False), encoding="utf-8")
                temp.replace(self.path)
        self.updates.publish("board")

    def prepare(self, fund, last, now):
        """The order for the session after this close."""
        data = market.fetch(fund, "1d", "1mo")
        meta = data["meta"]
        rows = {str(market.day_of(b[0])): b[2:5] for b in market.candles(data)}
        stamp, prices = meta.get("regularMarketTime"), [meta.get(k) for k in ("regularMarketDayHigh", "regularMarketDayLow", "regularMarketPrice")]
        # In the evening the source leaves the last daily bar empty. The quote still has it.
        if last not in rows and market.positive(stamp) and str(market.day_of(stamp)) == last and all(map(market.positive, prices)) \
                and stamp >= market.session(date.fromisoformat(last))[1] and prices[1] <= prices[2] <= prices[0]:
            rows[last] = prices
        before = strategy.previous(last)
        if last not in rows or before not in rows:
            raise market.FeedError(f"缺少 {fund} 最近两次收盘的价格")
        high, low, close = rows[last]
        step, days, day = distance(rows[before][2], high, low, close), 0, last
        while strategy.previous(day) in rows and rows[day][2] < rows[strategy.previous(day)][2]:
            days, day = days+1, strategy.previous(day)
        return dict(fund=fund, day=str(today.after(date.fromisoformat(last))), last=last, close=round(close, 4), before=round(rows[before][2], 4),
                    step=step and round(step, 4), fell=days, seen=now)

    def follow(self, fund, now):
        """Opening price, breakout and sale of the orders that are due. One request, or none."""
        waiting = {x["day"]: due(x, now) for x in self.items[fund].values() if due(x, now)}
        if not waiting:
            return
        running = market.market_clock(now)["day"]
        days = {}
        for b in market.candles(market.fetch(fund, "1m", "1d" if set(waiting.values()) == {running} else "5d")):
            days.setdefault(str(market.day_of(b[0])), []).append(b)
        for day in sorted(waiting):
            old = self.items[fund][day]
            item, (start, close) = dict(old), market.session(date.fromisoformat(day))
            bars = [b for b in days.get(day, []) if start <= b[0] < close]
            if "level" not in item and bars and bars[0][0] < start+300:
                item.update(opening=round(bars[0][1], 4), level=level(bars[0][1], item["step"]))
            volume = sum(b[5] for b in bars)
            if day == running and volume:
                self.running[fund] = dict(day=day, time=bars[-1][0]+60, price=round(bars[-1][4], 4),
                                          average=round(sum((b[2]+b[3]+b[4])/3*b[5] for b in bars)/volume, 4))
            if "level" in item and "hit" not in item:
                found = reached(bars, item["level"])
                if found:
                    item.update(hit=found[0], paid=round(found[1], 4))
            if "hit" in item:
                opened = market.session(date.fromisoformat(sale(item)))[0]
                first = next((b for b in days.get(sale(item), []) if opened <= b[0] < opened+300), None)
                if first:
                    item.update(sold=round(first[1], 4), net=round(first[1]/item["paid"]-1-cost(fund), 6), over=True)
                elif now >= opened+5*86400:
                    item["over"] = True         # the source keeps minutes for a few days only
            elif now >= close+60 and (bars and bars[-1][0] >= close-600 or now >= close+5*86400):
                item["over"] = True
            if item != old:
                self.save(item)

    def step(self, now):
        """Whatever is due. Returns the seconds until the next look."""
        last, clock = settled(now), market.market_clock(now)
        day = str(today.after(date.fromisoformat(last)))
        for fund in FUNDS:
            if day not in self.items[fund]:
                self.save(self.prepare(fund, last, now))
            self.follow(fund, now)
        rows = [x for f in FUNDS for x in self.items[f].values() if due(x, now)]
        if clock["open"]:
            start = market.session(date.fromisoformat(clock["day"]))[0]
            soon = now < start+900 and any("hit" in x or "level" not in x for x in rows)        # the opening price is still missing
            return min(clock["close"]-now+61, 10 if soon else 60 if rows else 600)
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

    def view(self, now, busy=None):
        """For the page: tonight's orders, and what was bought last night. busy says what already uses the account."""
        clock = market.market_clock(now)
        day = clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))
        start, close = market.session(date.fromisoformat(day))
        with self.lock:
            items = self.items
        rows = []
        for fund in FUNDS:
            item = items[fund].get(day)
            state = ("loading" if not item else "none" if not item["step"] else "hit" if "hit" in item else
                     "before" if now < start else "opening" if "level" not in item else "waiting")
            held = next((x for x in items[fund].values() if sale(x) == day and "hit" in x), None)
            live = self.running.get(fund)
            rows.append(dict(item or dict(fund=fund), state=state, late=bool(item) and item["seen"] > start, held=held,
                             live=live if live and state == "waiting" and live["day"] == day and now-live["time"] <= 240 else None))
        past = [x for f in FUNDS for x in items[f].values() if "net" in x and x["seen"] < market.session(date.fromisoformat(x["day"]))[0]]
        account = 1.
        for x in past:
            account *= 1+SHARE*x["net"]
        return dict(day=day, open=clock["open"], start=start, close=close, sale=sale(dict(day=day)), rows=rows, share=SHARE, busy=busy,
                    warning=self.warning or ("本机记录读取失败，不再保存" if self.failed else ""),
                    record=dict(trades=len(past), won=sum(x["net"] > 0 for x in past), account=round(account-1, 6)))
