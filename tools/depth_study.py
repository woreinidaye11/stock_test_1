"""If it keeps falling, at which price does buying the rebound pay? Daily bars only, no orders.

python tools/depth_study.py --fetch      keeps five public price histories in .kantu-local/depth
python tools/depth_study.py

Three ways to buy the same fall: a resting limit under the last close, a limit at the level of the dip rule
(tools/bounce.py) which is known the evening before, and the rule itself, bought at the opening after such a close.
"""
import argparse
from statistics import mean, stdev

import bounce
import bounce_study
import breakout_study
import rebound_study

FOLDER = bounce_study.FOLDER.with_name("depth")
SYMBOLS = ("QQQ", "SMH", "TQQQ", "SOXL", "MU")
SINCE, LAST = "2010-04-01", "2026-12-30"        # the close of December 29 is the last one read
COST = .001                                     # both sides
DEPTHS = (.03, .05, .08, .10, .12, .15)
RANGES = (.5, 1, 1.25)                          # of the usual range of a day, over 14 sessions


def levels(closes):
    """After every close: the highest next close at which the dip rule buys. The same level as bounce.threshold, before rounding."""
    up = down = 0.
    result, high = [None], 100/bounce.LOW-1
    for i in range(1, len(closes)):
        change = closes[i]-closes[i-1]
        up, down = (up+max(change, 0))/2, (down+max(-change, 0))/2
        # RSI under LOW after a fall of x: up*high < down+x. When it is that low already, a rise of x is allowed: (up+x)*high < down
        need = up*high-down
        level = closes[i]-(need if need > 0 else need/high)
        result.append(min(level, sum(closes[i-bounce.MEAN+2:i+1])/(bounce.MEAN-1)) if i >= bounce.MEAN else None)
    return result


def falls(closes):
    """Lower closes in a row."""
    result = [0]
    for a, b in zip(closes, closes[1:]):
        result.append(result[-1]+1 if b < a else 0)
    return result


def usual(rows, i, n=14):
    return mean(max(b[2], a[4])-min(b[3], a[4]) for a, b in zip(rows[i-n:i], rows[i-n+1:i+1]))/rows[i][4]


def recovered(closes, start):
    """Index of the opening at which the dip rule sells, for a position that lasts from the close of start on. None if that is not over yet."""
    for i in range(start, len(closes)-1):
        if closes[i] > sum(closes[i-bounce.MEAN+1:i+1])/bounce.MEAN or i-start+1 >= bounce.MOST:
            return i+1


def limits(rows, depth, ranges=False, first=SINCE, cost=COST):
    """A buy limit for one session under every lower close. [(day, sold at the next opening, sold by the rule)]"""
    closes, count, result = [r[4] for r in rows], falls([r[4] for r in rows]), []
    for i in range(30, len(rows)-1):
        if rows[i][0] < first or not count[i-1]:
            continue
        level = closes[i-1]*(1-depth*(usual(rows, i-1) if ranges else 1))
        if rows[i][3] > .9997*level:            # a touch to the cent does not fill for sure
            continue
        paid, sale = min(level, rows[i][1])*rows[i][5], recovered(closes, i)
        value = lambda j: rows[j][1]*rows[j][5]/paid-1-cost
        result.append((rows[i][0], value(i+1), value(sale) if sale else None))
    return result


def entries(plain, fund, first=SINCE, last=LAST, cost=COST):
    """The dip rule bought in three ways. Each way holds one position at a time and sells by the rule.

    touch: a limit at the level of the rule, in the 3x fund, filled when the plain fund trades there.
    'stays' and 'turns' split it by the close of that day, which nobody knows when the order fills.
    """
    closes, by = [r[4] for r in plain], {r[0]: r for r in fund}
    level, rsi = levels(closes), bounce.rsi(closes)
    result, free = {k: [] for k in ("touch", "stays", "turns", "close", "next")}, dict.fromkeys(("touch", "close", "next"), 0)
    for i in range(30, len(plain)-1):
        day = plain[i][0]
        if not first <= day < last or any(plain[j][0] not in by for j in range(i-1, min(i+bounce.MOST+2, len(plain)))):
            continue
        signal = bounce.action(closes[i], sum(closes[i-bounce.MEAN+1:i+1])/bounce.MEAN, rsi[i], 0) == "buy"
        before, today = by[plain[i-1][0]], by[day]
        money = lambda j, paid: by[plain[j][0]][1]*by[plain[j][0]][5]/paid-1-cost
        if i >= free["touch"] and plain[i][3] <= .9997*level[i-1]:
            if plain[i][1] <= level[i-1]:
                paid = today[1]
            else:
                paid = min(max(before[4]*(1+3*(level[i-1]/closes[i-1]-1)), today[3]), today[2])
            sale = recovered(closes, i)
            if sale:
                trade = (day, money(sale, paid*today[5]))
                result["touch"].append(trade)
                result["stays" if signal else "turns"].append(trade)
                free["touch"] = sale
        if signal:
            sale = recovered(closes, i+1)
            for way, j, k in (("close", i, 4), ("next", i+1, 1)):
                if sale and i >= free[way]:         # the rule never sells and buys at the same opening
                    row = by[plain[j][0]]
                    result[way].append((day, money(sale, row[k]*row[5])))
                    free[way] = sale
    return result


def after(rows, n, first="1984"):
    """What followed when the close had been lower exactly n times in a row: changes to the next close and to the fifth."""
    closes, count = [r[4] for r in rows], falls([r[4] for r in rows])
    found = [i for i in range(len(rows)-1) if count[i] == n and rows[i][0] >= first]
    return [(rows[i][0], closes[i+1]/closes[i]-1, closes[i+5]/closes[i]-1 if i+5 < len(rows) else None) for i in found]


def text(values):
    values = [x for x in values if x is not None]
    if len(values) < 2:
        return f"{len(values)} trades"
    wins, losses = [x for x in values if x > 0], [x for x in values if x <= 0]
    return (f"{len(values):4} trades, {len(wins)/len(values):4.0%} won, mean {mean(values):+.2%} ({mean(wins) if wins else 0:+.1%} / {mean(losses) if losses else 0:+.1%}), "
            f"worst {min(values):.0%}, t {mean(values)/stdev(values)*len(values)**.5:.1f}")


def run(folder):
    rows = {s: breakout_study.load(folder, s, LAST) for s in SYMBOLS}
    print("A buy limit under the last close, after a lower close, since", SINCE)
    for s in ("SOXL", "TQQQ", "MU"):
        for depth, ranges in [(x, False) for x in DEPTHS]+[(x, True) for x in RANGES]:
            found = limits(rows[s], depth, ranges)
            print(f"  {s} {depth if ranges else f'{depth:.0%}'}{' ranges' if ranges else ''}: next opening {text([a for _, a, _ in found])}\n      by the rule {text([b for *_, b in found])}")
    days = [r[0] for r in rows["QQQ"]]
    strong = dict(zip(days, bounce.rising([r[4] for r in rows["QQQ"]])))
    before = dict(zip(days[1:], days))
    weak, both = [], []
    for index, fund in bounce.PAIRS.items():
        print("The level of the dip rule,", index, "->", fund)
        for way, found in entries(rows[index], rows[fund]).items():
            print(f"  {way:6}", text([x for _, x in found]))
            under = [(d, x) for d, x in found if not strong[before[d] if way in ("touch", "stays", "turns") else d]]
            print("     QQQ under its 200-day average", text([x for _, x in under]))
            if way == "next":
                weak += under
                both += found
    print("Both funds, next opening:", text([x for _, x in both]))
    print("  under the average", text([x for _, x in weak]), "| the best five left out", text(sorted(x for _, x in weak)[:-5]))
    over = [x for d, x in both if strong[d]]
    sessions = sum(d >= SINCE and not strong[d] for d in days)
    print("  over the average", text(over), "| sessions under it", sessions, "with a signal", len({d for d, _ in weak}))
    print("  under the average since October 2026", [(d, round(x, 3)) for d, x in sorted(weak) if d >= "2026-10"])
    for n in (5, 6, 7):
        found = after(rows["MU"], n)
        print(f"Micron after exactly {n} lower closes: next close {text([a for _, a, _ in found])}\n   five sessions {text([b for *_, b in found])}")
    print("  runs of seven since 2010", [(d, round(a, 3), round(b, 3)) for d, a, b in after(rows["MU"], 7, "2010")])
    print("The same rule on Micron itself:", text([x for _, x in single(rows["MU"])]))
    pool = []
    history = rebound_study.load()
    for s in rebound_study.ALL:
        pool += single([(d, *b[1:5], 1.) for d, b in sorted(history[s].items())], "2017")
    print("On", len(rebound_study.ALL), "chip stocks of today since 2017, without distributions:", text([x for _, x in pool]))


def single(rows, first=SINCE):
    """The dip rule on one stock, bought and sold at openings."""
    prices = {r[0]: (r[1]*r[5], r[4]*r[5]) for r in rows}
    closes = {r[0]: (r[1], r[4]) for r in rows}
    return [(a, x) for a, _, x in bounce_study.trades(closes, prices, first)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fetch", action="store_true", help="download the price histories first")
    if parser.parse_args().fetch:
        breakout_study.fetch(FOLDER, SYMBOLS)
    if not all((FOLDER/f"{s}.json").exists() for s in SYMBOLS):
        parser.error("Run it once with --fetch")
    run(FOLDER)
