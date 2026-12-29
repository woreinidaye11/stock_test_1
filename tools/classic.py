"""The "RSI 25" of Connors and Alvarez (High Probability ETF Trading, 2009) on seven US markets, for money the dip rule leaves free.

After a close above its 200-day average with a 4-day RSI under 25, the 3x fund on a market is bought at the next open.
It is sold at the open after the RSI has closed over 55. One thing is added to the book: it is also sold after a close more
than 3% under the 200-day average. That kept the share of wins and the average profit and halved the worst loss.
A trade uses a quarter of the account, at most two run at once, and the dip rule of tools/bounce.py comes first.
tools/classic_study.py replays it with the functions here. The dashboard sends no orders.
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

PAIRS = {"SPY": "UPRO", "DIA": "UDOW", "IWM": "TNA", "XLK": "TECL", "XLF": "FAS", "XLE": "ERX", "XBI": "LABU"}
PERIOD, LOW, HIGH = 4, 25, 55
TREND, ROOM = 200, .03      # the long average, and how far under it a trade is given up
SHARE, MOST = .25, 2        # of the account in each trade, and trades at the same time


def moves(closes):
    """Average gain and loss with Wilder's smoothing, after every close."""
    up = down = 0.
    result = [(0., 0.)]
    for a, b in zip(closes, closes[1:]):
        up, down = ((PERIOD-1)*up+max(b-a, 0))/PERIOD, ((PERIOD-1)*down+max(a-b, 0))/PERIOD
        result.append((up, down))
    return result


def rsi(closes):
    return [100*u/(u+d) if u+d else 50. for u, d in moves(closes)]


def averages(closes):
    """The 200-day average after every close, None before there is one."""
    total, result = 0., []
    for i, x in enumerate(closes):
        total += x-(closes[i-TREND] if i >= TREND else 0)
        result.append(total/TREND if i >= TREND-1 else None)
    return result


def action(price, average, value, held):
    if held:
        return "sell" if value > HIGH or price < average*(1-ROOM) else "hold"
    return "buy" if price > average and value < LOW else "wait"


def follow(closes):
    """The decision after every close, and how many sessions a position had lasted by then."""
    values, means, held, steps = rsi(closes), averages(closes), 0, []
    for price, average, value in zip(closes, means, values):
        result = action(price, average, value, held) if average else "wait"
        steps.append((result, held))
        held = held+1 if result == "hold" else 1 if result == "buy" else 0
    return steps


def levels(closes):
    """Closing prices that would change something next time: buy under, sell over, give up under."""
    up, down = moves(closes)[-1]
    last, before = closes[-1], sum(closes[-TREND+1:])
    over = lambda limit: (last+(limit*down-(100-limit)*up)*(PERIOD-1)/(100-limit) if limit*down > (100-limit)*up else
                          last-((100-limit)*up-limit*down)*(PERIOD-1)/limit)        # where the RSI is exactly at the limit
    floor = before/(TREND-1)            # a close here is its own 200-day average
    return dict(buy=over(LOW), floor=floor, sell=over(HIGH), quit=(1-ROOM)*before/(TREND-(1-ROOM)))


def state(days, closes):
    """Everything the page shows about one market, after its last confirmed close."""
    steps = follow(closes)
    act, held = steps[-1]
    average, level = averages(closes)[-1], levels(closes)
    result = dict(day=days[-1], close=round(closes[-1], 2), rsi=round(rsi(closes)[-1], 1), average=round(average, 2), action=act, held=held,
                  above=closes[-1] > average)
    if act == "wait":
        cents = math.ceil(100*level["buy"]-1e-6)/100-.01        # the highest whole cent under the limit
        if cents > level["floor"]:
            result.update(buyAt=round(cents, 2), change=round(100*(cents/closes[-1]-1), 1))
    elif act != "sell":
        result.update(sellAbove=round(level["sell"], 2), sellBelow=round(level["quit"], 2))
    if act in ("hold", "sell"):
        result["bought"] = days[-held]
    return result


class Classic:
    """Reads the seven markets once after every close, apart from the owner's list."""
    def __init__(self, path, updates=None):
        self.path = path
        self.updates = updates or Updates()
        self.rows, self.warning, self.again = {}, "", {}
        if path.exists():
            try:
                self.rows = {n: r for n, r in json.loads(path.read_bytes()).items() if n in PAIRS and r["action"] and r["next"]}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                logging.exception("Cannot load the classic rule, it is read again")

    @staticmethod
    def settled(now):
        """The last session whose close no longer changes."""
        clock = market.market_clock(now)
        return clock["day"] if not clock["open"] and now >= clock["close"]+900 else strategy.previous(clock["day"])

    def read(self, name, day, now):
        doc = market.fetch(name, "1d", "2y")
        stamp, price = doc["meta"].get("regularMarketTime"), doc["meta"].get("regularMarketPrice")
        closes = {str(market.day_of(b[0])): b[4] for b in market.candles(doc)}
        if market.positive(stamp) and market.positive(price) and str(market.day_of(stamp)) == day and stamp >= market.session(date.fromisoformat(day))[1]:
            closes[day] = price
        days = [d for d in sorted(closes) if d <= day]
        if len(days) < TREND+50 or days[-1] != day:
            raise market.FeedError("缺少最近一次收盘价")
        for a, b in zip(days[-15:], days[-14:]):
            if str(today.after(date.fromisoformat(a))) != b:
                raise market.FeedError(f"缺少 {a} 之后的收盘价")
        return dict(state(days, [closes[d] for d in days]), next=str(today.after(date.fromisoformat(day))), read=now)

    def step(self, now):
        """Reads what is missing. Returns the seconds until the next look."""
        day, failed = self.settled(now), []
        for name in PAIRS:
            if self.rows.get(name, {}).get("day") == day:
                continue
            if self.again.get(name, 0) <= now:
                try:
                    self.rows = {**self.rows, name: self.read(name, day, now)}
                    self.again.pop(name, None)
                    temp = self.path.with_suffix(".tmp")
                    temp.write_text(json.dumps(self.rows, allow_nan=False), encoding="utf-8")
                    temp.replace(self.path)
                    self.updates.publish("board")
                except market.RateLimited:
                    self.again = dict.fromkeys(PAIRS, now+900)
                    failed.append(name)
                    break
                except market.FeedError as exc:
                    logging.warning("%s: %s", name, exc)
                    self.again[name] = now+600
                time.sleep(.6)
            if self.rows.get(name, {}).get("day") != day:
                failed.append(name)
        self.warning = "、".join(failed)
        return 60 if failed else 300

    def run(self):
        while True:
            pause = 60
            try:
                pause = self.step(int(time.time()))
            except Exception:
                logging.exception("Classic rule suspended for a minute")
            time.sleep(pause)

    def view(self, now):
        day = self.settled(now)
        order = {"sell": 0, "buy": 1, "hold": 2, "wait": 3}
        rows = [dict(r, index=n, fund=PAIRS[n]) for n, r in self.rows.items() if r["day"] == day]
        rows.sort(key=lambda r: (order[r["action"]], r["rsi"] if r["action"] == "buy" else -r["change"] if "change" in r else 999, r["index"]))
        return dict(day=day, rows=rows, missing=[n for n in PAIRS if self.rows.get(n, {}).get("day") != day], share=SHARE, most=MOST)
