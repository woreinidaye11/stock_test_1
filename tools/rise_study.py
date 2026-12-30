"""After a sharp rise of SOXL or TQQQ: chase it that day, buy it a day later, or buy the inverse fund. See docs/surge.md.
At the end the short side of the dip rule: SQQQ after a jump of QQQ in a weak market, docs/bounce.md.

python tools/rise_study.py --fetch      reads the public daily bars again, without it the kept ones are used
"""
import argparse
import sys
from pathlib import Path
from statistics import mean

import bounce
import breakout_study

FOLDER = Path(__file__).resolve().parents[1]/".kantu-local"/"rise"
FUNDS = {"SOXL": "SOXS", "TQQQ": "SQQQ"}
COST = .001         # bought and sold
FIRST = "2010-04-01"


def windows(rows):
    """Two closes that are known, the day of the order and the day after it."""
    return ((a, b, c, d) for a, b, c, d in zip(rows, rows[1:], rows[2:], rows[3:]) if c[0] >= FIRST)


def touched(rows, up):
    """Bought once the day is `up` over the last close, or at the opening when it starts higher. Sold at the next opening."""
    for before, last, day, after in windows(rows):
        level = last[4]*(1+up)
        if day[2] >= level:
            yield last[0], last[4] < before[4], after[1]*after[5]/(max(level, day[1])*day[5])-1-COST


def broken(rows, up=None):
    """The breakout order: the opening and half of the last range. After a lower close, or after a close `up` higher."""
    for before, last, day, after in windows(rows):
        level = day[1]+.5*(last[2]-last[3])
        if day[2] >= level > day[1] and (last[4] < before[4] if up is None else last[4] >= before[4]*(1+up)):
            yield last[0], after[1]*after[5]/(level*day[5])-1-COST


def later(rows, inverse, up):
    """Bought at the opening after a close `up` higher and sold one opening later: the fund, and its inverse on the same days."""
    other = {r[0]: r for r in inverse}
    for before, last, day, after in windows(rows):
        if last[4] >= before[4]*(1+up) and day[0] in other and after[0] in other:
            a, b = other[day[0]], other[after[0]]
            yield last[0], after[1]*after[5]/(day[1]*day[5])-1-COST, b[1]*b[5]/(a[1]*a[5])-1-COST


def jumps(rows, fund=None):
    """The rule of bounce.short: (day bought, day sold, net return). Without the inverse fund its price is made from QQQ."""
    closes = [r[4] for r in rows]
    values, over, held, bought = bounce.rsi(closes), bounce.rising(closes), 0, 0
    real = {r[0]: r[1]*r[5] for r in fund or ()}
    for i in range(bounce.TREND-1, len(rows)-1):
        average = mean(closes[i-bounce.MEAN+1:i+1])
        if held and (closes[i] < average or held >= bounce.MOST):
            a, z, held = bought, i+1, 0
            if not fund:
                paid = [rows[a][1]*rows[a][5], *(r[4]*r[5] for r in rows[a:z]), rows[z][1]*rows[z][5]]
                value = 1.
                for x, y in zip(paid, paid[1:]):
                    value *= max(.01, 1-3*(y/x-1))
                yield rows[a][0], rows[z][0], value-1-COST
            elif rows[a][0] in real and rows[z][0] in real:
                yield rows[a][0], rows[z][0], real[rows[z][0]]/real[rows[a][0]]-1-COST
        elif held:
            held += 1
        elif values[i] > bounce.HIGH and closes[i] >= average and not over[i]:
            bought, held = i+1, 1


def line(values):
    values = list(values)
    return (f"{len(values):5} won {100*sum(x > 0 for x in values)/len(values):3.0f}% mean {100*mean(values):+.2f}% worst {100*min(values):.0f}%"
            if values else "    0")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--folder", type=Path, default=FOLDER)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    names = ["QQQ", *FUNDS, *FUNDS.values()]
    if args.fetch:
        args.folder.mkdir(parents=True, exist_ok=True)
        breakout_study.fetch(args.folder, names)
    bars = {s: breakout_study.load(args.folder, s) for s in names}
    strong = dict(zip([r[0] for r in bars["QQQ"]], bounce.rising([r[4] for r in bars["QQQ"]])))
    for fund, inverse in FUNDS.items():
        print(f"{fund}, {bars[fund][0][0]} to {bars[fund][-1][0]}. In brackets: QQQ not over its 200-day average")
        def show(label, trades):
            trades = list(trades)
            print(f"  {label:58} {line(x for _, x in trades)}  ({line(x for d, x in trades if not strong[d])})")
        show("the breakout rule, after a lower close", broken(bars[fund]))
        show("the same order after +5%", broken(bars[fund], .05))
        for up in (.05, .08):
            day = list(touched(bars[fund], up))
            show(f"bought at +{up:.0%} during the day, after a lower close", ((d, x) for d, lower, x in day if lower))
            show(f"bought at +{up:.0%} during the day, after a higher close", ((d, x) for d, lower, x in day if not lower))
            pairs = list(later(bars[fund], bars[inverse], up))
            show(f"bought at the opening after a close of +{up:.0%}", ((d, x) for d, x, _ in pairs))
            show(f"{inverse} instead", ((d, x) for d, _, x in pairs))
    print("SQQQ after a jump of QQQ under its 200-day average")
    print("  made from QQQ since 1999 ", line(x for *_, x in jumps(bars["QQQ"])))
    print("  the real SQQQ since 2010 ", line(x for *_, x in jumps(bars["QQQ"], bars["SQQQ"])))


if __name__ == "__main__":
    main()
