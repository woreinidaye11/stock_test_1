"""Replay the rule of tools/bounce.py, and the stops, short trades and overnight trades that were turned down.

    python tools/bounce_study.py --fetch      # some ten public price histories, kept in .kantu-local/bounce
    python tools/bounce_study.py

Decisions are made after a close and traded at the next open. The funds TQQQ and SOXL exist since 2010. Before that
they are modelled from the plain funds, with fees and the borrowing costs of the time.
"""
import argparse
import bisect
from datetime import date, datetime, timezone
import json
import random
import statistics
import time
import urllib.request
from pathlib import Path

import bounce
import market
import today


FOLDER = Path(__file__).resolve().parents[1]/".kantu-local"/"bounce"
SYMBOLS = ["QQQ", "SMH", "SPY", "TQQQ", "SOXL", "SQQQ", "SOXS", "^IRX"]
FEE = .0005         # each side, for these very liquid funds
SINCE = "2010-03-31"   # both 3x funds exist, and the next quarter counts from its first session


def fetch(folder, symbols=None):
    folder.mkdir(parents=True, exist_ok=True)
    clock = market.market_clock(time.time())
    for symbol in dict.fromkeys(symbols or SYMBOLS):
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1=0&period2={int(time.time())}&interval=1d"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            doc = json.load(r)["chart"]["result"][0]
        quote, adjusted = doc["indicators"]["quote"][0], doc["indicators"]["adjclose"][0]["adjclose"]
        rows = []
        for t, o, c, a in zip(doc["timestamp"], quote["open"], quote["close"], adjusted):
            day = datetime.fromtimestamp(t+doc["meta"]["gmtoffset"], timezone.utc).strftime("%Y-%m-%d")
            if day > clock["day"] or day == clock["day"] and (clock["open"] or doc["meta"]["regularMarketTime"] < clock["close"]):
                continue
            if None not in (o, c, a) and c:
                rows.append((day, o*a/c, a, o, c))
        if not rows:
            raise ValueError("Missing completed sessions: "+symbol)
        path = folder/f"{symbol.strip('^')}.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(rows, allow_nan=False), encoding="utf-8")
        temp.replace(path)
        time.sleep(1)


def load(folder, symbol, *, signal=False):
    """Signal uses the dashboard close. Portfolio accounting includes distributions."""
    rows = json.loads((folder/f"{symbol}.json").read_text(encoding="utf-8"))
    if signal and any(len(r) != 5 for r in rows):
        raise ValueError("Signal prices missing. Refresh the old snapshot with --fetch.")
    i = 3 if signal else 1
    return {r[0]: (r[i], r[i+1]) for r in rows}


def modelled(plain, bills, multiple=3):
    """A daily multiple of the plain fund: 0.95% fees a year, and the bill rate plus 0.4% on what is borrowed."""
    days, rates = sorted(plain), sorted(bills)
    value, result = 100., {days[0]: (100., 100.)}
    for a, b in zip(days, days[1:]):
        rate = bills[rates[max(0, bisect.bisect_right(rates, a)-1)]][1]/100
        opening = value*max(.01, 1+multiple*(plain[b][0]/plain[a][1]-1))
        value *= max(.01, 1+multiple*(plain[b][1]/plain[a][1]-1)-(.0095+(multiple-1)*(rate+.004))/252)
        result[b] = opening, value
    return result


def whole(data):
    """A day missing for one fund would lose a sale without a word, so stop instead."""
    for symbol, rows in data.items():
        lost = [d for d in data["QQQ"] if d >= min(rows) and d not in rows]
        if lost:
            raise ValueError(f"{symbol} has no prices for {', '.join(lost[:3])}. Run --fetch again")


def buying(low=bounce.LOW, every=False):
    """bounce.follow with other purchases and the same sale. An RSI limit of 101 buys after any close at or under
    the 5-day average, every buys whenever nothing is held."""
    def follow(closes, start=30):
        values, held, steps = bounce.rsi(closes), 0, []
        for i, price in enumerate(closes):
            average, step = sum(closes[max(0, i-bounce.MEAN+1):i+1])/bounce.MEAN, "wait"
            if held:
                step = bounce.action(price, average, values[i], held)
            elif i >= start and (every or values[i] < low and price <= average):
                step = "buy"
            steps.append((step, held))
            held = held+1 if step == "hold" else 1 if step == "buy" else 0
        return steps
    return follow


def trades(plain, fund, first=SINCE, last="9999", fee=FEE, follow=bounce.follow):
    """[(entry day, exit day, result)] of the rule on one pair, whatever the size."""
    days = sorted(plain)
    steps, result, bought = follow([plain[d][1] for d in days]), [], None
    for (action, _), day in zip(steps, days[1:]):
        if day not in fund or not first <= day < last:
            bought = None
        elif action == "buy":
            bought = day
        elif action == "sell" and bought:
            result.append((bought, day, fund[day][0]/fund[bought][0]*(1-fee)**2-1))
            bought = None
    return result


def any_day(plain, fund, first=SINCE, fee=FEE):
    """The same exit after a purchase on every single day. What is left over for waiting for a fall."""
    days = sorted(plain)
    closes, result = [plain[d][1] for d in days], []
    for i in range(30, len(days)-1):
        if days[i+1] < first or days[i+1] not in fund:
            continue
        for j in range(i+1, min(i+bounce.MOST, len(days)-2)+1):
            if j == i+bounce.MOST or closes[j] > sum(closes[j-bounce.MEAN+1:j+1])/bounce.MEAN:
                result.append(fund[days[j+1]][0]/fund[days[i+1]][0]*(1-fee)**2-1)
                break
    return result


def account(pairs, share=bounce.SHARE, first=SINCE, last="9999", fee=FEE, idle=None, trend=True, signal=None, stop=None, above=False, follow=bounce.follow, extra=None,
            entry_scale=None, idle_gate=None):
    """Value of an account after every close. pairs: name -> (plain fund, 3x fund).

    idle is the fund that holds the rest of the money, with trend only above its 200-day average.
    Two changes that were turned down: stop also sells after a close of the 3x fund that far under its purchase,
    and above only buys while the plain fund is over its own 200-day average. Both then wait for the next signal.
    extra adds day trades of tools/trend_study.py, as day -> change of the account, on days without a 3x fund.
    entry_scale and idle_gate are optional day-indexed decisions fixed BEFORE that day's open.
    Missing days use the original rule. A smaller budget applies to new purchases only.
    """
    steps, high, paid = {}, {}, {}
    for name, (plain, _) in pairs.items():
        days = sorted(plain)
        closes = [plain[d][1] for d in days]
        steps[name], high[name] = dict(zip(days, follow(closes))), dict(zip(days, bounce.rising(closes)))
    basis = signal or idle
    up = dict(zip(sorted(basis), bounce.rising([basis[d][1] for d in sorted(basis)]))) if idle else {}
    calendar = [d for d in sorted(set.intersection(*(set(p) & set(f) for p, f in pairs.values()))) if first <= d < last]
    cash, shares, rest, value, curve = 1., {}, 0., 1., [(calendar[0], 1.)]
    for before, day in zip(calendar, calendar[1:]):
        for name, (_, fund) in pairs.items():
            if name in shares and (steps[name][before][0] == "sell" or stop and fund[before][1] <= paid[name]*(1-stop)):
                cash += shares.pop(name)*fund[day][0]*(1-fee)
        buying = [n for n in pairs if steps[n][before][0] == "buy" and n not in shares and (high[n][before] or not above)]
        # Equal budgets decided at the prior close. The cash actually released at the open
        # (including sale costs) can be less after an overnight gap. Never borrow the difference.
        scale = entry_scale.get(day, 1.) if entry_scale is not None else 1.
        if not 0 <= scale <= 1:
            raise ValueError("Entry scale must be between zero and one")
        budget = share*value*len(buying)*scale
        keep = bool(idle) and (not trend or up[before]) and (idle_gate is None or idle_gate.get(day, True))
        if idle and rest:
            price = idle[day][0]
            units = min(rest, max(0., budget-cash)/(price*(1-fee))) if keep else rest
            cash += units*price*(1-fee)
            rest -= units
        money = min(cash, budget)/len(buying) if buying else 0.
        cash = max(0., cash-money*len(buying))
        for name in buying:
            paid[name] = pairs[name][1][day][0]
            shares[name] = money*(1-fee)/paid[name]
        if keep and cash > 0:
            rest += cash*(1-fee)/idle[day][0]
            cash = 0.
        if extra and not shares:                # a loss can leave a small debt until QQQ is next sold
            cash += extra.get(day, 0.)*(cash+(rest*idle[day][0] if idle else 0))
        value = cash+(rest*idle[day][1] if idle else 0)+sum(n*pairs[name][1][day][1] for name, n in shares.items())
        curve.append((day, value))
    return curve


def ends(curve, key):
    last = {}
    for day, value in curve:
        last[key(day)] = value
    names = list(last)
    return {b: round(last[b]/last[a]-1, 4) for a, b in zip(names, names[1:])}


def quarter(day):
    return f"{day[:4]}Q{(int(day[5:7])+2)//3}"


def finished(curve, key):
    """Only complete calendar quarters or years. The first partial period is not a return."""
    results, last = ends(curve, key), curve[-1][0]
    if key(str(today.after(date.fromisoformat(last)))) == key(last):
        results.pop(key(last), None)
    return results


def describe(curve):
    """Complete quarters and years, what the running quarter has brought so far, and the deepest fall from a high, all at closes."""
    quarters, years, top, fall = finished(curve, quarter), finished(curve, lambda d: d[:4]), 0, 0
    for _, value in curve:
        top = max(top, value)
        fall = min(fall, value/top-1)
    q, y = list(quarters.values()), list(years.values())
    running = {k: v for k, v in ends(curve, quarter).items() if k not in quarters}
    return dict(quarters=len(q), up=sum(x > 0 for x in q), mean=round(statistics.mean(q), 4), median=round(statistics.median(q), 4),
                worst=min(q), best=max(q), running=running, year_mean=round(statistics.mean(y), 4) if y else None, year_worst=min(y, default=None),
                deepest_fall=round(fall, 4), by_quarter=quarters, by_year=years)


def ahead(curve, other, draws=4000, block=4):
    """How much more an average quarter brought than another account, with a 95% interval from random blocks of a year."""
    a, b = finished(curve, quarter), finished(other, quarter)
    gaps, rng, means = [a[q]-b[q] for q in a], random.Random(1), []
    for _ in range(draws):
        first = [rng.randrange(len(gaps)) for _ in range(-(-len(gaps)//block))]
        means.append(statistics.fmean(gaps[(i+k) % len(gaps)] for i in first for k in range(block)))
    means.sort()
    return dict(mean=round(statistics.fmean(gaps), 4), low=round(means[draws//40], 4), high=round(means[-draws//40], 4), better=sum(x > 0 for x in gaps), quarters=len(gaps))


def starts(curve, sessions=63):
    """What a start on any day had become after about a quarter, and what it had been at a close on the way."""
    values = [v for _, v in curve]
    ends = [values[i+sessions]/values[i]-1 for i in range(len(values)-sessions)]
    lows = [min(values[i+1:i+sessions+1])/values[i]-1 for i in range(len(values)-sessions)]
    tops = [max(values[i+1:i+sessions+1])/values[i]-1 for i in range(len(values)-sessions)]
    part = lambda rows, x: round(sum(v <= x for v in rows)/len(rows), 3)
    return dict(starts=len(ends), lost=part(ends, 0), down_10=part(ends, -.1), down_20=part(ends, -.2), median=round(statistics.median(ends), 4),
                worst=round(min(ends), 4), best=round(max(ends), 4), seen_down_10=part(lows, -.1), seen_down_20=part(lows, -.2),
                seen_doubled=round(sum(x >= 1 for x in tops)/len(tops), 3))


def summary(results):
    if not results:
        return dict(trades=0)
    won, lost = [x for x in results if x > 0], [x for x in results if x <= 0]
    return dict(trades=len(results), won=round(len(won)/len(results), 3),
                gain=round(statistics.mean(won), 4) if won else None, loss=round(statistics.mean(lost), 4) if lost else None,
                mean=round(statistics.mean(results), 4), worst=round(min(results), 4))


def rises(plain, inverse, high=95):
    """The mirror image: buy the 3x inverse fund after an RSI above `high`, sell after a close below the average."""
    days = sorted(d for d in plain if d in inverse)
    closes = [plain[d][1] for d in days]
    values, result, i = bounce.rsi(closes), [], 30
    while i < len(days)-1:
        average = lambda k: sum(closes[k-bounce.MEAN+1:k+1])/bounce.MEAN
        if values[i] > high and closes[i] >= average(i):
            j = i+1
            while j < len(days)-2 and closes[j] >= average(j) and j-i < bounce.MOST:
                j += 1
            result.append(inverse[days[j+1]][0]/inverse[days[i+1]][0]*(1-FEE)**2-1)
            i = j
        i += 1
    return result


def gaps(plain, fund, low=-.035, high=-.02, after=(0, 1, 4)):
    """Group regular opens by their gap from the preceding close. Never bridge gaps in the traded fund."""
    days, result = sorted(plain), {}
    for k in after:
        result[f"close_{k+1}"] = summary([fund[days[i+k]][1]/fund[days[i]][0]*(1-FEE)**2-1 for i in range(1, len(days)-k)
                                          if days[i] in fund and days[i+k] in fund and
                                          low <= round(plain[days[i]][0]/plain[days[i-1]][1]-1, 10) < high])
    return result


def nights(fund, fee=FEE):
    """Buy at every close, sell at the next open."""
    days = [d for d in sorted(fund) if d >= SINCE]
    results = [fund[b][0]/fund[a][1]*(1-fee)**2-1 for a, b in zip(days, days[1:])]
    curve = [(days[0], 1.)]
    for day, x in zip(days[1:], results):
        curve.append((day, curve[-1][1]*(1+x)))
    return dict(summary(results), quarters={k: v for k, v in describe(curve).items() if k in ("quarters", "up", "mean", "worst", "deepest_fall")})


def run(folder):
    data = {s.strip("^"): load(folder, s.strip("^")) for s in SYMBOLS}
    bills = data.pop("IRX")         # the bond market has other holidays
    whole(data)
    prices = {s: load(folder, s, signal=True) for s in (*bounce.PAIRS, "SPY")}
    periods = dict(since_2010=({name: (prices[name], data[fund]) for name, fund in bounce.PAIRS.items()}, SINCE, "9999"),
                   modelled_2001_to_2010=({name: (prices[name], modelled(data[name], bills)) for name in bounce.PAIRS}, "2001-06-01", "2010-04-01"))
    idle = dict(idle=data[bounce.IDLE], signal=prices[bounce.IDLE])
    ways = dict(half={}, third=dict(share=1/3), quarter=dict(share=.25), half_and_idle_cash=dict(idle=None, signal=None))
    other = {**{f"sold_after_a_loss_of_{100*x:.0f}": dict(stop=x) for x in (.08, .12, .2)}, "only_above_200_days": dict(above=True),
             "rsi_under_7_5": dict(follow=buying(7.5)), "rsi_under_7_5_quarter": dict(follow=buying(7.5), share=.25), "rsi_under_10": dict(follow=buying(10)),
             "any_close_under_the_average": dict(follow=buying(101)), "any_close_under_the_average_quarter": dict(follow=buying(101), share=.25),
             "every_day": dict(follow=buying(every=True)), "every_day_quarter": dict(follow=buying(every=True), share=.25),
             "no_falls_bought": dict(share=0), "quarter_and_always_in_qqq": dict(share=.25, trend=False), "costs_of_0_2": dict(fee=.002), "costs_of_0_2_quarter": dict(share=.25, fee=.002)}
    result = dict(until=max(data["QQQ"]))
    for period, (pairs, first, last) in periods.items():
        curves = {name: account(pairs, first=first, last=last, **{**idle, **choice}) for name, choice in {**ways, **other}.items()}
        plain = [(d, v[1]) for d, v in sorted(data["QQQ"].items()) if first <= d < last]
        curves["holding_qqq"] = [(d, v/plain[0][1]) for d, v in plain]
        single = {name: [x for *_, x in trades(*pair, first, last)] for name, pair in pairs.items()}
        late = [fund[sold][0]/fund[bought][1]*(1-FEE)**2-1 for plain, fund in pairs.values()
                for bought, sold, _ in trades(plain, fund, first, last)]
        every, years = sum(single.values(), []), len(plain)/252
        after = {name: starts(curves[name]) for name in (*ways, "any_close_under_the_average", "every_day", "every_day_quarter", "holding_qqq")}
        more = {name: [x for pair in pairs.values() for *_, x in trades(*pair, first, last, follow=follow)]
                for name, follow in (("any_close_under_the_average", buying(101)), ("every_day", buying(every=True)))}
        result[period] = dict(
            trades=dict(all=summary(every), a_year=round(len(every)/years, 1), mean_without_best_5=round(statistics.mean(sorted(every)[:-5]), 4), each={k: summary(v) for k, v in single.items()}),
            account={k: describe(curves[k]) for k in (*ways, "holding_qqq")}, ahead_of_qqq={k: ahead(curves[k], curves["holding_qqq"]) for k in ways},
            after_63_sessions=after, turned_down={k: describe(curves[k]) for k in other},
            entered_at_close_instead_of_open=summary(late),
            same_exit_on_any_day=summary([x for pair in pairs.values() for x in any_day(*pair, first)]) if last == "9999" else None,
            more_trades={k: dict(summary(v), a_year=round(len(v)/years, 1)) for k, v in more.items()})
    return dict(result, plain_funds_since_1999={name: summary([x for *_, x in trades(prices[name], data[name], "1999-06-01")]) for name in ("QQQ", "SMH", "SPY")},
                every_night={name: dict(before_costs=nights(data[name], 0), after_costs=nights(data[name])) for name in ("SOXL", "QQQ")},
                sell_the_rise={inverse: summary(rises(prices[name], data[inverse])) for name, inverse in (("QQQ", "SQQQ"), ("SMH", "SOXS"))},
                soxs_open_7_to_10_higher=gaps(load(folder, "SOXS", signal=True), data["SOXS"], .07, .10),
                chips_open_2_to_3_5_lower={fund: gaps(prices["SMH"], data[fund]) for fund in ("SOXS", "SOXL")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=FOLDER)
    parser.add_argument("--fetch", action="store_true", help="download the price histories first")
    args = parser.parse_args()
    if args.fetch:
        fetch(args.data)
    if not all((args.data/f"{s.strip('^')}.json").exists() for s in SYMBOLS):
        parser.error("Run it once with --fetch")
    print(json.dumps(run(args.data), indent=2, allow_nan=False))
