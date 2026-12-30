"""More size for the rules of the first card: unused cash first, then a margin loan, held to what a broker lends on these funds.

python tools/gear_study.py        needs the daily prices kept by bounce_study.py --fetch and breakout_study.py --fetch

The same account as account_study.py with idle money in Treasury bills. A 3x fund needs 75% of its value in equity, so an
account can hold about 1.33 times its worth in them, whatever multiple is asked for. When equity is short at an opening or at
a close, positions are cut there, as a broker would do. tools/leverage.py stresses the short v47 windows instead.
"""
from collections import namedtuple
from datetime import date
import json
from statistics import mean

import account_study
import bounce
import bounce_study
import breakout
import breakout_study

LEVERAGED = .75     # equity a 3x fund needs, three times the usual 25%
SINCE, FEE = account_study.SINCE, bounce_study.FEE
Size = namedtuple("Size", "dip breakout weak_dip weak_breakout most")       # parts of the account for each order, weak: QQQ under its 200-day average


def times(multiple):
    """The usual sizes, enlarged. most is the largest total."""
    dip, part = bounce.SHARE*multiple, breakout.SHARE*multiple
    return Size(dip, part, dip, part, max(1., multiple))


CHOICES = {"x1": times(1), "x1.25": times(1.25), "x1.5": times(1.5), "x2": times(2),
           "cash": Size(.5, .5, .5, .5, 1.), "weak": Size(.25, .25, .5, .5, 1.), "weakest": Size(.25, .25, .625, .625, 1.25), "calm": Size(.25, .25, .25, .25, 1.)}


def account(dips, found, signal, bills, size, first=SINCE, last="9999", fee=FEE, need=LEVERAGED, loan=account_study.LOAN):
    """([(day, value)] after every close, what the loan did). dips, found, signal and bills as in account_study.account."""
    steps = {name: dict(zip(sorted(plain), bounce.follow([plain[d][1] for d in sorted(plain)]))) for name, (plain, _) in dips.items()}
    strong = dict(zip(sorted(signal), bounce.rising([signal[d][1] for d in sorted(signal)])))
    calendar = [d for d in sorted(set(signal).intersection(*(set(f) for _, f in dips.values()))) if first <= d < last]
    cash, held, night, rate, curve = 1., {}, 0., 0., [(calendar[0], 1.)]
    note = dict(borrowed=0, cut=0, short=0)     # days with a loan at the close, forced sales, orders the broker would not take in full
    for before, day in zip(calendar, calendar[1:]):
        rate, years = bills.get(before, rate), (date.fromisoformat(day)-date.fromisoformat(before)).days/365
        cash = (cash+night)*(1+years*(rate-account_study.COSTS if cash+night > 0 else rate+loan))
        price = {n: f[day] for n, (_, f) in dips.items()}
        worth = lambda k: sum(units*price[n][k] for n, units in held.items())

        def margin(k):
            """Sell part of everything when equity no longer covers the funds."""
            nonlocal cash
            missing = need*worth(k)-(cash+worth(k))
            if cash < 0 and missing > 1e-9:
                part = min(1., missing/(need*worth(k)))
                note["cut"] += 1
                for n in held:
                    cash += held[n]*part*price[n][k]*(1-fee)
                    held[n] *= 1-part
        for name in [n for n in held if steps[n][before][0] == "sell"]:
            cash += held.pop(name)*price[name][0]*(1-fee)
        margin(0)
        value, weak = cash+worth(0), not strong.get(before, False)
        for name in [n for n in dips if n not in held and steps[n][before][0] == "buy"]:
            wanted = min((size.weak_dip if weak else size.dip)*value, max(0., cash+(size.most-1)*value))
            money = min(wanted, max(0., (value-need*worth(0))/need/(1+fee)))
            note["short"] += money < wanted-1e-9
            if money > account_study.STILL*value:
                held[name] = money/(price[name][0]*(1+fee))
                cash -= money
        results, part = found.get(day, ()), 0.
        if results:
            wanted = min(size.weak_breakout if weak else size.breakout, max(0., size.most-worth(0)/value)/len(results))
            part = min(wanted, max(0., value-need*worth(0))/need/value/len(results))
            note["short"] += part < wanted-1e-9
        borrowed = max(0., part*len(results)*value-max(0., cash))
        night = part*value*sum(results)-borrowed*(rate+loan)*3/365          # three nights of interest, as over a weekend
        margin(1)
        note["borrowed"] += cash < -1e-3*value or borrowed > 1e-3*value
        curve.append((day, cash+worth(1)))
        if curve[-1][1] <= 0:
            break
    return curve, note


def cash_account(dips, found, signal, size, first=SINCE, last="9999", fee=FEE, wait=True):
    """The same orders in an account that cannot borrow. Idle cash earns nothing.

    wait: the money of a sale can only be spent at the next session, when it has settled. A breakout is worth what was paid
    for it until it is sold. note counts orders that got less than they should, and those that got nearly nothing.
    """
    steps = {name: dict(zip(sorted(plain), bounce.follow([plain[d][1] for d in sorted(plain)]))) for name, (plain, _) in dips.items()}
    strong = dict(zip(sorted(signal), bounce.rising([signal[d][1] for d in sorted(signal)])))
    calendar = [d for d in sorted(set(signal).intersection(*(set(f) for _, f in dips.values()))) if first <= d < last]
    cash, coming, held, night, curve = 1., 0., {}, [], [(calendar[0], 1.)]
    note = dict(orders=0, smaller=0, none=0)

    def spend(wanted, value):
        nonlocal cash
        money = min(wanted, cash)
        note["orders"] += 1
        note["smaller"] += money < .98*wanted
        note["none"] += money < .1*wanted
        money *= money > account_study.STILL*value
        cash -= money
        return money
    for before, day in zip(calendar, calendar[1:]):
        price, weak = {n: f[day] for n, (_, f) in dips.items()}, not strong.get(before, False)
        worth = lambda k: sum(units*price[n][k] for n, units in held.items())
        cash, coming = cash+coming, sum(money*(1+result) for money, result in night)
        for name in [n for n in held if steps[n][before][0] == "sell"]:
            coming += held.pop(name)*price[name][0]*(1-fee)
        if not wait:
            cash, coming = cash+coming, 0.
        value = cash+coming+worth(0)
        for name in [n for n in dips if n not in held and steps[n][before][0] == "buy"]:
            money = spend((size.weak_dip if weak else size.dip)*value, value)
            if money:
                held[name] = money/(price[name][0]*(1+fee))
        night = [(spend((size.weak_breakout if weak else size.breakout)*value, value), result) for result in found.get(day, ())]
        curve.append((day, cash+coming+worth(1)+sum(money for money, _ in night)))
    return curve, note


def load(folder=bounce_study.FOLDER, breaks=breakout_study.FOLDER, last="9999"):
    read = bounce_study.load
    dips = {n: (read(folder, n, signal=True), read(folder, f)) for n, f in bounce.PAIRS.items()}
    return dict(dips=dips, found=account_study.nights(breaks, last=last), signal=read(folder, "QQQ", signal=True),
                bills={d: v[1]/100 for d, v in read(folder, "IRX").items()})


CASH = ("calm", "weak", "x1", "cash")       # choices without a loan


def describe(curve, note):
    ends = {}
    for day, value in curve:
        ends[bounce_study.quarter(day)] = value
    names = sorted(ends)
    quarters = [ends[b]/ends[a]-1 for a, b in zip(names, names[1:])]
    high = deepest = 1.
    for _, value in curve:
        high = max(high, value)
        deepest = min(deepest, value/high)
    return dict(note, quarters=len(quarters), up=sum(x > 0 for x in quarters), mean=round(mean(quarters), 4), worst=round(min(quarters), 4),
                best=round(max(quarters), 4), deepest=round(deepest-1, 4), doubled=sum(x >= 1 for x in quarters))


def odds(last="9999"):
    """One order of each kind: how often it won and what a loss took from it."""
    found, read = {}, bounce_study.load
    for fund in breakout.FUNDS:
        found[f"breakout|{fund}"] = [x for *_, x in breakout_study.trades(breakout_study.load(breakout_study.FOLDER, fund, last), breakout.cost(fund), first="2018-01-01")]
    for index, fund in bounce.PAIRS.items():
        found[f"bounce|{fund}"] = [x for *_, x in bounce_study.trades(read(bounce_study.FOLDER, index, signal=True), read(bounce_study.FOLDER, fund), last=last)]
    return {k: dict(n=len(v), won=round(sum(x > 0 for x in v)/len(v), 3), mean=round(mean(v), 4),
                    loss=round(mean(x for x in v if x <= 0), 4), worst=round(min(v), 4)) for k, v in found.items()}


def compare_rules(last="2026-12-25"):
    """Compare like periods and equal position sizes. Single-order stats do not include account constraints."""
    first = "2018-01-01"
    data = load(last=last)
    data.pop("bills")
    dips = [r for plain, fund in data["dips"].values()
            for _, _, r in bounce_study.trades(plain, fund, first=first, last=last)]
    breaks = [r for d, group in data["found"].items() if first<=d<last for r in group]
    results = {}
    for name, orders, part, entry in (("bounce", dips, .25, 0), ("breakout", breaks, 0, .25),
                                      ("both", [], .25, .25)):
        size = Size(part, entry, part, entry, 1.)
        curve, _ = cash_account(**data, size=size, first="2017-12-29", last=last)
        row = describe(curve, {})
        if orders:
            row.update(n=len(orders), wins=sum(r>0 for r in orders), net=round(mean(orders),6), low=round(min(orders),6))
        results[name] = dict(row, last=curve[-1][0])
    return results


def report(last="9999"):
    data = load(last=last)
    rows = {}
    for name, size in CHOICES.items():
        curve, note = account(size=size, last=last, **data)
        rows[name] = describe(curve, note)
    data.pop("bills")
    cash = {name: describe(*cash_account(size=CHOICES[name], last=last, **data)) for name in CASH}
    return dict(first=curve[0][0], last=curve[-1][0], margin=LEVERAGED, rows=rows, cash=cash, odds=odds(last))


if __name__ == "__main__":
    print("Same cash and dates, 25% per order", json.dumps(compare_rules()))
    result = report()
    for name, row in result["rows"].items():
        print(f"{name:7}", json.dumps(row))
    print("In a cash account, sales can be spent a session later")
    for name, row in result["cash"].items():
        print(f"{name:7}", json.dumps(row))
    print(json.dumps(result["odds"]))
    data = load()
    print("the loan costs 6 points over bills", describe(*account(size=CHOICES["x2"], loan=.06, **data)))
    print("the broker asks for 100%", describe(*account(size=CHOICES["x2"], need=1., **data)))
    for name in CHOICES:
        print(name, "to 2017", describe(*account(size=CHOICES[name], last="2018-01-01", **data)), "\n     later", describe(*account(size=CHOICES[name], first="2017-12-29", **data)))
