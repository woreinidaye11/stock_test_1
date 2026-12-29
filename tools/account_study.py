"""The rules of the first card in one account: the dip rule, the breakouts, and where the rest of the money waits.

python tools/account_study.py                 needs the daily prices kept by bounce_study.py --fetch and breakout_study.py --fetch

A breakout lasts one night and comes on top of what waits. It is paid with cash and bills first, then with a margin loan, so
QQQ is not sold for it. Dips last for days, so what waits is sold for them. The rest is in QQQ while QQQ closes above its 200-day
average and in Treasury bills otherwise, or in bills all the time. The morning trend is not in here.
"""
import argparse
from datetime import date
import json
from pathlib import Path

import bounce
import bounce_study
import breakout
import breakout_study
import classic_study

SINCE = "2010-03-31"
LOAN = .02          # what the broker adds to the bill rate
COSTS = .001        # a year, of a fund that holds bills
STILL = .02         # of the account: smaller differences between QQQ and bills are left alone


def nights(folder, funds=breakout.FUNDS, last="9999", extra=0.):
    """day -> results of what was bought that day, each until the next opening"""
    found = {}
    for fund in funds:
        for day, _, result in breakout_study.trades(breakout_study.load(folder, fund, last), breakout.cost(fund)+extra):
            found.setdefault(day, []).append(result)
    return found


def account(dips, found, idle, signal, bills, share=bounce.SHARE, stocks=True, size=breakout.SHARE, first=SINCE, last="9999", fee=bounce_study.FEE):
    """[(day, value)] after every close. A breakout counts on the day it is sold.

    dips: name -> (closes of the plain fund, prices of the 3x fund). found: day -> results of the breakouts. bills: day -> yearly rate.
    """
    steps = {}
    for name, (plain, _) in dips.items():
        days = sorted(plain)
        steps[name] = dict(zip(days, bounce.follow([plain[d][1] for d in days])))
    up = dict(zip(sorted(signal), bounce.rising([signal[d][1] for d in sorted(signal)])))
    calendar = [d for d in sorted(set(idle).intersection(*(set(f) for _, f in dips.values()))) if first <= d < last]
    cash, held, rest, night, rate, curve = 1., {}, 0., 0., 0., [(calendar[0], 1.)]
    for before, day in zip(calendar, calendar[1:]):
        rate, years = bills.get(before, rate), (date.fromisoformat(day)-date.fromisoformat(before)).days/365
        cash = (cash+night)*(1+years*(rate-COSTS if cash+night > 0 else rate+LOAN))
        price, opening = {n: f[day] for n, (_, f) in dips.items()}, idle[day][0]
        for name in [n for n in held if steps[n][before][0] == "sell"]:
            cash += held.pop(name)*price[name][0]*(1-fee)
        value = cash+rest*opening+sum(units*price[n][0] for n, units in held.items())
        for name in [n for n in dips if n not in held and steps[n][before][0] == "buy"]:
            money = min(max(0., cash+rest*opening*(1-fee)), share*value)
            if money > STILL*value:
                units = min(rest, max(0., money-cash)/(opening*(1-fee)))
                rest, cash = rest-units, cash+units*opening*(1-fee)-money
                held[name] = money/(price[name][0]*(1+fee))
        change = max(0., cash+rest*opening)*(stocks and up.get(before, False))-rest*opening
        if abs(change) > STILL*value:
            rest += change/(opening*(1+fee) if change > 0 else opening)
            cash -= change if change > 0 else change*(1-fee)
        results, room = found.get(day, ()), max(0., 1-sum(units*price[n][0] for n, units in held.items())/value)
        part = min(size, room/len(results)) if results else 0.
        borrowed = max(0., part*len(results)*value-max(0., cash))
        night = part*value*sum(results)-borrowed*(rate+LOAN)*3/365          # three nights of interest, as over a weekend
        curve.append((day, cash+rest*idle[day][1]+sum(units*price[n][1] for n, units in held.items())))
    return curve


def describe(curve):
    return dict(classic_study.quarters(curve), a_year=round((curve[-1][1]/curve[0][1])**(365.25/(date.fromisoformat(curve[-1][0])-date.fromisoformat(curve[0][0])).days)-1, 3))


def run(folder, breaks, last="9999"):
    load = bounce_study.load
    dips = {n: (load(folder, n, signal=True), load(folder, f)) for n, f in bounce.PAIRS.items()}
    rest = dict(idle=load(folder, "QQQ"), signal=load(folder, "QQQ", signal=True), bills={d: v[1]/100 for d, v in load(folder, "IRX").items()}, last=last)
    found, report = nights(breaks, last=last), {}
    for stocks, name in ((True, "QQQ"), (False, "bills")):
        for share in (1/2, 1/3, 1/4):
            for use, what in ((found, "with breakouts"), ({}, "dips only")):
                report[f"{share:.0%} a dip, rest in {name}, {what}"] = describe(account(dips, use, share=share, stocks=stocks, **rest))
        for a, b in (("2010-03-31", "2015-01-01"), ("2015-01-01", "2020-01-01"), ("2020-01-01", "2024-01-01"), ("2024-01-01", last)):
            report[f"50% a dip, rest in {name}, with breakouts, from {a[:4]}"] = describe(account(dips, found, share=1/2, stocks=stocks, **{**rest, "first": a, "last": min(b, last)}))
        report[f"50% a dip, rest in {name}, breakouts cost another 0.2%"] = describe(account(dips, nights(breaks, last=last, extra=.002), share=1/2, stocks=stocks, **rest))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", type=Path, default=bounce_study.FOLDER)
    parser.add_argument("--breaks", type=Path, default=breakout_study.FOLDER)
    parser.add_argument("--last", default="9999", help="leave out this day and later ones")
    args = parser.parse_args()
    for name, row in run(args.folder, args.breaks, args.last).items():
        print(f"{name:62}", json.dumps(row))
