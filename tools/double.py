"""One bold trade: double the account with SOXL after a crash of the chip stocks, or lose about 15% of it.

After a crash a market moves so much that a 3x fund can double within months. On 26 markets since 1999 the plan below doubled
the account in about one try of six at such times, in one of twenty at others, and lost about 15% in most of the rest
(docs/double.md). It is a gamble with a small edge, never a steady income.

Half of the account buys SOXL at an opening. After a close that puts the account 10% up, the rest follows at the next opening.
Two orders rest with the broker all the time: a limit sale where the account has doubled and a stop where it has lost 15%.
After half a year it is sold whatever it stands at. "full" puts everything in at once and stops at -30%: twice the chance, twice the loss.
The breadth signal of breadth.py marks the rare days on which "full" did best.

tools/double_study.py replays the plan with the functions here. The dashboard keeps what the owner typed in .kantu-local and
sends no orders.
"""
from datetime import date
import json
import logging
from statistics import pstdev
import threading
import time

import breadth
import market
import plan
import strategy
import today
from updates import Updates

FUND, INDEX = "SOXL", "SMH"
FALL, SPAN, YEAR = .30, 63, 252     # within the last 63 sessions the index closed this far under its highest close of a year
MOVE, DAYS = .03, 20                # and it still moves this much a day, by the standard deviation of 20 changes
GOAL, SESSIONS = 1., 126
WAYS = {"half": dict(first=.5, add=.10, stop=.15), "full": dict(first=1., add=None, stop=.30)}
TRIES = 2                           # losses in a row after which the page advises to stop
READY = 900                         # seconds after a close until its prices no longer change


def weather(closes):
    """Is this one of the times the plan was made for? Needs a year and a quarter of closes, oldest first."""
    if len(closes) < YEAR+SPAN+1:
        return None
    fall = min(closes[i]/max(closes[i-YEAR+1:i+1])-1 for i in range(len(closes)-SPAN-1, len(closes)))
    recent = closes[-DAYS-1:]
    move = pstdev(b/a-1 for a, b in zip(recent, recent[1:]))
    return dict(fall=round(fall, 4), move=round(move, 4), fit=fall <= -FALL and move >= MOVE)


def levels(start, fills, way="half"):
    """Prices of the fund at which the account has doubled, has lost its limit, and earns the second purchase."""
    shares, cash = sum(f["shares"] for f in fills), start-sum(f["price"]*f["shares"] for f in fills)
    at = lambda gain: (start*(1+gain)-cash)/shares
    rule = WAYS[way]
    return dict(shares=shares, cash=cash, goal=at(GOAL), stop=max(0., at(-rule["stop"])), add=at(rule["add"]) if rule["add"] and len(fills) == 1 else None)


def follow(trade, bars):
    """What the resting orders and the closes have made of the trade so far.

    bars are (day, high, low, close) of finished sessions. The day of a purchase may have had its high or low before it, so there
    only the close counts. Returns the state, the session it happened in, and how many sessions the trade has lasted.
    """
    line, last = levels(trade["start"], trade["fills"], trade["way"]), trade["fills"][-1]["day"]
    lasted = sum(b[0] >= trade["fills"][0]["day"] for b in bars)
    for day, high, low, close in bars:
        if day < last:
            continue
        if day > last and high >= line["goal"] and low <= line["stop"]:
            return "check", day, lasted
        if day > last and high >= line["goal"]:
            return "goal", day, lasted
        if day > last and low <= line["stop"] or day == last and close <= line["stop"]:
            return "stop", day, lasted
        if line["add"] and close >= line["add"]:
            return "add", day, lasted
    return ("time" if lasted >= SESSIONS else "hold"), (bars[-1][0] if bars else last), lasted


def whole(data):
    """Check what a file or the page brings before anything relies on it."""
    way, fills = data["way"], data["fills"]
    if way not in WAYS or not isinstance(fills, list) or not 1 <= len(fills) <= (2 if WAYS[way]["add"] else 1):
        raise ValueError("请选择先半仓还是直接满仓")
    start = plan.number(data["start"], "账户金额", 100, 1e9)
    clean = [dict(day=str(date.fromisoformat(f["day"])), price=plan.number(f["price"], "买入价", .01, 1e6), shares=plan.number(f["shares"], "股数", .0001, 1e7)) for f in fills]
    if [f["day"] for f in clean] != sorted(f["day"] for f in clean):
        raise ValueError("加仓不能早于第一次买入")
    first, total = clean[0]["price"]*clean[0]["shares"]/start, sum(f["price"]*f["shares"] for f in clean)/start
    aim = WAYS[way]["first"]
    if not .6*aim <= first <= 1.1*aim:
        raise ValueError(f"第一次应该用账户的 {aim:.0%} 左右，现在填的是 {first:.0%}。检查一下金额、股数和价格")
    if total > 1.25:
        raise ValueError(f"加起来用了账户的 {total:.0%}。这个做法不借钱，检查一下股数和价格")
    return dict(way=way, start=start, fills=clean)


class Double:
    """Reads both funds once after every close and keeps the one trade the owner has typed in."""
    def __init__(self, path, updates=None):
        self.path = path
        self.updates = updates or Updates()
        self.breadth = breadth.Breadth()
        self.lock = threading.Lock()
        self.day, self.bars, self.sky, self.warning = None, [], None, ""
        self.data, self.failed = dict(revision=0, trade=None, past=[]), False
        if path.exists():
            try:
                data = json.loads(path.read_bytes())
                trade = data["trade"] and whole(data["trade"])
                past = [dict(began=str(date.fromisoformat(p["began"])), ended=str(date.fromisoformat(p["ended"])), change=float(p["change"])) for p in data["past"]]
                self.data = dict(revision=int(data["revision"]), trade=trade, past=past)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.failed = True          # do not overwrite what cannot be read
                logging.exception("Cannot load the bold trade")

    @property
    def running(self):
        return bool(self.data["trade"])

    def update(self, payload, now):
        """One change by the owner: begin, add, end, or undo a mistake."""
        if not isinstance(payload, dict):
            raise ValueError("格式不正确")
        if self.failed:
            raise ValueError("本机记录读取失败，先把 double.json 移走再记")
        with self.lock:
            if payload.get("revision") != self.data["revision"]:
                raise plan.Conflict("另一个窗口刚改过。请刷新页面再填。")
            kind, trade, past, clock = payload.get("do"), self.data["trade"], self.data["past"], market.market_clock(now)
            latest = clock["day"] if clock["open"] or now >= clock["close"] else strategy.previous(clock["day"])
            fill = dict(day=payload.get("day") or latest, price=payload.get("price"), shares=payload.get("shares"))
            try:
                if str(date.fromisoformat(fill["day"])) > latest:
                    raise ValueError(f"日期还没到。这里填美东日期，现在最晚是 {latest}")
            except TypeError:
                raise ValueError("请填买入日期") from None
            if kind == "begin" and not trade:
                trade = whole(dict(way=payload.get("way", "half"), start=payload.get("start"), fills=[fill]))
            elif kind == "add" and trade and len(trade["fills"]) == 1 and WAYS[trade["way"]]["add"]:
                trade = whole(dict(trade, fills=[*trade["fills"], fill]))
            elif kind == "end" and trade:
                price, line = plan.number(payload.get("price"), "卖出价", .01, 1e6), levels(trade["start"], trade["fills"], trade["way"])
                change = (line["cash"]+line["shares"]*price)/trade["start"]-1
                trade, past = None, [*past, dict(began=trade["fills"][0]["day"], ended=fill["day"], change=round(change, 4))][-50:]
            elif kind == "undo" and trade:
                trade = dict(trade, fills=trade["fills"][:-1]) if len(trade["fills"]) > 1 else None
            else:
                raise ValueError("现在不能这样改，请刷新页面")
            data = dict(revision=self.data["revision"]+1, trade=trade, past=past)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            temp.replace(self.path)
            self.data = data
        self.updates.publish("board")

    @staticmethod
    def settled(now):
        clock = market.market_clock(now)
        return clock["day"] if not clock["open"] and now >= clock["close"]+READY else strategy.previous(clock["day"])

    def read(self, symbol, day):
        """(day, high, low, close) of finished sessions. In the evening the source leaves its last daily bar empty, the quote has it."""
        doc = market.fetch(symbol, "1d", "2y")
        meta, rows = doc["meta"], {str(market.day_of(b[0])): b[2:5] for b in market.candles(doc)}
        stamp, prices = meta.get("regularMarketTime"), [meta.get(k) for k in ("regularMarketDayHigh", "regularMarketDayLow", "regularMarketPrice")]
        if market.positive(stamp) and str(market.day_of(stamp)) == day and stamp >= market.session(date.fromisoformat(day))[1] and all(map(market.positive, prices)):
            rows[day] = prices
        bars = [(d, *rows[d]) for d in sorted(rows) if d <= day]
        if not bars or bars[-1][0] != day or any(str(today.after(date.fromisoformat(a[0]))) != b[0] for a, b in zip(bars[-15:], bars[-14:])):
            raise market.FeedError(f"缺少 {symbol} 最近的收盘价")
        return bars

    def step(self, now):
        """Reads the closes when there are new ones. Returns the seconds until the next look."""
        day = self.settled(now)
        if day != self.day:
            index, fund = self.read(INDEX, day), self.read(FUND, day)
            self.sky, self.bars, self.day = weather([b[3] for b in index]), fund, day
            self.updates.publish("board")
        return 300

    def run(self):
        while True:
            pause = 60
            try:
                pause = self.step(int(time.time()))
                self.warning = ""
            except market.FeedError as exc:
                pause, self.warning = 900 if isinstance(exc, market.RateLimited) else 300, str(exc)
            except Exception:
                logging.exception("Bold trade suspended for a minute")
                self.warning = "计算出错，一分钟后重试"
            now = int(time.time())
            if self.breadth.step(now, self.settled(now)):
                self.updates.publish("board")
            time.sleep(pause)

    def view(self, now):
        """For the page. Prices are per share of the fund, money is what the owner typed."""
        with self.lock:
            data = self.data
        trade, bars = data["trade"], self.bars
        lost = 0
        for p in reversed(data["past"]):
            if p["change"] >= 0:
                break
            lost += 1
        result = dict(fund=FUND, index=INDEX, day=self.day, weather=self.sky, signal=self.breadth.now, close=bars[-1][3] if bars else None, revision=data["revision"], past=data["past"][-6:],
                      stopped=lost >= TRIES, ways=WAYS, goal=GOAL, sessions=SESSIONS, warning=self.warning or ("本机记录读取失败，不再保存" if self.failed else ""), trade=None)
        if trade:
            line, first = levels(trade["start"], trade["fills"], trade["way"]), trade["fills"][0]["day"]
            state, when, lasted = follow(trade, bars) if bars else ("hold", None, 0)
            split = next((b for b in bars if b[0] == trade["fills"][-1]["day"]), None)
            if split and not .5 < trade["fills"][-1]["price"]/split[3] < 2:         # the source now shows another share count
                state = "split"
            end = date.fromisoformat(first)
            for _ in range(SESSIONS):
                end = today.after(end)
            value = line["cash"]+line["shares"]*result["close"] if bars else None
            due = str(today.after(date.fromisoformat(when))) if when else None
            result["trade"] = dict(trade, **{k: v and round(v, 4) for k, v in line.items()}, state=state, since=when, due=due, lasted=lasted, last=str(end),
                                   value=value and round(value, 2), change=value and round(value/trade["start"]-1, 4))
        return result
