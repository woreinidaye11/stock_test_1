"""The record of what was named as the one purchase of an evening, and what it came to by its own rule.

A pick is written down once, before the opening. After that only prices decide: whether the order was filled, when the rule
sells, and the net result. It is the model's result with the costs of docs/cash-pick.md, not a fill at the broker.
"""
import json
import logging
import time
from datetime import date
from statistics import mean

import bounce
import breakout
import market
import strategy
import strength
import today

STOP = .20              # a single stock is sold at this loss without waiting for a close
COST = {"breakout": .001, "bounce": .001, "short": .001, "large": .002, "failure": .002}
INDEX = {"SOXL": "SMH", "TQQQ": "QQQ", "SQQQ": "QQQ", "SOXS": "SMH"}        # whose closes decide for a fund


def record(pick, day, now):
    """pick: kind, symbol, part, shares, step of tools/todo.py."""
    return dict({k: pick[k] for k in ("key", "kind", "symbol", "part", "shares", "step") if pick.get(k) is not None}, day=day, noted=int(now), state="planned")


def sells(kind, closes, held):
    """What the rule says after the last of these closes, with the position `held` sessions old."""
    average = mean(closes[-bounce.MEAN:])
    back = closes[-1] < average if kind == "short" else closes[-1] > average
    return back or held >= bounce.MOST


def advance(item, bars, index=None):
    """Bring one pick up to date. bars and index: {day: (open, high, low, close)}, the close is None while a session runs."""
    item = dict(item)
    if item["state"] in ("closed", "missed") or item["day"] not in bars:
        return item
    cost, days = COST[item["kind"]], sorted(d for d in bars if d >= item["day"])
    opening, high, _, close = bars[item["day"]]
    if item["state"] == "planned":
        if item["kind"] == "breakout":
            level = breakout.level(opening, item["step"])
            item["level"] = level
            if high >= level:
                item.update(state="open", paid=max(level, opening), bought=item["day"])
            elif close is not None:
                item["state"] = "missed"
        else:
            item.update(state="open", paid=opening, bought=item["day"])
            if item["kind"] == "large":
                item["stop"] = round(opening*(1-STOP), 2)
    if item["state"] not in ("open", "sell"):
        return item

    def close_out(day, price, why):
        item.update(state="closed", sold=round(price, 4), soldOn=day, net=round(price/item["paid"]-1-cost, 5), why=why)
        return item

    rule = index or bars
    for n, day in enumerate(days):
        o, h, low, c = bars[day]
        due = item.get("sellOn") == day
        if due:
            return close_out(day, o, "rule")
        if item.get("stop") and low <= item["stop"]:
            return close_out(day, min(o, item["stop"]) if n else item["stop"], "stop")
        if c is None or item.get("sellOn"):
            continue
        following = str(today.after(date.fromisoformat(day)))
        if item["kind"] == "breakout":
            item.update(state="sell", sellOn=following)
            continue
        closes = [rule[d][3] for d in sorted(rule) if d <= day and rule[d][3] is not None]
        if day in rule and rule[day][3] is not None and len(closes) >= bounce.MEAN and sells(item["kind"], closes, n+1):
            item.update(state="sell", sellOn=following)
    return item


def sessions(symbol, now, fetch=market.fetch):
    """Three months of days from the source. The running session has an opening, a high and a low, but no close yet."""
    data = fetch(symbol, "1d", "3mo")
    meta, rows = data["meta"], {}
    for t, o, h, low, c, _ in market.candles(data):
        rows[str(market.day_of(t))] = (o, h, low, c)
    stamp, clock = meta.get("regularMarketTime") or 0, market.market_clock(now)
    day = clock["day"]
    if day in rows:
        o, h, low, c = rows[day]
        high, bottom, price = (meta.get(k) for k in ("regularMarketDayHigh", "regularMarketDayLow", "regularMarketPrice"))
        done = not clock["open"] and stamp >= clock["close"]
        rows[day] = (o, max(h, high or h), min(low, bottom or low), (price or c) if done else None)
    return rows


class Picks:
    def __init__(self, local):
        self.path = local/"notify"/"picks.json"
        self.items = strength.read(self.path, [])

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        strength.save(self.path, self.items[-400:])

    def note(self, pick, day, now):
        """Only the first pick of a session counts, and only if it was named in time."""
        if any(i["day"] == day for i in self.items) or now > market.session(date.fromisoformat(day))[0]+600:
            return False
        self.items.append(record(pick, day, now))
        self.save()
        return True

    def update(self, now, fetch=market.fetch):
        changed = False
        for n, item in enumerate(self.items):
            if item["state"] in ("closed", "missed") or now < market.session(date.fromisoformat(item["day"]))[0]:
                continue
            try:
                index = INDEX.get(item["symbol"]) if item["kind"] in ("bounce", "short") else None
                fresh = advance(item, sessions(item["symbol"], now, fetch), index and sessions(index, now, fetch))
            except (market.FeedError, LookupError, TypeError, ValueError) as exc:
                logging.warning("Pick %s: %s", item["symbol"], exc)
                continue
            if fresh != item:
                self.items[n], changed = fresh, True
        if changed:
            self.save()
        return changed

    def of(self, day):
        return next((i for i in self.items if i["day"] == day), None)

    def held(self):
        return [i for i in self.items if i["state"] in ("open", "sell")]

    def closed_on(self, day):
        return [i for i in self.items if i["state"] == "closed" and i.get("soldOn") == day]

    def due(self, day):
        """To be sold at the opening of this session."""
        return [i for i in self.items if i["state"] == "sell" and i.get("sellOn") == day]

    def view(self):
        done = [i for i in self.items if i["state"] == "closed"]
        return dict(rows=self.items[-60:][::-1], closed=len(done), won=sum(i["net"] > 0 for i in done),
                    mean=round(mean(i["net"] for i in done), 5) if done else None,
                    account=round(sum(i["net"]*i.get("part", 0) for i in done), 5) if done else None)
