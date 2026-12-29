"""Compare VWAP signals with executable ETF prints. Offline only. See docs/vwap-revisit.md."""
import argparse
import csv
from datetime import date
from itertools import groupby
import json
import math
from pathlib import Path
import random
from statistics import mean

import confirm_study
import market
import today
import trend
import vwap_data

HOLD = .25
RULES = ("flip", "flip30", "direction", "exitVWAP", "aligned", "retest", "trend", "cleanTrend")
# NQ is NOT used as fill data for the ETF tests.
HALF = confirm_study.HALF | set(today.HALF)


def sessions(path):
    """Read one regular session at a time, using bar starts. Do not manufacture zero-volume prints."""
    def read(rows):
        for stamp, *numbers in rows:
            yield (int(float(stamp)), *map(float, numbers))
    with path.open(encoding="utf-8-sig", newline="") as f:
        for day, rows in groupby(read(csv.reader(f)), lambda r: str(market.day_of(r[0]))):
            yield day, list(rows)


def complete(day, bars, width):
    start = market.session(date.fromisoformat(day))[0]
    return (day not in HALF and len(bars) == 390//width and
            all(b[0] == start+i*60*width and all(market.positive(x) for x in b[1:5]) and
                b[3] <= min(b[1], b[4]) <= max(b[1], b[4]) <= b[2] and b[5] >= 0
                for i, b in enumerate(bars)))


def paired(folder, width):
    """Require the same bar grid for all variants, even on dates where a rule does nothing."""
    groups = [iter(sessions(folder/(s+".csv"))) for s in vwap_data.ETF[1:]]
    rows = [next(g, None) for g in groups]
    for day, bars in sessions(folder/"QQQ.csv"):
        for i, g in enumerate(groups):
            while rows[i] and rows[i][0] < day:
                rows[i] = next(g, None)
        if complete(day, bars, width) and all(r and r[0] == day and complete(day, r[1], width) for r in rows):
            yield day, bars, {1: rows[0][1], -1: rows[1][1]}


def switches(bars, averages, every, end, lag=0, keep_ties=True):
    """Direction of a completed bar. A flip sells one fund and buys the other."""
    orders = []
    for when in range(every, end-lag, every):
        if keep_ties and bars[when-1][4] == averages[when-1]:
            continue
        side = 1 if bars[when-1][4] >= averages[when-1] else -1
        if not orders or orders[-1][1] != side:
            orders.append((when+lag, side))
    return orders


def proxy(bars, averages, every=1, keep_ties=True):
    """Recreate the old 3x arithmetic sum and constant $54 notional assumption exactly."""
    orders = switches(bars, averages, every, len(bars), keep_ties=keep_ties)
    legs = []
    for j, (at, side) in enumerate(orders):
        sale = bars[orders[j+1][0]][1] if j+1 < len(orders) else bars[-1][4]
        legs.append(side*(sale/bars[at][1]-1))
    return len(legs), sum(v > 0 for v in legs), 3*sum(legs)


def legacy(path):
    groups = {}
    for day, bars in sessions(path):
        if len(bars) < 380:
            continue
        average = confirm_study.averages(bars)
        period = "2015-17" if day < "2018" else "2018-21" if day < "2022" else "2022-23" if day < "2024" else "2024+"
        groups.setdefault(period, []).append((day, proxy(bars, average), proxy(bars, average, 30)))
    out = {}
    for period, rows in groups.items():
        data = dict(days=len(rows), first=rows[0][0], last=rows[-1][0])
        for col, key in enumerate(("minute", "thirty"), 1):
            def annual(fee):
                equity = math.prod(1+r[col][2]-2*r[col][0]*fee for r in rows)
                return round(100*(equity**(252/len(rows))-1), 2)
            data[key] = dict(trades=round(mean(r[col][0] for r in rows), 2),
                             gross=annual(0), oldCost=annual(3*.000062), oneCent54=annual(.01/54))
        out[period] = data
    return out


def aligned(bars, averages, end, direction, width):
    """Three five-minute closes on the same side, with a VWAP sloping that way over 15 minutes."""
    k = 5//width
    return (end > 3*k and direction*(averages[end-1]-averages[end-3*k-1]) > 0 and
            all(direction*(bars[i][4]-averages[i]) > 0 for i in range(end-1, end-3*k-1, -k)))


def signals(bars, averages, width, context=None):
    """One decision each. Only inspect completed bars up to the decision time."""
    choices = {}
    opening = bars[0][1]
    for minute in range(30, 91, 5):
        end = minute//width
        if end > len(bars):
            break
        close, vwap = bars[end-1][4], averages[end-1]
        direction = trend.side(close, vwap, opening, opening)
        if direction:
            if minute == 30:
                choices["direction"] = (end, direction)
                if aligned(bars, averages, end, direction, width):
                    choices["aligned"] = (end, direction)
            k = 5//width
            old = end-k-1
            touch = (min(b[3] for b in bars[end-k:end]) <= averages[old] if direction > 0 else
                     max(b[2] for b in bars[end-k:end]) >= averages[old])
            if touch and all(direction*(bars[t][4]-averages[t]) > 0 for t in (old, old-k)):
                choices.setdefault("retest", (end, direction))
        if context and minute % 30 == 0:
            previous, move = context
            lower, upper = trend.edges(opening, previous, move[minute//30-1])
            side = trend.side(close, vwap, lower, upper)
            if side:
                choices.setdefault("trend", (end, side))
                if aligned(bars, averages, end, side, width):
                    choices.setdefault("cleanTrend", (end, side))
    return choices


def payout(legs, cent=.01, share=HOLD, fee=0):
    """Each leg rebalances the same fraction of realized equity. One cent per share per side."""
    value = 1.
    for buy, sell in legs:
        value *= 1+share*((sell-cent)*(1-fee)/((buy+cent)*(1+fee))-1)
    return value-1


EXAMPLE = 10_000.  # a round sum for the commission examples


def small_account(legs, minimum, capital=EXAMPLE):
    """Whole shares at 25% of current equity, including one cent slippage and a commission minimum."""
    balance = capital
    for buy, sell in legs:
        count = int(balance*HOLD/(buy+.01))
        if count:
            commission = max(minimum, count*(.005 if minimum == 1 else .0035))
            balance += count*(sell-buy-.02)-2*commission
    return balance/capital-1


def fills(orders, funds, through, close=False):
    legs = []
    for j, (i, side) in enumerate(orders):
        fund = funds[side]
        price = fund[orders[j+1][0]][1] if j+1 < len(orders) else fund[-1][4] if close else fund[through][1]
        legs.append((fund[i][1], price))
    return legs


def one_trade(signal, bars, funds, through, previous, lag, exit_line=None, step=5):
    """The dashboard's opening stop translated into the chosen ETF, also paying opening gaps."""
    if not signal:
        return []
    when, side = signal
    i = when+lag
    if i >= through:
        return []
    fund = funds[side]
    paid = fund[i][1]
    if (bars[i][1]-bars[0][1])*side <= 0:
        return [(paid,paid)]  # the order was already sent. Charge the immediate round trip.
    base = previous or bars[0][1]
    stop = paid*trend.worth(bars[0][1],base,side)/trend.worth(bars[i][1],base,side)
    if exit_line is not None:
        for j in range(when+step, through-lag, step):
            if (bars[j-1][4]-exit_line[j-1])*side < 0:
                through = j+lag
                break
    sale = fund[through][1]
    for bar in fund[i:through]:
        if bar[3] <= stop:
            sale = min(stop, bar[1])
            break
    return [(paid, sale)]


def detail(bars, funds, avg):
    orders = switches(bars, avg, 1, len(bars), keep_ties=False)
    legs = fills(orders, funds, len(bars), close=True)
    n, wins, ref = proxy(bars, avg, keep_ties=False)
    return dict(trades=n, proxyWon=wins, proxyGross=percent(ref), won=sum(b > a for a,b in legs),
                gross=percent(payout(legs,0,1)), net=percent(payout(legs,.01,1)), account=percent(payout(legs)),
                fixed=percent(small_account(legs,1.)))


def percent(x):
    return round(100*x, 4)


def summary(days, key):
    n = len(days)
    trades = sum(row[key][0] for _, row in days)
    peak = equity = 1.
    low = 0.
    for _, row in days:
        equity *= 1+row[key][1]
        peak = max(peak, equity)
        low = min(low,equity/peak-1)
    return dict(days=n, trades=trades, mean=percent(mean(r[key][1] for _,r in days)),
                total=percent(equity-1), drawdown=percent(low), worst=percent(min(r[key][1] for _,r in days)),
                grossMean=percent(mean(r[key][2] for _,r in days)), stressMean=percent(mean(r[key][3] for _,r in days)),
                delayedMean=percent(mean(r[key][4] for _,r in days)), earlyMean=percent(mean(r[key][5] for _,r in days)),
                tiered=percent(mean(r[key][6] for _,r in days)), fixed=percent(mean(r[key][7] for _,r in days)))


def paired_interval(days, key):
    """Paired difference in daily account basis points from the morning-trend control."""
    months = {}
    for day, r in days:
        total, count = months.get(day[:7], (0.,0))
        months[day[:7]] = (total+10000*(r[key][1]-r["trend"][1]),count+1)
    if len(months)<12:
        return None
    blocks = list(months.values())
    rng = random.Random(39)
    draws = []
    for _ in range(2000):
        sample = rng.choices(blocks,k=len(blocks))
        draws.append(sum(a for a,_ in sample)/sum(b for _,b in sample))
    draws.sort()
    return [round(draws[i],3) for i in (50,1949)]


def futures(path, prior):
    """A separate check. The ETF prices here are theoretical $50 funds reset at yesterday's close."""
    for day,bars in sessions(path):
        if day not in prior or not complete(day,bars,1):
            continue
        base = prior[day]
        if abs(bars[0][1]/base-1) > .08:
            continue
        funds = {}
        for side in (1,-1):
            def price(x):
                return 50*trend.worth(x,base,side)
            funds[side] = [(t,price(o),price(h if side>0 else l),price(l if side>0 else h),price(c),v)
                           for t,o,h,l,c,v in bars]
        if all(b[3]>0 for series in funds.values() for b in series):
            yield day,bars,funds


def comparison(folder, width, calendar, proxy_only=False):
    """Every result includes all non-trading days in its matched sample."""
    daily, recent, context_days = [], {}, []
    marks = {}
    full = [d for d in calendar if d not in HALF]
    indices = {d:i for i,d in enumerate(full)}
    path = folder/("NQ.csv" if proxy_only else "QQQ.csv")
    closes = {}
    for day, bars in sessions(path):
        if day in calendar and day not in HALF and complete(day,bars,width):
            closes[day] = bars[-1][4]
        if complete(day,bars,width):
            marks[day] = [bars[0][1], *(bars[t//width-1][4] for t in (30,60,90,120,150))]
    if proxy_only:
        days = list(calendar)
        prior = {d:closes[p] for p,d in zip(days,days[1:]) if p in closes}
        source = futures(path, prior)
    else:
        prior = calendar
        source = paired(folder,width)
    for day, bars, funds in source:
        if day not in indices:
            continue
        avg = confirm_study.averages(bars)
        i = indices[day]
        prev = prior[day]
        history = [marks[d] for d in full[max(0,i-trend.DAYS):i] if d in marks]
        move = trend.usual(history)
        context = (prev, move) if move and abs(bars[0][1]/prev-1) <= .08 else None
        choices = signals(bars, avg, width, context)
        row = {}
        if width==1 and day >= "2026-12":
            recent[day] = detail(bars, funds, avg)
        for key in RULES:
            if key in ("trend", "cleanTrend") and not context:
                continue
            def legs(lag=0, exit_minute=385):
                end = exit_minute//width
                if key.startswith("flip"):
                    return fills(switches(bars, avg, 1 if key=="flip" else 30//width, end, lag), funds, end)
                if key=="exitVWAP":
                    return one_trade(choices.get("direction"), bars, funds, end, prev, lag, avg, 5//width)
                return one_trade(choices.get(key), bars, funds, end, prev, lag)
            base = legs()
            row[key] = (len(base), payout(base), payout(base,0), payout(base,.02,fee=.0002),
                        payout(legs(1)), payout(legs(exit_minute=115)),
                        small_account(base,.35), small_account(base,1.))
            if day in recent:
                recent[day].setdefault("rules",{})[key] = percent(row[key][1])
        daily.append((day,row))
        if context:
            context_days.append((day,row))
    def table(rows, names):
        if not rows:
            return None
        rules = {k:summary(rows,k) for k in names}
        if "trend" in names:
            for k in names:
                rules[k]["delta95"] = paired_interval(rows,k)
        return dict(first=rows[0][0],last=rows[-1][0], rules=rules)
    groups = {"all":daily,"through2021":[x for x in daily if x[0]<"2022"],
              "2022-24":[x for x in daily if "2022"<=x[0]<"2025"],"2025+":[x for x in daily if x[0]>="2025"]}
    return dict(periods={k:table(v,RULES[:-2]) for k,v in groups.items() if v},
                matched=table(context_days,RULES), since2024=table([x for x in context_days if x[0]>="2024"], RULES),
                dates=recent)


def report(folder, history):
    prices = json.loads((history/"QQQ.json").read_bytes())
    calendar = {b[0]:a[4] for a,b in zip(prices,prices[1:])}
    result = {}
    if (folder/"NQ.csv").exists():
        result["proxy"] = legacy(folder/"NQ.csv")
        result["futures"] = comparison(folder,1,calendar,True)
    for key, path, width in (("history",folder,1), ("recent",folder/"1m",1), ("five",folder/"5m",5)):
        if all((path/(s+".csv")).exists() for s in vwap_data.ETF):
            result[key] = comparison(path,width,calendar)
    return result


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=vwap_data.ROOT)
    p.add_argument("--history", type=Path, default=vwap_data.ROOT/"daily")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    data = json.dumps(report(args.folder,args.history), indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(data+"\n",encoding="utf-8")
    else:
        print(data)
