"""Rebuild the v71 one-pick research account, with daily marks instead of quarter totals.

Reads the local caches of pick_study only. Orders have priority before their fills are
known. Both leftover runners and cash are carried across month boundaries.
"""
import csv
from collections import defaultdict
from dataclasses import dataclass
from statistics import fmean

import bounce
import bounce_study
import breakout
import breakout_study
import pick_study
import picks
import scan_rules


@dataclass(frozen=True)
class Entry:
    symbol: str
    kind: str
    weak: bool
    price: float | None  # None reserves the evening for an unfilled higher-ranked order.

    def weight(self, sizing):
        if sizing == "full":
            return 1.
        heavy = self.weak and (self.kind == "bounce" or
                               self.kind == "breakout" and (self.symbol == "SOXL" or sizing == "tq50"))
        return (.5 if heavy else .25) * (2 if sizing == "double" else 1)


def large_orders(folder, bars, exits, orders, weak):
    """Rank by trailing turnover and trend before the next open. Cap at the last signal
    date of the archived whole-market study (prices run through March 31).
    """
    ranked = defaultdict(list)
    paths = sorted(folder.glob("*.csv"))
    if not paths:
        raise ValueError(f"No market-days files under {folder}")
    for path in paths:
        name = path.stem
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = [(d, float(c), float(v), tuple(float(x)*float(a)/float(c) for x in (o, h, l, c)))
                    for d, o, h, l, c, a, v in list(csv.reader(stream))[1:]]
        bars[name] = {d: bar for d, _, _, bar in rows}
        closes = [r[1] for r in rows]
        actions = bounce.follow(closes)
        for i, (d, _, _, _) in enumerate(rows[:-1]):
            next_day = rows[i+1][0]
            if actions[i][0] == "sell":
                exits[name].add(next_day)
            if i < 130 or d > "2026-03-20":
                continue
            turnover = sum(r[1]*r[2] for r in rows[i-19:i+1])
            up = closes[i] > fmean(closes[max(0, i-199):i+1])
            ranked[d].append((turnover, name, actions[i][0] == "buy", up, next_day))
    for d, group in ranked.items():
        top = sorted(group, reverse=True)[:scan_rules.LARGE]
        candidates = [(not up, rank, name, day) for rank, (_, name, buy, up, day)
                      in enumerate(top) if buy]
        if candidates:
            _, _, name, day = min(candidates)
            orders.setdefault(day, Entry(name, "large", weak[d], bars[name][day][0]))


def prepare(folder=pick_study.ROOT / ".kantu-local" / "market-days"):
    weak = pick_study.weak_days()
    bars, orders, exits = {}, {}, defaultdict(set)
    # Earlier rules take precedence. A dip on either fund outranks either breakout.
    for index, name in (("SMH", "SOXL"), ("QQQ", "TQQQ")):
        raw = breakout_study.load(breakout_study.FOLDER, name)
        bars[name] = {r[0]: tuple(x*r[5] for x in r[1:5]) for r in raw}
        plain = bounce_study.load(bounce_study.FOLDER, index, signal=True)
        days = sorted(plain)
        for d, day, (action, _) in zip(days, days[1:], bounce.follow([plain[d][1] for d in days])):
            if day < pick_study.FUNDS_FIRST or day > pick_study.LAST:
                continue
            if action == "buy":
                orders.setdefault(day, Entry(name, "bounce", weak[d], bars[name][day][0]))
            elif action == "sell":
                exits[name].add(day)
    for name in ("TQQQ", "SOXL"):
        raw = breakout_study.load(breakout_study.FOLDER, name)
        for before, prior, row in zip(raw, raw[1:], raw[2:]):
            day = row[0]
            if day < pick_study.FUNDS_FIRST or day > pick_study.LAST or day in orders:
                continue
            down = weak[prior[0]]
            step = breakout.distance(before[4], prior[2], prior[3], prior[4])
            if step and (name == "SOXL" or down):
                level = breakout.level(row[1], round(step, 4))
                orders[day] = Entry(name, "breakout", down, level*row[5] if row[2] >= level else None)
    large_orders(folder, bars, exits, orders, weak)
    return bars, orders, exits


@dataclass
class Lot:
    entry: Entry
    shares: float
    last: float
    fee: float
    guard: float = 0.
    running: int = 0
    added: bool = False

    def proceeds(self, price):
        return self.shares * price * (1-self.fee)


def replay(days, data, sizing="base", *, add=False, cost_scale=1., raise_step=1.,
           add_threshold=.08, add_log=None):
    """Opening exits, one new order, intraday stops, close. No same-day stop proceeds
    available for entries. Sizing marks surviving lots at the prior close as in v71.
    """
    bars, orders, exits = data
    cash, held, curve, additions = 1., [], {}, 0
    for d in days:
        survivors = []
        for lot in held:
            e = lot.entry
            if d not in bars[e.symbol]:
                raise ValueError(f"Missing price for an open {e.symbol} lot on {d}")
            o = bars[e.symbol][d][0]
            if lot.running:
                if o <= lot.guard or lot.running > picks.RUN_MOST:
                    cash += lot.proceeds(o)
                    continue
            elif e.kind == "breakout" or d in exits[e.symbol]:
                if not e.weak or o <= e.price:
                    cash += lot.proceeds(o)
                    continue
                lot.shares *= .5
                cash += lot.proceeds(o)
                lot.running, lot.guard = 1, max(e.price, o*(1-picks.TRAIL))
            elif o <= lot.guard:
                cash += lot.proceeds(o)
                continue
            survivors.append(lot)
        held = survivors
        entry = orders.get(d)
        if entry and entry.price is not None:
            equity = cash + sum(p.shares*p.last for p in held)
            spend = min(cash, equity*entry.weight(sizing))
            if spend > .03*equity:
                fee = (.001 if entry.kind == "large" else .0005)*cost_scale
                guard = .8*entry.price if entry.kind == "large" else 0.
                held.append(Lot(entry, spend*(1-fee)/entry.price, entry.price, fee, guard))
                cash -= spend
        elif not entry and add:
            # Refill one winning half once, only if the prior close qualified and
            # there was no primary order (even an unfilled one). Keep its old stop.
            for lot in held:
                if lot.running > 1 and not lot.added and lot.last >= (1+add_threshold)*lot.entry.price:
                    o = bars[lot.entry.symbol][d][0]
                    spend = min(cash, lot.shares*o/(1-lot.fee))
                    if spend > 0:
                        if add_log is not None:
                            add_log.append((d, lot.entry.symbol, spend))
                        lot.shares += spend*(1-lot.fee)/o
                        cash -= spend
                        additions += 1
                        lot.added = True
                    break
        survivors = []
        for lot in held:
            _, high, low, lot.last = bars[lot.entry.symbol][d]
            if low <= lot.guard:
                cash += lot.proceeds(lot.guard)
                continue
            if lot.running:
                new = high*(1-picks.TRAIL)
                if new >= lot.guard*raise_step:
                    lot.guard = new
                lot.running += 1
            survivors.append(lot)
        held = survivors
        curve[d] = cash + sum(p.shares*p.last for p in held)
    return curve, additions
