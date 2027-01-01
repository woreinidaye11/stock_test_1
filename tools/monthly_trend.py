"""Cash trend experiments. Signals are keyed by the close, orders by the next open.

Stock data is optional. Read the pinned market-data archive in memory, never unpack it.
"""
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import io
from math import isfinite
from statistics import fmean, median, pstdev
import tarfile

import backtest
import bounce_study


LONG = {"SMH": "SOXL", "QQQ": "TQQQ", "SPY": "UPRO", "XLK": "TECL",
        "XLF": "FAS", "IWM": "TNA", "XLE": "ERX"}
INVERSE = {"SMH": "SOXS", "QQQ": "SQQQ"}


@dataclass(frozen=True)
class Rule:
    weight: float = .5
    add_to: float = 0.
    dynamic: bool = False
    trail: bool = False
    brake: bool = False


def simulate(days, previous, prices, levels, signals, bullish, rule, fee):
    """At most one position, no automatic daily rebalancing. The reference series
    may differ from the fund traded (and is negated for bearish exposure).
    """
    cash, units = 1., 0.
    held, pending = None, signals.get(previous)
    enter_weight = (.25 if rule.dynamic and previous not in bullish else rule.weight)
    sell = increase = increased = False
    gate, pause, buys, adds, brakes = 1., 0, 0, 0, 0
    curve = {}
    for d in days:
        if sell:
            cash += units*prices[held][d][0]*(1-fee)
            units, held = 0., None
        elif pending:
            held, increased = pending, False
            entry = prices[held][d][0]
            units = cash*enter_weight*(1-fee)/entry
            cash *= 1-enter_weight
            peak, stop = float("-inf"), float("-inf")
            buys += 1
        elif increase:
            o = prices[held][d][0]
            spend = min(cash, max(0., rule.add_to*(cash+units*o)-units*o))
            units += spend*(1-fee)/o
            cash -= spend
            increased = True
            adds += int(spend > 0)
        pending, sell, increase = None, False, False
        close = prices[held][d][1] if held else 0.
        curve[d] = wealth = cash+units*close
        if pause:
            pause -= 1
            if pause:
                continue
            gate = wealth
        gate = max(gate, wealth)
        if rule.brake and wealth <= .88*gate:
            sell, pause = bool(held), 20
            brakes += 1
            continue
        if held:
            level, average, daily_vol, fresh_high = levels[held][d]
            peak = max(peak, level)
            stop = max(stop, peak - abs(peak)*max(.04, 4*daily_vol))
            sell = level < (stop if rule.trail else average)
            increase = (not sell and rule.add_to and not increased and
                        close >= entry*1.08 and fresh_high)
        elif d in signals:
            pending = signals[d]
            enter_weight = (.25 if rule.dynamic and d not in bullish else rule.weight)
    return curve, {"entries": buys, "adds": adds, "brakes": brakes}


def funds(days, previous):
    read = lambda s: bounce_study.load(bounce_study.FOLDER, s)
    prices = {s: read(s) for s in [*LONG.values(), *INVERSE.values()]}
    signals, both, levels, bullish = {}, {}, {}, set()
    ranked, bears = defaultdict(list), defaultdict(list)
    for name, ticker in LONG.items():
        data = read(name)
        dates = sorted(d for d in data if d <= days[-1])
        c = [data[d][1] for d in dates]
        levels[ticker] = {}
        if name in INVERSE:
            levels[INVERSE[name]] = {}
        for i in range(dates.index(previous), len(dates)):
            d, price = dates[i], c[i]
            m20, m50 = fmean(c[i-19:i+1]), fmean(c[i-49:i+1])
            vol = pstdev(c[j]/c[j-1]-1 for j in range(i-19, i+1))
            above = price > max(c[i-20:i])
            levels[ticker][d] = (price, m20, vol, above)
            score = price/c[i-21] + price/c[i-63] - 2
            if name == "QQQ" and price > fmean(c[i-199:i+1]):
                bullish.add(d)
            if above and score > 0 and price > m50 > fmean(c[i-54:i-4]):
                ranked[d].append((score, ticker))
            if name in INVERSE:
                below = price < min(c[i-20:i])
                levels[INVERSE[name]][d] = (-price, -m20, vol, below)
                if below and score < 0 and price < m50:
                    bears[d].append((-score, INVERSE[name]))
    for d in [previous, *days]:
        if ranked[d]:
            signals[d] = max(ranked[d])[1]
        if d not in bullish and bears[d]:
            both[d] = max(bears[d])[1]
        elif d in signals:
            both[d] = signals[d]
    return prices, levels, signals, both, bullish


def member(spells, day):
    return any(start <= day and (not end or day < end) for start, end in spells)


def stock_records(archive, first, last, coverage):
    prefix = f"market-data-{backtest.SNAPSHOT}/data/"
    with tarfile.open(archive, "r:gz") as bundle:
        files = {m.name[len(prefix):]: m for m in bundle if m.isfile() and m.name.startswith(prefix)}

        def rows(key):
            with io.TextIOWrapper(bundle.extractfile(files[key]), encoding="utf-8-sig") as f:
                yield from csv.DictReader(f)

        spells = defaultdict(list)
        for r in rows("_membership.csv"):
            a, b = r["date_added"], r["date_removed"]
            if a <= last and (not b or b > first):
                spells[r["symbol"]].append((a, b))
        sectors = {r["symbol"]: r["sector"] for key in ("_universe.csv", "_constituents.csv")
                   for r in rows(key) if r["sector"]}
        aliases = {"Technology": "Information Technology", "Telecommunications": "Communication Services",
                   "Finance": "Financials", "Basic Materials": "Materials"}
        with bundle.extractfile(files["_errors.txt"]) as f:
            excluded = {line.split(":")[1] for line in f.read().decode().splitlines()
                        if line.startswith(("ticker_reuse:", "removed:"))}
        coverage["members"] = len(spells)
        # Read prices in archive order, avoiding a gzip rewind per stock.
        for sym in sorted(spells, key=lambda s: files[s+".csv"].offset if s+".csv" in files else -1):
            if sym in excluded or sym+".csv" not in files:
                coverage["missing_or_flagged"] += 1
                continue
            if not sectors.get(sym):
                coverage["missing_sector"] += 1
                continue
            sector = aliases.get(sectors[sym], sectors[sym])
            yield sym, sector, spells[sym], rows(sym+".csv")


def leaders(archive, first, last):
    """Strongest sector by median 21d return. Choose among qualifying stocks by
    21d + 63d momentum. Missing sector metadata is never inferred from performance.
    """
    moves = defaultdict(lambda: defaultdict(list))
    best = defaultdict(dict)
    prices, levels, coverage = {}, {}, Counter()
    for name, sector, spans, history in stock_records(archive, first, last, coverage):
        tape, volume, dollar = {}, [], []
        for r in history:
            d = r["date"]
            if d > last:
                break
            o, close, adj, v = (float(r[x]) for x in ("open", "close", "adj_close", "volume"))
            if not all(isfinite(x) and x > 0 for x in (o, close, adj)) or not isfinite(v) or v < 0:
                raise ValueError(f"Invalid stock bar for {name} on {d}")
            tape[d] = o*adj/close, adj
            volume.append(v)
            dollar.append(close*v)
        days = list(tape)
        c = [bar[1] for bar in tape.values()]
        if days != sorted(days) or len(days) != len(volume):
            raise ValueError(f"Duplicate or unsorted dates for {name}")
        active = False
        for i in range(63, len(days)):
            day, x = days[i], c[i]
            if day < first or not member(spans, day) or fmean(dollar[i-19:i+1]) < 50e6:
                continue
            active = True
            strength = x/c[i-21]-1
            moves[day][sector].append(strength)
            if strength <= 0 or not x > fmean(c[i-49:i+1]) > fmean(c[i-54:i-4]):
                continue
            score = strength + x/c[i-63]-1
            avg = fmean(volume[i-20:i])
            breakout = x > max(c[i-20:i]) and volume[i] >= 1.5*avg
            reclaim = (volume[i] >= avg and x > fmean(c[i-9:i+1]) and
                       c[i-1] <= fmean(c[i-10:i]) and
                       all(c[j] > fmean(c[j-9:j+1]) for j in range(i-6, i-1)))
            for kind, ready in (("break", breakout), ("pull", reclaim)):
                if ready:
                    group = best[day, kind]
                    group[sector] = max(group.get(sector, (-float("inf"), "")), (score, name))
                    prices[name] = tape
        coverage["eligible"] += int(active)
    signals = {"break": {}, "pull": {}}
    for d, groups in moves.items():
        ranking = [(median(values), s) for s, values in groups.items() if len(values) >= 5]
        if ranking and max(ranking)[0] > 0:
            top = max(ranking)[1]
            for kind, table in signals.items():
                if top in best[d, kind]:
                    table[d] = best[d, kind][top][1]
    chosen = {s for table in signals.values() for s in table.values()}
    for sym in sorted(chosen):
        tape = prices[sym]
        c = [r[1] for r in tape.values()]
        # The stock runs use MA20 exits, so no volatility estimate is needed.
        levels[sym] = {d: (c[i], fmean(c[i-19:i+1]), 0., c[i] > max(c[i-20:i]))
                       for i, d in enumerate(tape) if i >= 20 and d >= first}
    coverage["signal_names"] = len(chosen)
    return prices, levels, signals, dict(coverage)
