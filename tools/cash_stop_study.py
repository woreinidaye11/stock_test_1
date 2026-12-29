"""Cash-only replay of one-year attempts at +100% with a -20% account stop.

Research only. No broker, server or account configuration is used.
"""
import argparse
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
from statistics import mean, median

import bounce
import bounce_study
import breakout
import breakout_study

DAYS = 252
TARGET = 2.
FLOOR = .80
RAISE_AT = {"earned": 1.10, "earned5": 1.05, "earned15": 1.15}
RULES = ("normal", "half", "full", *RAISE_AT, "trend")


@dataclass(frozen=True)
class Order:
    # One eligible order has known size even if it never triggers.
    # The two multiples include entry cost and round-trip cost, respectively.
    close: float
    next_open: float


@dataclass(frozen=True)
class Session:
    day: str
    up: bool
    interest: float
    buy: tuple
    sell: tuple
    prices: dict
    orders: tuple


def candidates(rows, multiple, cost):
    """Include every eligible day. Daily highs only decide fills after money is reserved."""
    book = {}
    for old, yesterday, now, sale in zip(rows, rows[1:], rows[2:], rows[3:]):
        step = breakout.distance(old[4], yesterday[2], yesterday[3], yesterday[4])
        if not step:
            continue
        level = now[1]+step
        book[now[0]] = None
        if now[2] >= level:
            closing = 1+multiple*(now[4]/level-1)-cost/2
            sold = 1+multiple*(sale[1]*sale[5]/(level*now[5])-1)-cost
            book[now[0]] = Order(max(0., closing), max(0., sold))
    return book


def prepare(daily, levels, old=False, extra=0, earn=False):
    bills = bounce_study.load(daily, "IRX")
    prices, actions = {}, {}
    for symbol, fund in bounce.PAIRS.items():
        raw = bounce_study.load(daily, symbol, signal=True)
        days = sorted(raw)
        if symbol == "QQQ":
            rising = dict(zip(days, bounce.rising([raw[d][1] for d in days])))
        steps = bounce.follow([raw[d][1] for d in days])
        actions[symbol] = {d: s[0] for d,s in zip(days,steps)}
        prices[symbol] = (bounce_study.modelled(bounce_study.load(daily,symbol),bills)
                          if old else bounce_study.load(daily,fund))
    first, last = ("2001-06-01","2010-04-01") if old else ("2010-03-31","9999")
    symbols = ("SMH","IWM") if old else ("SOXL","LABU")
    books = []
    for symbol in symbols:
        rows = breakout_study.load(levels,symbol,last)
        fee = .001 if old else breakout.cost(symbol)
        books.append(candidates(rows, 3 if old else 1, fee+extra))
    days = sorted(d for d in set.intersection(*(set(p) for p in prices.values())) if first<=d<last)
    sequence = []
    rate = 0.
    for i,day in enumerate(days):
        before = days[max(0,i-1)]
        rate = bills.get(before,(0,rate*100))[1]/100
        length = (date.fromisoformat(day)-date.fromisoformat(before)).days
        sequence.append(Session(day, rising[before], (rate-.001)*length/365 if earn else 0.,
            tuple(n for n in actions if actions[n][before]=="buy"),
            tuple(n for n in actions if actions[n][before]=="sell"),
            {n: p[day] for n,p in prices.items()}, tuple(b[day] for b in books if day in b)))
    return sequence


def limits(rule, value, up):
    """Maxima per dip, per breakout, and across all new and existing 3x exposure."""
    if rule=="normal":
        return .5,.25,1.
    if rule=="full":
        return 1.,1.,1.
    if rule=="half":
        return .5,.5,.5
    if rule in RAISE_AT:
        return (1.,1.,1.) if value >= RAISE_AT[rule] else (.5,.5,.5)
    if rule=="trend":
        return (1.,1.,1.) if up else (.5,.5,.5)
    raise ValueError(rule)


def reserve(orders, budget, cash):
    """Equal split fixed before learning which daily highs reach the stop."""
    share = min(budget,cash/len(orders)) if orders else 0.
    marked = settled = 0.
    for order in orders:
        if order is not None:
            cash -= share
            marked += share*order.close
            settled += share*order.next_open
    return max(0.,cash), marked, settled


def attempt(sequence, rule, start, horizon=DAYS, fee=bounce_study.FEE):
    """Start flat after the start close. First threshold close, then sell at the next open."""
    if start+horizon+1 >= len(sequence):
        raise ValueError("Missing liquidation open")
    cash = value = 1.
    held, night = {}, 0.
    for i in range(start+1, start+horizon+1):
        r = sequence[i]
        cash = cash*(1+r.interest)+night
        for n in r.sell:
            if n in held:
                cash += held.pop(n)*r.prices[n][0]*(1-fee)
        exposure = sum(q*r.prices[n][0] for n,q in held.items())
        opening = cash+exposure
        dip, size, cap = limits(rule,value,r.up)
        room = min(cash,max(0.,cap*opening-exposure))
        idle = cash-room
        names = [n for n in r.buy if n not in held]
        budget = min(dip*opening,room/len(names)) if names else 0.
        if budget > 0:
            for n in names:
                room -= budget
                held[n] = budget/(r.prices[n][0]*(1+fee))
        unspent, mark, night = reserve(r.orders, size*opening, max(0.,room))
        cash = idle+unspent
        value = cash+mark+sum(q*r.prices[n][1] for n,q in held.items())
        if value <= FLOOR or value >= TARGET or i==start+horizon:
            tomorrow = sequence[i+1]
            exit_value = cash*(1+tomorrow.interest)+night+sum(
                q*tomorrow.prices[n][0]*(1-fee) for n,q in held.items())
            return value,exit_value,i-start


def pct(n):
    return round(100*n,2)


def statistics(rows):
    n = len(rows)
    sales = [v for _,v,_ in rows]
    stopped = [v for m,v,_ in rows if m<=FLOOR]
    return dict(n=n, target=pct(sum(m>=TARGET for m,_,_ in rows)/n), stop=pct(len(stopped)/n),
                realizedDouble=pct(mean(v>=TARGET for v in sales)), realizedLoss20=pct(mean(v<=FLOOR for v in sales)),
                overshoot=pct(mean(v<FLOOR for v in stopped)) if stopped else None,
                worstMark=pct(min(m for m,_,_ in rows)-1),
                median=pct(median(sales)-1), worst=pct(min(sales)-1), win=pct(mean(v>1 for v in sales)))


def report(sequence, extra=0):
    starts = range(0,len(sequence)-DAYS-1,3)
    result = dict(first=sequence[0].day,last=sequence[-1].day,overlap=len(starts),
                  exclusive=len(range(0,len(sequence)-DAYS-1,DAYS+1)),rules={})
    for rule in RULES:
        rows = [(sequence[i].day,attempt(sequence,rule,i,fee=bounce_study.FEE+extra/2)) for i in starts]
        details = {"all":statistics([r for _,r in rows]),
                   "nonOverlapping": statistics([attempt(sequence,rule,i,fee=bounce_study.FEE+extra/2)
                       for i in range(0,len(sequence)-DAYS-1,DAYS+1)]),
                   "twoMonths":statistics([attempt(sequence,rule,i,horizon=42,fee=bounce_study.FEE+extra/2)
                       for i in range(0,len(sequence)-43,3)])}
        for key, first, last in (("before2020","2010","2020"),("from2020","2020","9999")):
            selected = [r for d,r in rows if first<=d<last]
            if selected:
                details[key] = statistics(selected)
        # A different, recent example: start flat at quarter end. Don't invent an unknown exit.
        start = next((i for i,r in enumerate(sequence) if r.day=="2026-09-30"), None)
        if start is not None and start+2<len(sequence):
            horizon = min(sum("2026-09-30"<s.day<="2026-12-31" for s in sequence),len(sequence)-start-2)
            mark, sale, elapsed = attempt(sequence,rule,start,horizon,fee=bounce_study.FEE+extra/2)
            details["quarterExample"] = dict(close=sequence[start+elapsed].day, markUSD=round(7000*mark,2),
                nextOpen=sequence[start+elapsed+1].day, exitUSD=round(7000*sale,2))
        result["rules"][rule] = details
    return result


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--daily", type=Path, default=bounce_study.FOLDER)
    p.add_argument("--levels", type=Path, default=breakout_study.FOLDER)
    p.add_argument("--extra-bps", type=float, default=0, help="additional round-trip cost on both strategies")
    p.add_argument("--bills",action="store_true", help="assume idle cash earns the bill rate less 0.1% per year")
    p.add_argument("--output",type=Path)
    args = p.parse_args()
    extra = args.extra_bps/10000
    result = {name:report(prepare(args.daily,args.levels,old,extra,args.bills),extra) for name,old in
              (("modelled",True),("etf",False))}
    text = json.dumps(result, indent=2,allow_nan=False)
    if args.output:
        args.output.write_text(text+"\n",encoding="utf-8")
    else:
        print(text)
