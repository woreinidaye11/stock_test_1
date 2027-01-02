"""Point-in-time US breadth, failed leadership and relative strength. Units are
percentage points. Operates on the scanner's frozen quotes, without extra polling.
"""
from collections import defaultdict
from math import isfinite
from statistics import median

import setups


def valid(x):
    return type(x) in (int, float) and isfinite(x)


def history(prices):
    """Newest first, including the snapshot. No backfilling missing closes."""
    if len(prices) < 22 or not all(prices[:22]):
        return {}
    prior = prices[1:21]
    return dict(peakAgo=prior.index(max(prior))+1,
                offHigh=round(100*(prices[0]/max(prior)-1), 3),
                below9=prices[0] < sum(prices[:9])/9)


def supplement(rows, days, cached_prices):
    """Annotate old snapshots in memory only. Never take today's close from the
    daily cache. Reject a different adjustment basis or a missing session.
    """
    names = set(" ".join(setups.THEMES.values()).split())
    for r in rows:
        if (r.get("symbol") not in names or r.get("lag") or "peakAgo" in r
                or not all(valid(r.get(k)) and r[k] > 0 for k in ("price", "close"))):
            continue
        past = cached_prices(r["symbol"])
        values = [past.get(d) for d in days[1:]]
        if len(values)!=21 or not all(valid(x) and x>0 for x in values):
            continue
        if abs(values[0]/r["close"]-1) > .0005:
            continue
        if valid(r.get("month")) and abs(100*(r["price"]/values[-1]-1)-r["month"]) > .05:
            continue
        r.update(history([r["price"], *values]), reconstructed=True)


def breadth(rows, field):
    values = [r[field] for r in rows if valid(r.get(field))]
    return round(100*sum(x > 0 for x in values)/len(values), 2) if values else None


def turning(up, prior, index, previous):
    if not valid(up) or not valid(index):
        return "unknown"
    if up <= 35 and index < 0:
        return "turnDown" if valid(prior) and prior >= 55 and valid(previous) and previous > 0 else "weak"
    if up >= 65 and index > 0:
        return "turnUp" if valid(prior) and prior <= 45 and valid(previous) and previous < 0 else "strong"
    if (up < 40 and index > 0) or (up > 60 and index < 0):
        return "divergent"
    return "mixed"


def failure(r):
    """Yesterday's run-up from the 21-session base and today's actual fade.
    Old archives do not have the 20-day high. Keep that distinction visible.
    """
    m, d, pos = r.get("month"), r.get("change"), r.get("position")
    if not all(valid(x) for x in (m, d, pos)) or d <= -100:
        return None
    was_hot = (100+m)/(100+d) >= 1.12
    near_peak = r.get("peakAgo", 1) <= 5
    return was_hot and near_peak and d <= -2 and pos <= .35


def group(name, rows, total, qqq):
    n = len(rows)
    up = breadth(rows, "change")
    prev = breadth(rows, "previous")
    available = [r for r in rows if failure(r) is not None]
    failed = [r["symbol"] for r in available if failure(r)]
    weak = sum(r.get("below9") is True for r in rows)
    known = sum("below9" in r for r in rows)
    edge = None
    if n and valid(qqq):
        edge = round(median(r["change"] for r in rows)-qqq, 2)
    enough = n >= 3 and n >= total*.6 and edge is not None
    state = "unknown"
    if enough:
        state = "mixed"
        if up <= 35 and edge < 0:
            state = "weak"
            if len(failed) >= max(2, .4*n) and len(available) >= n*.6 and edge <= -1:
                recent = sum("peakAgo" in r and failure(r) for r in available)
                confirmed = recent >= max(2, .4*n) and known >= .6*n and weak > n/2
                state = "breakdown" if confirmed else "topWatch"
        elif up >= 65 and edge > 0:
            state = "recovery" if valid(prev) and prev <= 35 and sum(valid(r.get("previous")) for r in rows) >= .6*n else "strong"
    return dict(name=name, n=n, total=total, up=up, prior=prev, edge=edge, state=state,
                failed=sorted(failed), tested=len(available), below9=weak, known=known,
                exact=sum("peakAgo" in r for r in available),
                reconstructed=sum(bool(r.get("reconstructed")) for r in available))


def ranks(rows, qqq, peer):
    """Compare like horizons against QQQ. The score is a ranking, not odds."""
    fields = ("change", "week", "month")
    if not all(valid(qqq.get(k)) for k in fields):
        return [], []
    longs, shorts = [], []
    for r in rows:
        if not all(valid(r.get(k)) for k in fields):
            continue
        d, w, m = [round(r[k]-qqq[k], 2) for k in fields]
        sector = r.get("sector")
        if sector not in peer:
            continue
        vs = round(r["change"]-peer[sector], 2)
        score = round(.4*d+.4*w+.2*m, 2)
        if d > 0 and w > 0 and vs > 0 and score > 0:
            target = longs
        elif d < 0 and w < 0 and vs < 0 and score < 0:
            target = shorts
        else:
            continue
        target.append(dict(symbol=r["symbol"], sector=sector, day=d, week=w, month=m,
                           peer=vs, score=score, change=r["change"], price=r["price"]))
    def top(pool, sign):
        count, chosen = defaultdict(int), []
        for r in sorted(pool, key=lambda x: (-sign*x["score"], x["symbol"])):
            if count[r["sector"]] < 2:
                chosen.append(r)
                count[r["sector"]] += 1
                if len(chosen) == 5:
                    break
        return chosen
    return top(longs, 1), top(shorts, -1)


def evaluate(report, previous=None):
    by = {r["symbol"]: r for r in report.get("rows", []) if not r.get("lag")
          and valid(r.get("change")) and valid(r.get("price")) and r["price"] > 0}
    stocks = [r for r in by.values() if r.get("stock")]
    q = by.get("QQQ", {})
    index = q.get("change")
    up, prior = breadth(stocks, "change"), breadth(stocks, "previous")
    if sum(valid(r.get("previous")) for r in stocks) < .6*len(stocks):
        prior = None
    enough = len(stocks) >= 20 and len(by) >= .5*report.get("requested", 0)
    state = turning(up, prior, index, q.get("previous")) if enough else "unknown"
    sectors = defaultdict(list)
    for r in stocks:
        if r.get("sector") and r["sector"] != "未分类":
            sectors[r["sector"]].append(r)
    peer = {s: median(x["change"] for x in pool) for s, pool in sectors.items() if len(pool) >= 3}
    strong, weak = ranks(stocks, q, peer) if enough else ([], [])
    themes = []
    for name, symbols in setups.THEMES.items():
        names = symbols.split()
        samples = [by[k] for k in names if k in by and by[k].get("stock")]
        item = group(name, samples, len(names), index)
        item["members"] = [r["symbol"] for r in samples]
        themes.append(item)
    market = dict(state=state, up=up, prior=prior, index=index, stocks=len(stocks),
                  advancing=sum(r["change"]>0 for r in stocks), declining=sum(r["change"]<0 for r in stocks),
                  week=breadth(stocks, "week"), median=round(median(r["change"] for r in stocks), 2) if stocks else None)
    result = dict(market=market, themes=themes, strong=strong, weak=weak)
    if previous and previous.get("updated", 0) < report.get("updated", 0):
        old = previous.get("leadership") or {}
        marks = []
        for side in ("strong", "weak"):
            for p in old.get(side, []):
                row = by.get(p["symbol"])
                move = None
                if row and valid(index):
                    # Compare next-session moves from each security's own split-adjusted prior close.
                    move = round(row["change"]-index, 2)
                marks.append(dict(symbol=p["symbol"], side=side, edge=move))
        if marks:
            result["follow"] = dict(day=previous["day"], backfill=previous.get("kind")=="补扫", rows=marks)
    return result


def digest(data):
    """Small, public fields only for the hourly and closing reports."""
    return dict(market=data["market"],
                themes=[{k: t[k] for k in ("name", "state", "n", "edge", "up", "failed", "reconstructed")}
                        for t in data["themes"] if t["state"] in ("breakdown", "topWatch", "recovery")],
                strong=data["strong"][:3], weak=data["weak"][:3], follow=data.get("follow"))
