"""Offline counterpart to luk_rejection. ETF tests use the vwap_data files.
Optional stock tests use the two local archives described in docs/luk-rejection.md.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from itertools import groupby
import json
from pathlib import Path

import bounce_study
import luk
import luk_rejection as rule
import market
import monthly_study
import strength
import vwap_data
import vwap_study


def aligned(bars, index, i):
    """Use only observations through the close that confirmed the idea."""
    return (index and i in index and 0 in index and
            bars[i][3]/bars[0][0] < index[i][3]/index[0][0] < 1.)


def collect(rows, day, name, ctx, bars, traded, tomorrow, *, inverse, limit=.03, index=None):
    choices = rule.triggers(ctx, bars)
    for kind, signal in choices.items():
        fill = rule.execution(day, name, kind, ctx, signal, traded, tomorrow, inverse=inverse, limit=limit)
        fill = rule.with_retry(fill, ctx, bars, traded, tomorrow, inverse=inverse, limit=limit)
        rows[kind].append((day, signal[0], name, fill))
        if ctx.leader:
            rows[kind+"_leader"].append((day, signal[0], name, fill))
        if aligned(bars, index, signal[0]):
            rows[kind+"_market"].append((day, signal[0], name, fill))


def report(calendar, rows):
    """Earliest confirmed signal wins, then alphabetical. Ties never use profit."""
    result = {}
    for name, candidates in sorted(rows.items()):
        all_fills = []
        first = {}
        for day, _, _, fill in sorted(candidates, key=lambda r: r[:3]):
            first.setdefault(day, fill)
            if fill:
                all_fills.append(fill)
        selected = {d: t for d, t in first.items() if t}
        picks = list(selected.values())
        result[name] = dict(signals=len(candidates), days=len(first), fills=rule.results(all_fills, "next_open"),
                            close=rule.results(picks, "close"), next_open=rule.results(picks, "next_open"),
                            double_cost=rule.results(picks, "next_open", .004),
                            account=rule.account(calendar, selected),
                            stressed=rule.account(calendar, selected, fee=.004)["total"])
        if name == "reject":
            result[name]["retries"] = rule.results([t.retry for t in picks if t.retry], "next_open")
            result[name]["two_tries"] = rule.account(calendar, selected, retry=True)
            result[name]["half_risk"] = rule.account(calendar, selected, budget=.0015)["total"]
    return result


def five(day, rows):
    """Aggregate actual prints, accepting a missing minute but never a missing 5m bar."""
    start = market.session(date.fromisoformat(day))[0]
    bars = []
    for n, group in groupby(rows, lambda row: (row[0]-start)//300):
        if n != len(bars):
            return []
        block = list(group)
        if not all(0 < b[3] <= min(b[1], b[4]) <= max(b[1], b[4]) <= b[2] for b in block):
            return []
        bars.append((block[0][1], max(b[2] for b in block), min(b[3] for b in block), block[-1][4]))
    return bars if len(bars) == 78 else []


def basis(printed, daily):
    """Intraday files are on the original split basis. Infer the integer split
    factor from the two opening prices, without using any later close."""
    ratio = printed/daily
    factor = round(ratio) if ratio >= 1 else 1/round(1/ratio)
    if abs(ratio/factor-1) > .025:
        return None
    return factor


def funds(root, index, fund, start, end, recent=False):
    source = root/"5m" if recent else root
    daily = root/"daily"
    reference = bounce_study.load(daily, index, signal=True)
    raw = bounce_study.load(daily, fund, signal=True)
    adjusted = bounce_study.load(daily, fund)
    dates = sorted(reference)
    closes = [reference[d][1] for d in dates]
    sample = set(vwap_data.months())
    calendar = [d for d in dates if start <= d <= end and (recent or d[:7] in sample)]
    rows, audit, cases = defaultdict(list), Counter(), []
    traded = iter(vwap_study.sessions(source/(fund+".csv")))
    other = next(traded, None)
    for day, candles in vwap_study.sessions(source/(index+".csv")):
        if day not in calendar:
            continue
        while other and other[0] < day:
            other = next(traded, None)
        if day in vwap_study.HALF or not other or other[0] != day:
            continue
        instrument = five(day, other[1])
        bars = five(day, candles)
        if not bars or not instrument:
            continue
        i = dates.index(day)
        scale = basis(bars[0][0], reference[day][0])
        multiplier = basis(instrument[0][0], raw[day][0])
        if scale is None or multiplier is None:
            audit["basis_mismatch"] += 1
            continue
        ctx = rule.context([x*scale for x in closes[i-60:i]])
        # Next morning on the current share basis, including any distribution.
        tomorrow = raw[day][1]*multiplier*adjusted[dates[i+1]][0]/adjusted[day][1]
        audit["usable"] += 1
        collect(rows, day, fund, ctx, bars, instrument, tomorrow, inverse=True)
    if recent:
        for day, i, _, fill in rows["reject"]:
            cases.append(dict(day=day, confirmation_min=570+5*(i+1),
                              filled=bool(fill), level=fill.level if fill else None,
                              entry=fill.paid if fill else None, stop=fill.stop if fill else None,
                              net=fill.next_open-.002 if fill else None))
    audit["sessions"] = len(calendar)
    out = dict(first=start, last=end, coverage=dict(audit), tests=report(calendar, rows), cases=cases)
    if index == "QQQ" and not recent:
        # Earlier files only contain sampled months. Also report the continuous
        # portion starting in 2025 for a direct comparison with SOXS.
        common = [d for d in calendar if d >= "2025-01-02"]
        out["common"] = report(common, {k: [r for r in v if r[0] >= common[0]] for k, v in rows.items()})
    return out


def memory_cases(folder):
    """Fixed case study only. This list is selected after seeing the October move."""
    cases = []
    for name in ("SNDK", "MU", "WDC", "STX"):
        history = luk.daily(strength.read(folder/"luk-lab"/f"{name}-1d.json.gz", None))
        five_min = strength.read(folder/"surge"/f"{name}.json.gz", None)
        sessions = defaultdict(list)
        for row in market.candles(five_min):
            day = str(market.day_of(row[0]))
            if "2026-10-06" <= day <= "2026-10-30" and row[5] > 0:
                sessions[day].append(row)
        for j, (day, opening, *_) in enumerate(history):
            if day not in sessions:
                continue
            bars = five(day, sessions[day])
            if not bars:
                continue
            scale = basis(bars[0][0], opening)
            if scale is None:
                continue
            ctx = rule.context([x[4]*scale for x in history[j-60:j]])
            signal = rule.triggers(ctx, bars).get("reject")
            if signal:
                adr = sum(x[2]/x[3]-1 for x in history[j-5:j])/5
                limit = min(.03, .5*adr)
                sale = history[j+1][1]*scale
                fill = rule.execution(day, name, "reject", ctx, signal, bars, sale, inverse=False, limit=limit)
                fill = rule.with_retry(fill, ctx, bars, bars, sale, inverse=False, limit=limit)
                cases.append(dict(symbol=name, day=day, confirmation_min=570+5*(signal[0]+1),
                                  level=signal[1], max_stop=limit, paid=fill.paid if fill else None,
                                  stop=fill.stop if fill else None, next_open=sale,
                                  retry_net=fill.retry.next_open-.002 if fill and fill.retry else None,
                                  net=fill.next_open-.002 if fill else None))
    return cases


def swing(reference, tape, share):
    """Diagnostic only. Cross under EMA9 at close, buy inverse next open, leave on
    reclaim or after ten sessions. No daily leverage approximation or intraday stop.
    """
    avg, above, buy, sell = None, True, False, False
    cash, units, held, entries = 1., 0., 0, 0
    curve = {}
    for d in sorted(reference):
        if d > monthly_study.LAST:
            break
        c = reference[d][1]
        if d > monthly_study.PREVIOUS:
            o, close = tape[d]
            if units and (sell or held >= 10):
                cash += units*o*.999
                units, held = 0., 0
            elif not units and buy:
                units = cash*share*.999/o
                cash *= 1-share
                entries += 1
            held += int(units > 0)
            curve[d] = cash+units*close
        avg = c if avg is None else avg+.2*(c-avg)
        buy, sell = above and c < avg, c >= avg
        above = sell
    monthly_study.check_days(list(curve))
    months, dd = monthly_study.monthly(curve)
    return dict(entries=entries, months=months, stats=monthly_study.describe(months, dd))


def summary_csv(path, output):
    """Reproducible aggregate percentages in decimal form, including negative tests."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        w = csv.writer(stream, lineterminator="\n")
        w.writerow(["sample", "first", "last", "rule", "signals", "picked_days", "fills", "wins",
                    "unknown_open", "mean_at_close", "mean_next_open", "mean_double_cost", "account_close",
                    "account_settled", "drawdown", "best_month", "worst_month", "retries", "retry_wins",
                    "retry_mean", "half_risk_account", "half_risk_with_retry"])
        for sample, data in output.items():
            if sample == "memory":
                continue
            for key in ("tests", "common"):
                for name, r in data.get(key, {}).items():
                    avg, a, second = r["next_open"], r["account"], r.get("retries", {})
                    common = key == "common"
                    values = [sample + ("_common" if common else ""), "2025-01-02" if common else data["first"],
                              data["last"], name, r["signals"], r["days"], avg["n"], avg["wins"],
                              avg["unknown_open"], r["close"]["mean"], avg["mean"], r["double_cost"]["mean"],
                              a["total"], a["settled"], a["drawdown"], a["best"], a["worst"], second.get("n"),
                              second.get("wins"), second.get("mean"), r.get("half_risk"), r.get("two_tries", {}).get("total")]
                    w.writerow([round(x, 9) if isinstance(x, float) else x for x in values])


def stock_contexts(db, first, last, audit):
    """Join to the frozen liquid-universe screen. Only prior closes and prior
    average range are passed to the signal. The following open is used for marking."""
    out = {}
    db.execute("""
        WITH history AS (
          SELECT k, d, o, c, lead(o) OVER w AS sale, lead(d) OVER w AS sale_day
          FROM days WHERE k IN (SELECT DISTINCT k FROM wanted)
          WINDOW w AS (PARTITION BY k ORDER BY d))
        SELECT h.k, h.d::VARCHAR, h.o, h.c, h.sale, h.sale_day::VARCHAR, w.adr
        FROM history h LEFT JOIN wanted w USING(k,d) ORDER BY h.k, h.d
    """)
    name, closes = None, []
    while batch := db.fetchmany(20000):
        for sym, d, o, c, sale, sale_day, adr in batch:
            if name != sym:
                name, closes = sym, []
            if adr and first <= d <= last:
                audit["screened"] += 1
                ctx = rule.context(closes)
                if ctx and .6 < o/ctx.close < 1.7 and (ctx.close < ctx.ema9 or o <= .99*ctx.close):
                    out[sym, d] = ctx, min(.03, .5*adr), sale, sale_day, c
                    audit["eligible"] += 1
            closes.append(c)
    return out


def stocks(source, first, last, calendar):
    import duckdb

    audit, rows = Counter(), defaultdict(list)
    sessions = [d for d in calendar if first <= d <= last]
    following = dict(zip(calendar, calendar[1:]))
    with duckdb.connect(str(source/"days.duckdb"), read_only=True) as db:
        db.execute("SET threads=4; SET memory_limit='2GB'; SET enable_progress_bar=false")
        contexts = stock_contexts(db, first, last, audit)
        for month in sorted({d[:7] for d in sessions}):
            path = source/"five"/(month+".parquet")
            qqq = defaultdict(dict)
            for d, i, o, h, low, c in db.execute("""
                    SELECT d::VARCHAR, b, o, h, l, c FROM read_parquet(?) WHERE k='QQQ'
                    """, [str(path)]).fetchall():
                qqq[d][i] = o, h, low, c
            db.execute("""
              SELECT k,d::VARCHAR, list(b ORDER BY b), list(o ORDER BY b), list(h ORDER BY b),
                     list(l ORDER BY b), list(c ORDER BY b)
              FROM read_parquet(?) GROUP BY k,d
            """, [str(path)])
            while batch := db.fetchmany(500):
                for sym, day, ids, o, h, low, c in batch:
                    info = contexts.get((sym, day))
                    if not info or day in vwap_study.HALF or ids != list(range(78)):
                        continue
                    ctx, limit, sale, sale_day, last_close = info
                    if not sale or sale_day != following.get(day) or not .6 < sale/last_close < 1.7:
                        audit["unknown_overnight"] += 1
                        sale = None
                    tape = list(zip(o, h, low, c))
                    if not all(0 < l <= min(a, z) <= max(a, z) <= hi for a, hi, l, z in tape):
                        continue
                    audit["usable"] += 1
                    collect(rows, day, sym, ctx, tape, tape, sale, inverse=False, limit=limit, index=qqq[day])
    return dict(first=first, last=last, coverage=dict(audit), tests=report(sessions, rows))


def research(root, stock_paths=None):
    results = {}
    for idx, name, start in (("QQQ", "SQQQ", "2018-01-02"), ("SOXX", "SOXS", "2025-01-02")):
        results[name] = funds(root, idx, name, start, "2026-03-31")
        reference = bounce_study.load(root/"daily", idx, signal=True)
        fund = bounce_study.load(root/"daily", name)
        results[name]["swing"] = {k: swing(reference, fund, share) for k, share in [("quarter", .25), ("full", 1.)]}
        results[name]["hold"] = {s: [prices[b][1]/prices[a][1]-1 for a, b in
                                     [("2026-09-30", "2026-10-30"), ("2026-10-30", "2026-11-30")]]
                                 for s, prices in [(idx, bounce_study.load(root/"daily", idx)), (name, fund)]}
        results[name+"_oct"] = funds(root, idx, name, "2026-10-02", "2026-10-30", True)
        results[name+"_later"] = funds(root, idx, name, "2026-11-02", "2026-12-24", True)
    if stock_paths:
        calendar = sorted(bounce_study.load(root/"daily", "QQQ"))
        results["stocks_early"] = stocks(stock_paths[0], "2022-01-03", "2023-12-28", calendar)
        results["stocks_late"] = stocks(stock_paths[1], "2024-04-01", "2026-03-30", calendar)
    if all((root.parent/"surge"/f"{s}.json.gz").exists() and
           (root.parent/"luk-lab"/f"{s}-1d.json.gz").exists() for s in ("SNDK", "MU", "WDC", "STX")):
        results["memory"] = memory_cases(root.parent)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=vwap_data.ROOT)
    parser.add_argument("--stock-paths", type=Path, nargs=2)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    output = research(args.data, args.stock_paths)
    if args.csv:
        summary_csv(args.csv, output)
    print(json.dumps(output, allow_nan=False, indent=2))
