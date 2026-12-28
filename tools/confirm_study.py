"""What buying on two agreeing candles would have earned, minute by minute, with the rule the dashboard shows.

Input are CSV files of one-minute bars without a header: epoch seconds, open, high, low, close, volume.
Only the first agreement of a day counts, between 10:00 and 14:30, bought at the next minute's open with the stop at
the low of the last two 5-minute candles. Costs are 0.05% a side. A minute that touches the stop and the target counts as a loss.
"""
import argparse
from collections import defaultdict
import csv
from datetime import date
import json
from pathlib import Path
import statistics

import daytrade
import market

HALF = set("""2015-11-27 2015-12-24 2016-11-25 2017-07-03 2017-11-24 2018-07-03 2018-11-23 2018-12-24 2019-07-03 2019-11-29
2019-12-24 2020-11-27 2020-12-24 2021-11-26 2022-11-25 2023-07-03 2023-11-24 2024-07-03 2024-11-29 2024-12-24 2025-07-03
2025-11-28 2025-12-24""".split())           # before the calendar of the dashboard begins


def load(path):
    """Regular sessions with at least nine minutes in ten. A silent minute repeats the last price without volume."""
    raw, days = defaultdict(dict), {}
    with path.open(newline="") as f:
        for t, *values in csv.reader(f):
            t = int(float(t))
            if float(values[-1]) > 0:
                raw[t//86400][t//60*60] = tuple(map(float, values))
    for number, bars in sorted(raw.items()):
        day = date.fromordinal(719163+number)
        start, end = market.session(day)
        end = start+210*60 if str(day) in HALF else end
        if day.weekday() > 4 or start not in bars or sum(start <= t < end for t in bars) < .9*(end-start)/60:
            continue
        price, rows = None, []
        for t in range(start, end, 60):
            o, h, l, c, v = bars.get(t) or (price, price, price, price, 0)
            rows.append((t, o, h, l, c, v))
            price = c
        days[str(day)] = rows
    return days


def modelled(index, multiple):
    """A fund that moves by a multiple of the index since the last close."""
    result, order = {}, sorted(index)
    for a, b in zip(order, order[1:]):
        close = index[a][-1][4]
        if abs(index[b][0][1]/close-1) > .08:           # another futures contract, or missing days
            continue
        price = lambda x: 50*(1+multiple*(x/close-1))
        result[b] = [(t, price(o), *sorted((price(h), price(l)), reverse=True), price(c), v) for t, o, h, l, c, v in index[b]]
    return result


def averages(bars):
    amount = volume = 0
    result = []
    for _, _, h, l, c, v in bars:
        amount += (h+l+c)/3*v
        volume += v
        result.append(amount/volume if volume else c)
    return result


def first(fund, index, inverse):
    """The minute whose close completes both confirmations, and the stop under it."""
    lines, others = averages(fund), averages(index)
    fives = [(b[0][0], b[0][1], max(x[2] for x in b), min(x[3] for x in b), b[-1][4]) for b in (fund[i:i+5] for i in range(0, len(fund)-4, 5))]
    for i in range(30, min(300, len(fund)-1)):
        k = i//5                                        # the last candle that closed before this minute began
        five, one = daytrade.agree(fives[k-2], fives[k-1], fund[i][4])
        side = (index[i][4] > others[i])-(index[i][4] < others[i])
        if daytrade.rising(five, one, fund[i][4]-lines[i], side, inverse):
            return i, min(x[3] for x in fund[5*k-10:i+1])


def result(bars, i, stop, reward):
    paid = bars[i][1]
    if paid <= stop:
        return None
    net = lambda price: price*(1-daytrade.FEE)/(paid*(1+daytrade.FEE))-1
    target = paid+reward*(paid-stop) if reward else float("inf")
    for j, (_, o, h, l, _, _) in enumerate(bars[i:]):
        if l <= stop:
            return net(min(o, stop) if j else stop)
        if h >= target:
            return net(max(o, target))
    return net(bars[-1][4])


def run(index, fund, inverse=False):
    found = {"1.5 times the risk": [], "the close": []}
    for day in sorted(fund):
        if len(index.get(day, [])) != len(fund[day]):
            continue
        hit = first(fund[day], index[day], inverse)
        for name, reward in zip(found, (1.5, None)) if hit else ():
            value = result(fund[day], hit[0]+1, hit[1], reward)
            if value is not None:
                found[name].append(value)
    return dict(first=min(fund), last=max(fund), sessions=len(fund), sold_at={k: dict(
        trades=len(v), won=round(sum(x > 0 for x in v)/len(v), 3), mean=round(statistics.mean(v), 6), worst=round(min(v), 4)) for k, v in found.items() if v})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path, help="minutes of the Nasdaq 100, which has to be on the right side of its average")
    parser.add_argument("--fund", type=Path, help="minutes of the fund bought; without it 3x funds are modelled on the index")
    parser.add_argument("--inverse", action="store_true", help="the fund gains when the index falls")
    args = parser.parse_args()
    index = load(args.index)
    if args.fund:
        report = run(index, load(args.fund), args.inverse)
    else:
        report = {"3x": run(index, modelled(index, 3)), "-3x": run(index, modelled(index, -3), True)}
    print(json.dumps(report, indent=2))
