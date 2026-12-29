"""Replay the bold trade of tools/double.py on three times 26 plain funds, at the times it was made for and at others.

python tools/double_study.py --fetch      downloads the public daily bars that are not there yet, about 30 seconds

Only two of the funds have a 3x fund with a long history, so all are modelled: fees, borrowing costs and daily resets included. Starts
overlap and markets crash together, so the thousand starts are some seven crashes, not a thousand tries.
"""
import argparse
import bisect
import json
from pathlib import Path
from statistics import fmean, pstdev

import bounce_study
import breadth
import breakout_study
import double

FOLDER = bounce_study.FOLDER.with_name("double")
MARKETS = "SMH SOXX QQQ XLK SPY DIA IWM XLF XLE XBI EEM EWY ITB KRE GDX XRT XLV XLI XLB XME XOP OIH FXI EWZ IYR XLY".split()
FEE, SLIP = .0005, .001             # each side, and once more for a stop
STEP = 7                            # sessions between two starts
ERAS = (("1999", "2004"), ("2004", "2010"), ("2010", "2019"), ("2019", "9999"))


class Market:
    """Closes of the plain fund, prices of three times its daily move, and for every close whether it is such a time."""
    def __init__(self, rows, bills):
        self.days, self.closes, dated = [r[0] for r in rows], [r[4] for r in rows], sorted(bills)
        self.bars, last = [(100.,)*4], 100.
        for a, b in zip(rows, rows[1:]):
            rate = bills[dated[max(0, bisect.bisect_right(dated, a[0])-1)]][1]/100
            times = lambda price: max(.01, 1+3*(price*b[5]/(a[4]*a[5])-1))
            opening, high, low = (last*times(p) for p in (b[1], max(b[1:5]), min(b[1:5])))
            last *= max(.01, times(b[4])-(.0095+2*(rate+.004))/252)
            self.bars.append((opening, high, low, last))
        c, year, span = self.closes, double.YEAR, double.SPAN
        falls = [x/max(c[max(0, i-year+1):i+1])-1 for i, x in enumerate(c)]
        self.fall = [min(falls[max(0, i-span):i+1]) for i in range(len(c))]
        change = [0., *(b/a-1 for a, b in zip(c, c[1:]))]
        self.move = [pstdev(change[i-double.DAYS+1:i+1]) if i > double.DAYS else 0. for i in range(len(c))]

    def fits(self, i, fall=double.FALL, move=double.MOVE):
        return self.fall[i] <= -fall and self.move[i] >= move


def play(market, i, way="half", rule=None, sessions=double.SESSIONS):
    """Bought at the opening after close i. (doubled, change of the account, sessions it took), or None when the data end too early."""
    bars, rule = market.bars, rule or double.WAYS[way]
    if i+sessions+1 >= len(bars):
        return None
    price = bars[i+1][0]
    fills, wanted = [dict(price=price*(1+FEE), shares=rule["first"]/(price*(1+FEE)))], False
    for j in range(i+1, i+sessions+1):
        opening, high, low, close = bars[j]
        shares, cash = sum(f["shares"] for f in fills), 1-sum(f["price"]*f["shares"] for f in fills)
        if wanted:
            fills.append(dict(price=opening*(1+FEE), shares=cash/(opening*(1+FEE))))
            shares, cash, wanted = shares+fills[-1]["shares"], 0., False
        goal, stop = ((1+x-cash)/shares for x in (double.GOAL, -rule["stop"]))
        if low <= stop:                         # the worse one first when a day touches both
            return False, cash+shares*min(stop, opening)*(1-FEE-SLIP)-1, j-i
        if high >= goal:
            return True, cash+shares*max(goal, opening)*(1-FEE)-1, j-i
        wanted = bool(rule["add"]) and len(fills) == 1 and cash+shares*close-1 >= rule["add"]
    return False, cash+shares*bars[i+sessions+1][0]*(1-FEE)-1, sessions


def describe(results):
    results = [r for r in results if r]
    n = len(results)
    if n < 10:
        return dict(starts=n)
    changes, part = sorted(r[1] for r in results), lambda test: round(100*sum(map(test, results))/n, 1)
    return dict(starts=n, doubled=part(lambda r: r[0]), within_63=part(lambda r: r[0] and r[2] <= 63), within_21=part(lambda r: r[0] and r[2] <= 21), won=part(lambda r: r[1] > 0),
                mean=round(100*fmean(changes), 1), median=round(100*changes[n//2], 1), lost_20=part(lambda r: r[1] <= -.2), lost_35=part(lambda r: r[1] <= -.35), worst=round(100*changes[0], 1))


def starts(markets, test, first="1999-06-01", last="9999", step=STEP):
    return [(m, i) for m in markets for i in range(double.YEAR+8, len(m.days)-1) if i % step == 0 and first <= m.days[i] < last and test(m, i)]


def signals(markets, test, later=0):
    """The days of the breadth signal, on every market that passes the test then."""
    found = []
    for m in markets:
        for day in breadth.PAST:
            i = bisect.bisect_left(m.days, day)
            if double.YEAR+8 <= i < len(m.days)-later and m.days[i] == day and test(m, i):
                found.append((m, i+later))
    return found


def stretches(market, gap=40):
    """Runs of such days, with fewer than `gap` sessions between two of them."""
    runs = []
    for i in range(double.YEAR+8, len(market.days)-1):
        if market.fits(i):
            if runs and i-runs[-1][-1] <= gap:
                runs[-1].append(i)
            else:
                runs.append([i])
    return runs


def run(folder, prices=bounce_study.FOLDER):
    bills = bounce_study.load(prices, "IRX")
    markets = {s: Market(breakout_study.load(folder, s), bills) for s in MARKETS}
    every, chips = list(markets.values()), [markets["SMH"], markets["SOXX"]]
    show = lambda name, places, **options: print(f"{name:50}", json.dumps(describe(play(m, i, **options) for m, i in places)))
    now, other = starts(every, Market.fits), starts(every, lambda m, i: not m.fits(i), step=3*STEP)
    for way in double.WAYS:
        print("==", way)
        show("such times, all markets", now, way=way)
        show("such times, chips", starts(chips, Market.fits), way=way)
        show("all other days", other, way=way)
        show("such times, day of the breadth signal", signals(every, Market.fits), way=way)
        show("  bought up to five sessions later", [p for later in range(breadth.FRESH) for p in signals(every, Market.fits, later)], way=way)
        show("  a fall of 30%, any movement", signals(every, lambda m, i: m.fits(i, move=0)), way=way)
        show("  no such fall", signals(every, lambda m, i: not m.fits(i, move=0)), way=way)
        for a, b in ERAS:
            show(f"such times, {a} to {b[:4]}", starts(every, Market.fits, a, b), way=way)
    print("== every breadth signal: markets in such times, doubled, mean, half and full")
    for day in breadth.PAST:
        places = [(m, i) for m, i in signals(every, Market.fits) if m.days[i] == day]
        half, full = ([r for r in (play(m, i, way) for m, i in places) if r] for way in ("half", "full"))
        if half:
            print(day, len(half), "markets, doubled", sum(r[0] for r in half), "and", sum(r[0] for r in full), "mean", round(100*fmean(r[1] for r in half)), "and", round(100*fmean(r[1] for r in full)))
    print("== the chip fund, every day of each such time")
    for days in stretches(markets["SMH"]):
        half, full = ([r for r in (play(markets["SMH"], i, way) for i in days) if r] for way in ("half", "full"))
        if half:
            print(f"{markets['SMH'].days[days[0]]} to {markets['SMH'].days[days[-1]]}", len(half), "days, doubled", sum(r[0] for r in half), "and", sum(r[0] for r in full),
                  "mean", round(100*fmean(r[1] for r in half)), "and", round(100*fmean(r[1] for r in full)))
    print("== other settings, half first, such times, all markets")
    base = double.WAYS["half"]
    for name, change in (("a third first", dict(first=1/3)), ("two thirds first", dict(first=2/3)), ("more after +5%", dict(add=.05)), ("after +15%", dict(add=.15)), ("after +20%", dict(add=.2)),
                         ("stop at -10%", dict(stop=.1)), ("stop at -20%", dict(stop=.2)), ("stop at -25%", dict(stop=.25))):
        show(name, now, rule={**base, **change})
    for name, sessions in (("63 sessions", 63), ("252 sessions", 252)):
        show(name, now, sessions=sessions)
    for name, limits in (("a fall of 20%", dict(fall=.2)), ("a fall of 40%", dict(fall=.4)), ("2% a day", dict(move=.02)), ("4% a day", dict(move=.04))):
        show(name, starts(every, lambda m, i: m.fits(i, **limits)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--folder", type=Path, default=FOLDER)
    args = parser.parse_args()
    if args.fetch:
        breakout_study.fetch(args.folder, MARKETS)
    run(args.folder)
