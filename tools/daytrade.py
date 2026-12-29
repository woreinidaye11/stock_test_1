"""One regular-session pullback observation on days without a primary setup. Never routes orders."""
from datetime import date
import json
import logging
import math
import threading

import market
import plan as rounds
import setups
import sprint
import strategy

STEP = 300
LAG = 90
FEE = .0005   # research friction, each side
WINDOW = 6    # six bars including the one allowed to revisit the signal price


def hours(day):
    start, end = market.session(date.fromisoformat(day))
    # Start after 30 minutes. Even on half days leave at least 15 minutes before the close.
    return start + 6*STEP, min(start+5*3600, end-(WINDOW+4)*STEP)


def gate(day, observation, dips, account=None, warning=""):
    """Fail closed for an absent/incomplete scan, a different session, or a live main plan."""
    plan = (observation or {}).get("plan") or {}
    prior = strategy.previous(day)
    if (plan.get("day") != prior or plan.get("target") != day or observation.get("incomplete", 1)
            or not isinstance(plan.get("candidates"), dict)):
        return "scan"
    if plan["candidates"]:
        return "primary"
    rows = (dips or {}).get("rows", [])
    if (len(rows) != 2 or {r.get("index") for r in rows} != {"QQQ", "SMH"}
            or any(r.get("day") != prior or r.get("next") != day for r in rows)
            or (dips.get("idle") or {}).get("day") != prior):
        return "scan"
    if any(r.get("action") != "wait" for r in rows):
        return "dip"
    if warning:
        return "account"
    if account:
        if (account["positions"] or account["open"] or (account.get("orders") or {}).get("items")
                or (account.get("offered") or {}).get("items")):
            return "account"
        session = len(rounds.sessions(account["began"], day))
        if (account["way"] != "tight" or account.get("ended") or not session or
                sprint.state(account["start"], account["equity"], session, account["rounds"], account["first"]) != "open"):
            return "risk"
    return None


def aggregate(minutes, start, end):
    """Aggregate an unbroken sequence of one-minute candles, single lost minutes mended. Never include the forming bar."""
    bars = []
    n = (end-start)//60
    if n < 5 or n % 5:
        return bars
    points = [m for m in setups.mend(minutes) if start <= m[0] < end]
    if len(points) != n or any(m[0] != start+60*i or m[5] <= 0 for i, m in enumerate(points)):
        return bars
    for i in range(0, n, 5):
        part = points[i:i+5]
        bars.append((part[0][0], part[0][1], max(m[2] for m in part), min(m[3] for m in part),
                     part[-1][4], sum(m[5] for m in part)))
    return bars


def vwap(bars):
    return sum((b[2]+b[3]+b[4])*b[5] for b in bars) / (3*sum(b[5] for b in bars))


def usable(bars, start, end):
    return (len(bars) >= 6 and start+STEP*len(bars) == end and
            all(b[0] == start+i*STEP and all(market.positive(v) for v in b[1:6])
                and b[3] <= min(b[1], b[4]) <= max(b[1], b[4]) <= b[2] for i, b in enumerate(bars)))


def pick(day, end, series, *, mode="either"):
    """Only bars ending at or before end. The first qualifying interval wins, then volume ratio, then ticker."""
    first, last = hours(day)
    if not first <= end <= last or end % STEP:
        return None
    start = first-6*STEP
    q = series.get("QQQ", [])
    if not usable(q, start, end):
        return None
    benchmark = q[-1][4] - vwap(q)
    found = []
    for name, bars in series.items():
        if not usable(bars, start, end) or (benchmark >= 0 if name == "SOXS" else benchmark <= 0):
            continue
        prev, cur = bars[-2:]
        close = cur[4]
        if close < 5 or sum(b[4]*b[5] for b in bars[-6:]) < 10_000_000:
            continue
        line = vwap(bars)
        if close <= max(line, prev[2], cur[1], bars[0][1]):
            continue
        high = max(b[2] for b in bars[:6])
        breakout = mode != "pullback" and close > high and all(b[4] <= high for b in bars[6:-1])
        pullback = mode != "breakout" and bars[-3][4] > vwap(bars[:-2]) and prev[3] <= vwap(bars[:-1])
        if not (pullback or breakout):
            continue
        volume = 5*cur[5]/sum(b[5] for b in bars[-6:-1])
        entry, stop = round(close, 2), math.floor(min(prev[3], cur[3])*100+1e-6)/100
        risk = entry-stop
        if volume < 1.2 or not .002 <= risk/entry <= .015:
            continue
        found.append(dict(symbol=name, day=day, end=end, style="both" if breakout and pullback else "breakout" if breakout else "pullback",
                          entry=entry, stop=stop, target=round(entry+1.5*risk, 2),
                          vwap=round(line, 2), volume=round(volume, 3), fromTime=end+STEP,
                          until=end+2*STEP, exitBy=end+(WINDOW+1)*STEP))
    return min(found, key=lambda x: (-x["volume"], x["symbol"]), default=None)


def follow(signal, bars, through, fee=FEE):
    """A full five minutes to react, one bar to retest. Never credit a target before the hypothetical entry."""
    entry, stop, target = (signal[k] for k in ("entry", "stop", "target"))
    start = signal["end"]
    by_time = {b[0]: b for b in bars}
    for t in range(start, signal["exitBy"], STEP):
        if through < t+STEP:
            return dict(state="prepare" if t == start else "retest" if t == signal["fromTime"] else "tracking")
        bar = by_time.get(t)
        if not bar or not all(market.positive(v) for v in bar[1:6]):
            return dict(state="missing")
        _, o, h, l, c, _ = bar[:6]
        if t == start:
            if l <= stop or h >= target:
                return dict(state="invalid", at=t+STEP)
            continue
        first = t == signal["fromTime"]
        if first and (o <= stop or o >= target or l > entry):
            return dict(state="expired", at=t+STEP)
        # On a double touch, count the stop first. A gap through the stop uses the worse open.
        if l <= stop:
            state, out = "stopped", min(o, stop)
        elif h >= target and (not first or o <= entry):
            state, out = "target", target
        elif t+STEP == signal["exitBy"]:
            state, out = "time", c
        else:
            continue
        return dict(state=state, at=t+STEP, price=round(out, 4), net=round(out*(1-fee)/(entry*(1+fee))-1, 6))
    raise AssertionError("missing exit")


def agree(before, candle, close):
    """The last closed 5-minute candle against the one before it, and a later minute's close against that candle. 1 up, -1 down.

    tools/confirm_study.py replays what buying on two agreeing answers would have earned: nothing after costs.
    """
    return (candle[4] > before[2])-(candle[4] < before[3]), (close > candle[2])-(close < candle[3])


def rising(five, one, gap, index, inverse=False):
    """Both candles up, the price over its average, and the index on the side that helps."""
    return five == one == 1 and gap > 0 and index == (-1 if inverse else 1)


def both(row, start):
    """Reading of one symbol after its last closed minute, or None without a whole session of candles."""
    end = row["asOf"]//60*60                                    # that minute closed here
    split = (end-60)//STEP*STEP                                 # and the 5-minute candle it is compared with here
    closed = [m for m in row["minutes"] if start <= m[0] < end]
    bars = aggregate(closed, start, split)
    after = [m for m in closed if m[0] >= split]
    if (len(bars) < 6 or not after or after[-1][0] != end-60 or not after[-1][6]
            or len(after) != (end-split)//60 or any(m[5] <= 0 for m in after)):
        return None
    close, line = after[-1][4], after[-1][6]
    five, one = agree(*bars[-2:], close)
    return dict(end=end, close=close, vwap=line, gap=100*(close/line-1), five=five, one=one,
                fiveEnd=split, fiveClose=bars[-1][4], upper=bars[-1][2], lower=bars[-1][3],
                low=min(b[3] for b in [*bars[-2:], *after]))


FINAL = {"invalid", "expired", "target", "stopped", "time"}


def inputs(watch, now, day):
    with watch.lock:
        names = list(watch.names)
        rows = {n: watch.rows[n] for n in names if n not in watch.errors and n in watch.rows
                and watch.rows[n]["day"] == day and 0 <= now-watch.rows[n]["asOf"] <= LAG
                and (not watch.rows[n].get("leveraged") or n in ("SOXL", "SOXS"))}
    return names, rows


class Observer:
    """Only the server poller may record a setup. Browsers share a read-only view, including after restart."""
    def __init__(self, path, screen, plan):
        self.path, self.screen, self.plan = path, screen, plan
        self.lock = threading.Lock()
        self.history = {}
        self.readings = {}
        self.failed = False
        if path.exists():
            try:
                data = json.loads(path.read_bytes())
                if not isinstance(data, dict):
                    raise ValueError("missing history")
                for day, item in data.items():
                    if (item["day"] != day or not market.SYMBOL.fullmatch(item["symbol"])
                            or not hours(day)[0] <= item["end"] <= hours(day)[1]
                            or not 0 < item["stop"] < item["entry"] < item["target"]
                            or item["fromTime"] != item["end"]+STEP or item["until"] != item["end"]+2*STEP
                            or item["exitBy"] != item["end"]+(WINDOW+1)*STEP):
                        raise ValueError("invalid observation")
                self.history = data
            except (OSError, ValueError, TypeError, KeyError):
                self.failed = True
                logging.exception("Cannot load intraday history")

    def save(self, day, signal):
        history = {**self.history, day: signal}
        history = {d: history[d] for d in sorted(history)[-90:]}
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(history, allow_nan=False), encoding="utf-8")
        temp.replace(self.path)
        self.history = history

    def reason(self, day):
        with self.screen.lock:
            observation = (self.screen.latest or {}).get("strategy")
            dips = self.screen.bounce
            warning = self.screen.warning
        if warning:
            return "scan"
        with self.plan.lock:
            return gate(day, observation, dips, self.plan.data, self.plan.warning)

    def update(self, watch, now):
        now = int(now)
        clock = market.market_clock(now)
        if self.failed or not clock["open"]:
            return
        day, end = clock["day"], now//STEP*STEP
        first, last = hours(day)
        with self.lock:
            saved = self.history.get(day)
            if saved and saved.get("state") in FINAL:
                return
            if not saved and (not first <= end <= last or not 30 <= now-end <= LAG or self.reason(day)):
                return
            names, rows = inputs(watch, now, day)
            if saved:
                row = rows.get(saved["symbol"])
                if not row:
                    return
                through = min(end, row["asOf"]//STEP*STEP, saved["exitBy"])
                if through <= saved["end"]:
                    return
                bars = aggregate(row["minutes"], saved["end"], through)
                result = follow(saved, bars, through)
                if result["state"] in FINAL:
                    self.save(day, dict(saved, **result))
                return
            if "QQQ" not in rows:
                return
            series = {name: aggregate(r["minutes"], first-6*STEP, end)
                      for name, r in rows.items() if r["asOf"] >= end}
            signal = pick(day, end, series)
            if signal:
                self.save(day, dict(signal, seen=now, coverage=sum(bool(b) for b in series.values()), total=len(names)))

    def compare(self, watch, now, day, close=None):
        """Both candles of every listed name, also while the main plan or a finished observation keeps new ones away."""
        with watch.lock:
            names = list(watch.names)
            rows = {n: watch.rows[n] for n in names if n not in watch.errors and n in watch.rows
                    and watch.rows[n]["day"] == day and
                    (close <= watch.rows[n]["asOf"] <= now if close else 0 <= now-watch.rows[n]["asOf"] <= LAG)}
        found = {}
        for name, row in rows.items():
            if self.readings.get(name, (None,))[0] is not row:      # several pages may ask between two quotes
                # Some regular market timestamps refer to a later closing print.
                source = dict(row, asOf=close) if close else row
                self.readings[name] = row, both(source, hours(day)[0]-6*STEP)
            if self.readings[name][1]:
                found[name] = dict(self.readings[name][1], symbol=name, price=row["price"])
        index = found.get("QQQ")
        side = (index["gap"] > 0)-(index["gap"] < 0) if index else None
        for name, x in found.items():
            inverse = name in ("SOXS", "SQQQ") or bool((rows[name].get("leveraged") or {}).get("inverse"))
            aligned = bool(index and x["end"] == index["end"])
            x["up"] = aligned and rising(x["five"], x["one"], x["gap"], side, inverse)
            x["filter"] = ("five" if x["five"] != 1 else "one" if x["one"] != 1 else "vwap" if x["gap"] <= 0
                           else "sync" if not aligned else "pass" if x["up"] else "inverse" if inverse else "index")
            x["gap"] = round(x["gap"], 2)                   # only now: a hair above the average is above it
        return dict(day=day, index=side, missing=[n for n in names if n not in found],
                    rows=sorted(found.values(), key=lambda x: (not x["up"], -x["five"]-x["one"], x["symbol"])))

    def view(self, watch, now):
        now = int(now)
        clock = market.market_clock(now)
        day = clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))
        first, last = hours(day)
        with self.lock:
            saved = self.history.get(day)
            history = list(self.history.values())
        done = [s["net"] for s in history if "net" in s]
        result = dict(day=day, first=first, last=last, records=len(history), completed=len(done),
                      won=sum(x > 0 for x in done), mean=round(sum(done)/len(done), 6) if done else None,
                      recent=[dict(day=s["day"], symbol=s["symbol"], state=s.get("state", "missing"), net=s.get("net"))
                              for s in reversed(history) if s["day"] != day][:5])
        if clock["open"] and now >= first:
            result["pairs"] = self.compare(watch, now, day)
        elif not clock["open"]:
            result["review"] = self.compare(watch, now, clock["day"], close=clock["close"])
        if self.failed:
            return dict(result, state="storage")
        names, rows = inputs(watch, now, day)
        reason = self.reason(day)
        if saved:
            result.update(signal=saved)
            if saved.get("state") in FINAL:
                return dict(result, state=saved["state"])
            row = rows.get(saved["symbol"])
            if not row:
                return dict(result, state="missing")
            through = min(row["asOf"]//STEP*STEP, saved["exitBy"])
            bars = aggregate(row["minutes"], saved["end"], through)
            status = follow(saved, bars, through)
            if status["state"] in FINAL:
                return dict(result, state=status["state"], signal=dict(saved, **status))
            return dict(result, state="blocked" if reason else status["state"], asOf=row["asOf"], price=row["price"])
        if reason:
            return dict(result, state=reason)
        if "QQQ" not in names:
            return dict(result, state="benchmark")
        if now < first:
            return dict(result, state="waiting")
        if now > last+LAG:
            return dict(result, state="finished")
        # A new candle takes a few seconds to arrive. Until then the last whole one counts.
        end = rows["QQQ"]["asOf"]//STEP*STEP if "QQQ" in rows else now//STEP*STEP
        valid = [n for n, r in rows.items() if r["asOf"] >= end and aggregate(r["minutes"], first-6*STEP, end)]
        return dict(result, state="watch" if "QQQ" in valid else "missing",
                    coverage=len(valid), total=len(names), asOf=end)
