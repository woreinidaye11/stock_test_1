"""Shadow two ways of holding a winner. No orders or changes to the original plan.
The unit of risk always uses the initial stop, even after a trail moves.
"""
from math import isfinite

import exit_rules
import market
import strategy
import today

STEP = exit_rules.STEP
LIMIT = 25


def price(x):
    return type(x) in (int, float) and isfinite(x) and x > 0


def create(entry, stop, sign, active, source):
    if not (price(entry) and price(stop) and sign in (-1, 1) and (entry-stop)*sign > 0 and active):
        return None
    unit = abs(entry-stop)
    targets = [round(entry+sign*unit*k, 5) if entry+sign*unit*k > 0 else None for k in (10, 20)]
    return dict(entry=entry, initial=stop, sign=sign, unit=round(unit, 8), targets=targets, source=source,
                cursor=active, sessions=0, legs=[dict(period=n, stop=stop, peak=0., current=0., state="open")
                                                for n in (9, 21)])


def multiple(book, value):
    return round(book["sign"]*(value-book["entry"])/abs(book["entry"]-book["initial"]), 5)


def active(book):
    return bool(book and any(l["state"] == "open" for l in book["legs"]))


def start_session(book, day, days):
    """Do not use today's low or close to tighten today's stop."""
    if day == book.get("day"):
        return True
    if book.get("armed"):
        prior = [b for b in days if b[0] < day][-100:]
        expected = strategy.previous(day)
        if len(prior) < 21:
            return False
        for b in reversed(prior[-21:]):
            if b[0] != expected or not price(b[4]):
                return False
            expected = strategy.previous(expected)
        for leg in book["legs"]:
            if leg["state"] != "open":
                continue
            ema = today.line([b[4] for b in prior], leg["period"])[-1]
            tighter = max if book["sign"] == 1 else min
            leg["stop"] = round(tighter(leg["stop"], book["entry"], ema), 5)
    book["day"] = day
    return True


def consume(book, candle, through, closing):
    o, high, low, c = candle[:4]
    sign = book["sign"]
    for leg in book["legs"]:
        if leg["state"] != "open":
            continue
        guard = leg["stop"]
        touched = low <= guard if sign > 0 else high >= guard
        if touched:
            fill = min(o, guard) if sign > 0 else max(o, guard)
            leg.update(state="stopped", price=fill, current=multiple(book, fill), end=through)
        else:
            leg["current"] = multiple(book, c)
        # On an ambiguous bar only the opening price is known to precede a stop.
        best = o if touched else (high if sign > 0 else low)
        leg["peak"] = max(leg["peak"], multiple(book, best))
        for k, target in zip(("ten", "twenty"), book["targets"]):
            if target and sign*(best-target) >= 0:
                leg.setdefault(k, through)
    book.update(through=through, mark=c)
    if closing:
        book["sessions"] += 1
        if multiple(book, c) >= 3:
            book["armed"] = True
        if book["sessions"] >= LIMIT:
            for leg in book["legs"]:
                if leg["state"] == "open":
                    leg.update(state="end", end=through, price=c)


def advance(book, bars, days, through, *, daily=False):
    """Use continuous completed 5m bars for manual plans and the first signal day.
    Later signal sessions can use a daily bar. Never jump over a missing print.
    """
    if not active(book):
        return
    by_day = {b[0]: b for b in days}
    book.pop("gap", None)
    while active(book) and book["cursor"]+STEP <= through:
        t = book["cursor"]
        day = str(market.day_of(t))
        start, end = exit_rules.session(day)
        if daily and through < end:
            break
        bar = by_day.get(day, ())[1:] if daily and t == start else bars.get(t)
        if not bar or len(bar) < 4 or not all(price(x) for x in bar[:4]) or not start_session(book, day, days):
            book["gap"] = day
            break
        closed = end if daily else t+STEP
        consume(book, bar, closed, closed == end)
        book["cursor"] = exit_rules.next_open(day) if closed == end else closed


def terms(row):
    path = row.get("path") or {}
    plan = path.get("exitStudy") or {}
    if row.get("late") or not row.get("hit") or not row.get("ref"):
        return None
    stop = row.get("stop") or plan.get("initial")
    entry = row["ref"]
    sign = -1 if row.get("side") == "short" else 1
    if not price(entry) or not price(stop) or (entry-stop)*sign <= 0:
        return None
    return entry, stop, sign


def seed(row, bars, history):
    """Signal time is the touch candle. Start on the next complete candle."""
    values = terms(row)
    if not values:
        return
    touch = row["hit"]//STEP*STEP
    start, end = exit_rules.session(row["day"])
    if not start <= touch < end:
        return
    origin = "signal" if row.get("stop") else "model"
    book = create(*values, touch+STEP if touch+STEP < end else exit_rules.next_open(row["day"]), origin)
    first = bars.get(touch)
    if not first:
        return
    stopped = first[2] <= book["initial"] if book["sign"] > 0 else first[1] >= book["initial"]
    if stopped and row.get("source") in ("scan", "pair", "rebound", "intraday"):
        # A resting buy limit is crossed on the way down to the stop (inverse for
        # a sell limit). Count the loss, never a high made before the entry.
        book["day"] = row["day"]
        opening = min(first[0], book["entry"]) if book["sign"]>0 else max(first[0], book["entry"])
        consume(book, (opening, first[1], first[2], first[3]), touch+STEP, touch+STEP == end)
        row.pop("ambiguousStop", None)
        row["runner"] = book
        return
    if stopped:
        row["ambiguousStop"] = True
        return
    row.pop("ambiguousStop", None)
    advance(book, bars, history, end)
    if not book.get("gap"):
        row["runner"] = book


def diagnose(row):
    """Evidence for review. No inference from missing data or hypothetical fills."""
    path = row.get("path") or {}
    sign = -1 if row.get("side") == "short" else 1
    if row.get("late"):
        return dict(state="late", flags=[])
    if not row.get("hit") or not price(row.get("ref")):
        return dict(state="unfilled", flags=[])
    result = dict(state="pending", flags=[])
    net = row.get("net")
    daily = row.get("daily") or {}
    if type(net) not in (int, float) or not isfinite(net):
        return result
    result["state"] = "done"
    if net < 0 and daily.get("bias") == ("down" if sign > 0 else "up"):
        result["flags"].append("selection")
    first = path.get("entryCheck") or path.get("first") or {}
    stopped = row.get("state")=="stopped" and row.get("at") and 0 <= row["at"]-row["hit"] <= STEP
    lost = (first.get("doubleLoss") and first.get("end", 0)-STEP >= row["hit"]
            and (not row.get("at") or row["at"] >= first["end"]))
    if net < 0 and (lost or stopped):
        result["flags"].append("timing")
        result["timing"] = "stop" if stopped else "vwap"
    values = terms(row)
    if values:
        entry, stop, _ = values
        unit = abs(entry-stop)
        result["netR"] = round(net*entry/unit, 2)
        result["origin"] = "signal" if row.get("stop") else "model"
        at, sold = row.get("at"), row.get("sold")
        end = exit_rules.session(row["day"])[1]
        comparison = None
        if (price(at) and row["hit"] < at < end and path.get("gaps") == 0
                and (not row.get("sale") or row["sale"]==row["day"])):
            comparison = path.get("close")
        elif row.get("sale") and row["sale"] > row["day"] and not at:
            # Only a confirmed next-open sale can be compared to the same day's close.
            comparison = row.get("saleClose")
            end = exit_rules.session(row["sale"])[1]
        book = row.get("runner") or {}
        if (price(comparison) and price(sold) and (sold-stop)*sign > 0 and book.get("through",0)>=end
                and not any(l.get("end",end+1)<=end for l in book["legs"])):
            result["leftR"] = round(sign*(comparison-sold)/unit, 2)
            if net > 0 and result["leftR"] >= 1 and row.get("state") != "stopped":
                result["flags"].append("early")
    if not result["flags"]:
        result["state"] = "unclear" if net < 0 else "done"
    return result
