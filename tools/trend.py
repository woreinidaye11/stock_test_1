"""Go with the Nasdaq 100 once it leaves its usual range in the morning. At most one trade a day in a 3x fund, never overnight.

Checks at 10:00, 10:30, 11:00, 11:30 and 12:00 New York skip Adelaide quiet hours. The usual move at each time is the
average distance from the opening price over the last 14 sessions. When QQQ is more than that above the higher of today's
open and the last close, and above the average price of the day, TQQQ is bought. When it is more than that below the lower
of the two, and below the average price, SQQQ is bought. The fund is sold when QQQ is back at its opening price, otherwise
in the last half hour. The size follows from the stop: a full loss costs a hundredth of the account, and never more than
half of the account is used.

tools/trend_study.py replays the rule with the functions in this file. The dashboard only shows it and sends no orders.
"""
from datetime import date
import json
import logging
import threading
import time

import market
import setups
from quiet_hours import quiet
from updates import Updates

CHECKS = tuple(range(1800, 9001, 1800))     # seconds after the open
DAYS = 14                   # sessions in the usual move
RISK, MOST = .01, .5        # of the account: lost at the stop, and used at the most
LEVERAGE = 3
FUNDS = {1: "TQQQ", -1: "SQQQ"}
INDEX = "QQQ"
LATE = 1800                 # maximum age of a new entry, never extended by a late feed
FEE, SLIP = .0002, .0002    # each side, and once more for a stop
WHOLE = 390*60              # shortened sessions are left out, as in the replay


def edges(opening, before, usual):
    return min(opening, before)*(1-usual), max(opening, before)*(1+usual)


def side(price, average, lower, upper):
    return (price > max(upper, average))-(price < min(lower, average))


def worth(price, before, direction):
    """A 3x fund at this level of the index, as a multiple of its own last close."""
    return 1+direction*LEVERAGE*(price/before-1)


def part(paid, stop):
    """How much of the account goes into the trade."""
    return min(MOST, RISK/(1-stop/paid)) if stop < paid else 0.


def marks(bars, start):
    """Opening price and the last price before each check. None when one of them is missing."""
    at = {b[0]: b for b in bars}
    if start not in at or any(start+c-300 not in at for c in CHECKS):
        return None
    return [at[start][1], *(at[start+c-300][4] for c in CHECKS)]


def usual(history):
    """Average distance from the open at each check, from the marks of the last sessions."""
    recent = history[-DAYS:]
    return [sum(abs(m[k+1]/m[0]-1) for m in recent)/DAYS for k in range(len(CHECKS))] if len(recent) == DAYS else None


def judge(minutes, start, moment, opening, before, move):
    """The answer at one check, from closed minutes only. None while the last of them has not arrived."""
    done = setups.mend([b for b in minutes if start <= b[0] < moment])
    volume = sum(b[5] for b in done)
    if not volume or done[-1][0] != moment-60 or len(done) < .9*(moment-start)/60:
        return None
    price, average = done[-1][4], sum((b[2]+b[3]+b[4])/3*b[5] for b in done)/volume
    lower, upper = edges(opening, before, move)
    return dict(time=moment, price=round(price, 4), average=round(average, 4), lower=round(lower, 4), upper=round(upper, 4),
                side=side(price, average, lower, upper))


def outcome(bars, signal, close, through):
    """What a resting stop order and a sale at the close have made of the purchase so far."""
    paid, stop = signal["paid"], signal["stop"]
    after = [b for b in bars if signal["time"] <= b[0] < min(close, through)]
    for b in after:
        if b[3] <= stop:
            price = min(b[1], stop)
            return dict(state="stopped", at=b[0]+60, price=round(price, 4), net=round(price*(1-FEE-SLIP)/(paid*(1+FEE))-1, 6))
    if after and through >= close and after[-1][0] >= close-300:
        price = after[-1][4]
        return dict(state="closed", at=close, price=round(price, 4), net=round(price*(1-FEE)/(paid*(1+FEE))-1, 6))
    return None


class Trend:
    """Reads QQQ by itself, so the rule does not depend on the owner's list or on an open page."""
    def __init__(self, path, updates=None):
        self.path = path
        self.updates = updates or Updates()
        self.lock = threading.Lock()
        self.days, self.failed, self.warning = {}, False, ""
        self.draft = None           # today's usual moves, while the opening price is still missing
        self.tried = 0              # when an older record was last asked for
        if path.exists():
            try:
                self.days = {day: item for day, item in json.loads(path.read_bytes()).items() if item["day"] == day and len(item["usual"]) == len(CHECKS)}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.failed = True          # do not overwrite what cannot be read
                logging.exception("Cannot load the morning trend records")

    def save(self, item):
        with self.lock:
            days = {**self.days, item["day"]: item}
            self.days = {d: days[d] for d in sorted(days)[-250:]}
            if not self.failed:
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(self.days, allow_nan=False), encoding="utf-8")
                temp.replace(self.path)
        self.updates.publish("board")

    def prepare(self, day):
        """The usual moves for today, once a day. The first five minutes give an opening price if the minute itself is lost."""
        groups, opening = {}, None
        for b in market.candles(market.fetch(INDEX, "5m", "60d")):
            d = market.day_of(b[0])
            start, end = market.session(d)
            if str(d) == day and b[0] == start:
                opening = b[1]
            if start <= b[0] < end and end-start == WHOLE and str(d) < day:
                groups.setdefault(str(d), []).append(b)
        history = [(d, m) for d in sorted(groups) for m in [marks(groups[d], market.session(date.fromisoformat(d))[0])] if m]
        move = usual([m for _, m in history])
        if not move:
            raise market.FeedError("不足 14 个完整交易日")
        return dict(day=day, usual=[round(x, 6) for x in move], since=history[-DAYS][0], opening=opening, before=None, checks=[], signal=None)

    def quote(self, symbol, close=None):
        """Minutes of the running session, or with its close those of an earlier one."""
        data = market.fetch(symbol, "1m", "5d" if close else None)
        stamp, price = data["meta"].get("regularMarketTime"), data["meta"].get("regularMarketPrice")
        if not market.positive(stamp) or not market.positive(price):
            raise market.FeedError("无有效报价")
        return data["meta"], market.intraday(data, close or stamp), stamp, price

    def step(self, now):
        """Whatever is due now. Returns the seconds until something can be due again."""
        clock = market.market_clock(now)
        day = clock["day"]
        start, close = market.session(date.fromisoformat(day))
        item = self.days.get(day)
        # A service that was off at the close finishes the record later, while the source still has the minutes.
        for old in [x for d, x in self.days.items() if d < day and x["signal"] and not x["signal"].get("state")] if now >= self.tried+3600 else []:
            if now < market.session(date.fromisoformat(old["day"]))[1]+4*86400:
                self.tried = now
                self.follow(old, now)
        if close-start != WHOLE:
            return 600
        if not clock["open"]:
            signal = item and item["signal"]
            if signal and not signal.get("state") and now >= close+60:
                self.follow(item, now)
                return 60 if now < close+3600 else 1800
            return max(30, min(600, clock["nextOpen"]-now+60))
        if not item:
            if now < start+300:
                return start+300-now
            if not self.draft or self.draft["day"] != day:
                self.draft = self.prepare(day)
            meta, bars, *_ = self.quote(INDEX)
            before = meta.get("previousClose") or meta.get("chartPreviousClose")
            opening = bars[0][1] if bars[0][0] == start else self.draft["opening"]
            if not market.positive(opening) or not market.positive(before):
                raise market.FeedError("缺少今天的开盘价")
            item = dict(self.draft, opening=opening, before=before)
            self.save(item)
        seen = {c["time"] for c in item["checks"]}
        for k, offset in enumerate(CHECKS):
            moment = start+offset
            if moment in seen or quiet(moment):
                continue
            if item["signal"] or now < moment+2:
                break
            _, bars, stamp, _ = self.quote(INDEX)
            answer = judge(bars, start, moment, item["opening"], item["before"], item["usual"][k]) if stamp >= moment else None
            if not answer:
                if now < moment+600:
                    return 8                # the last minute is still on its way
                answer = dict(time=moment, side=None)       # no price, so no answer for this time
            item = dict(item, checks=[*item["checks"], dict(answer, seen=now)])
            if answer["side"]:
                item["signal"] = self.enter(item, answer, now)
            self.save(item)
            seen.add(moment)
        signal = item["signal"]
        if signal and not signal.get("state"):
            self.follow(item, now)
            return 60
        coming = [start+c for c in CHECKS if start+c not in seen and not quiet(start+c)] if not signal else []
        return max(1, min(coming[0]+3-now, 120)) if coming else 300

    def enter(self, item, answer, now):
        """Price, stop and size for the fund, taken from its own quote."""
        direction = answer["side"]
        name = FUNDS[direction]
        _, bars, stamp, price = self.quote(name)
        if stamp < answer["time"]:
            raise market.FeedError(f"{name} 报价还没到判断时间")
        first = next((b for b in bars if b[0] >= answer["time"]), None)
        paid = first[1] if first else price
        stop = paid*worth(item["opening"], item["before"], direction)/worth(answer["price"], item["before"], direction)
        return dict(time=answer["time"], side=direction, fund=name, paid=round(paid, 4), stop=round(stop, 2),
                    part=round(part(paid, stop), 4), seen=now, price=round(price, 4), asOf=int(stamp))

    def follow(self, item, now):
        signal = item["signal"]
        close = market.session(date.fromisoformat(item["day"]))[1]
        over = str(market.day_of(now)) != item["day"]
        _, bars, stamp, price = self.quote(signal["fund"], close if over else None)
        end = outcome(bars, signal, close, close if now >= close+60 else stamp//60*60)
        quote = {} if over else dict(price=round(price, 4), asOf=int(stamp))
        self.save(dict(item, signal={**signal, **quote, **(end or {})}))

    def run(self):
        while True:
            pause = 60
            try:
                pause = self.step(int(time.time()))
                self.warning = ""
            except market.FeedError as exc:
                pause, self.warning = 120 if isinstance(exc, market.RateLimited) else 20, str(exc)
            except Exception:
                logging.exception("Morning trend suspended for a minute")
                self.warning = "计算出错，一分钟后重试"
            time.sleep(pause)

    def view(self, now, busy=None):
        """For the page. busy names the funds or the plan that already use the account."""
        clock = market.market_clock(now)
        day = clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))
        start, close = market.session(date.fromisoformat(day))
        with self.lock:
            days = self.days
        item = days.get(day)
        shown = item or (days[max(days)] if days else None)
        past = [s for d in days.values() for s in [d["signal"]] if s and s.get("state") and 0 <= s["seen"]-s["time"] < LATE
                and not quiet(s["time"]) and not quiet(s["seen"])]
        account = 1.
        for s in past:
            account *= 1+s["part"]*s["net"]
        checks = []
        observed = {c["time"]: c for c in item["checks"]} if item else {}
        for k, c in enumerate(CHECKS):
            row = dict(time=start+c, usual=item and item["usual"][k], quiet=quiet(start+c))
            if item:
                row["lower"], row["upper"] = edges(item["opening"], item["before"], item["usual"][k])
            checks.append({**row, **observed.get(start+c, {})})
        signal = item and item["signal"]
        pending = [c["time"] for c in checks if not c["quiet"] and c["time"] not in observed]
        if close-start != WHOLE:
            state = "short"
        elif not clock["open"]:
            state = "waiting"
        elif not signal:
            state = "none" if not pending else "watching" if item else "loading"
        elif signal.get("state"):
            state = signal["state"]
        elif now >= signal["time"]+LATE or quiet(now) or quiet(signal["time"]):
            state = "late"
        elif not 0 <= now-signal["asOf"] <= 120 or self.warning:
            state = "stale"
        else:
            state = "signal"
        sell = [close-1800, close-300]
        return dict(day=day, state=state, now=now, checks=checks, signal=signal, opening=item and item["opening"], before=item and item["before"],
                    next=pending[0] if pending and not signal and state != "short" else None,
                    sell=sell, quietExit=any(quiet(t) for t in sell), late=signal and signal["time"]+LATE,
                    busy=busy, warning=self.warning or ("本机记录读取失败，不再保存" if self.failed else ""),
                    last=shown and shown["signal"] and shown["day"] != day and dict(day=shown["day"], **shown["signal"]) or None,
                    record=dict(trades=len(past), won=sum(s["net"] > 0 for s in past), account=round(account-1, 6)))
