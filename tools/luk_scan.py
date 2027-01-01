"""Small, bounded intraday follow-up to the full-market hourly ranks."""
from datetime import date
import time

import luk
import market
import multiframe

REVISION = 2


def candidates(report):
    rows = {r["symbol"]:r for r in report["rows"] if r.get("stock") and not r.get("lag")
            and market.SYMBOL.fullmatch(r["symbol"])}
    names = [p["symbol"] for p in report.get("picks", [])]
    for side in report.get("movers", {}).values():
        names.extend(side)
    names += [s for s, r in rows.items() if r.get("watch")]
    # Make room for quiet pullbacks and weak rallies outside of the gainers list.
    for sign in (1, -1):
        pool = [r for r in rows.values() if r.get("turnover",0) >= 50_000_000
                and (r.get("month") or 0)*sign > 0 and r["change"]*sign <= 0 and r["symbol"] not in names]
        pool.sort(key=lambda r:(-sign*r["month"], r["symbol"]))
        names.extend(r["symbol"] for r in pool[:3])
    return {s:rows[s] for s in names if s in rows}


def read_symbol(symbol, day, cache, shared, through):
    """Reuse the regular scanner's bars. Freeze only prior-day context and complete bars."""
    start, _ = market.session(date.fromisoformat(day))
    key = cache.setdefault(symbol, {})
    if "volume10" not in key.get("context", {}):
        time.sleep(.2)
        ctx = luk.context(luk.daily(market.fetch(symbol, "1d")), day)
        if not ctx:
            return None, {}
        key["context"] = ctx
    bars = {int(k):v for k, v in key.get("bars", {}).items()}
    required = range(start, min(through, start+4200), 300)
    if not all(bars.get(t) for t in required):
        new = shared.get(symbol)
        if new is None:
            time.sleep(.2)
            new = multiframe.closed(market.fetch(symbol, "5m", "5d"), int(time.time()))["bars"]
        bars.update({t:new[t] for t in required if new.get(t)})
        key["bars"] = bars
    return key["context"], bars


def review(report, now, shared, cache, limited=False):
    day = report["day"]
    start, end = market.session(date.fromisoformat(day))
    through = min(now, end)//300*300
    names = candidates(report)
    rows = []
    index, prev = {}, None
    for s in ["QQQ", *names]:
        if limited:
            break
        try:
            ctx, bars = read_symbol(s, day, cache, shared, through)
            if s == "QQQ":
                index, prev = bars, ctx and ctx["prev"]
                continue
            if ctx and abs(ctx["prev"]/names[s]["close"]-1) > .01:
                ctx = None
            signal = luk.observe(ctx, day, bars, index, prev, through)
            if signal["state"] == "matched":
                signal.update(luk.entry(signal, bars, through))
        except market.RateLimited:
            limited = True
            break
        except (market.FeedError, OSError, LookupError, TypeError, ValueError, ArithmeticError):
            if s == "QQQ":
                continue
            signal = dict(state="missing")
        rows.append(dict(symbol=s, **signal))
    order = {"matched":0, "wide":1, "against":2, "index":3, "illiquid":4, "waiting":5, "none":6}
    rows.sort(key=lambda r:(not r.get("priority"),order.get(r["state"],7),not r.get("active"),r.get("at",0),r["symbol"]))
    return dict(revision=REVISION, planned=len(names), rows=rows, limited=limited, through=through,
                finish=start+3600, replay=now >= end or report["kind"] == "补扫")


def audit(day, study, log, shared, observed):
    """Save the original decision only if the scan finished before the modelled fill.

    Late discoveries remain visible in replay but can never enter this ledger.
    Keep this day's originals when tickers leave the next hourly shortlist.
    """
    start, end = market.session(date.fromisoformat(day))
    if not study["replay"]:
        for r in study["rows"]:
            if (r.get("state")=="matched" and start+1200 <= r["at"] <= start+3600
                    and r["at"] <= observed < r["at"]+300):
                log.setdefault(r["symbol"],dict(r, observed=observed, outcome="pending"))
    if observed >= end:
        limited = study["limited"]
        for symbol, r in log.items():
            if r["outcome"] not in ("pending","missing") or not market.SYMBOL.fullmatch(symbol):
                continue
            r["outcome"] = "missing"
            bars = shared.get(symbol)
            if bars is None and not limited:
                try:
                    time.sleep(.2)
                    bars = multiframe.closed(market.fetch(symbol, "5m", "5d"), int(time.time()))["bars"]
                except market.RateLimited:
                    limited = True
                except (market.FeedError, OSError, LookupError, ValueError, TypeError):
                    continue
            if not bars:
                continue
            fill = luk.entry(r, bars, end)
            if fill["status"] != "filled":
                r["outcome"] = fill["status"]
                continue
            mark = luk.intraday(r,fill,bars,end)
            if mark:
                r.update(outcome=mark["exit"], net=mark["net"], paid=fill["paid"])
    return [{k:v for k,v in r.items() if k in ("symbol","pattern","side","at","observed","outcome","net","priority")}
            for r in log.values()]
