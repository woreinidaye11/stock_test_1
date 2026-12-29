"""Rebuild dashboard aggregates and the current year's frozen research coefficients."""
import argparse
from datetime import date
import json
import math
from pathlib import Path

import bounce_study as account
import breakout
import breakout_study
import nq_nights
import open_fit
import today
import watching_study as watching

SYMBOLS = ("QQQ", "SMH", "SOXL", "TQQQ")
CUT = "2024-01-01"


def performance(curve, first, last):
    # Include the last equity value before each subperiod as its starting equity.
    start = max(0, next(i for i, (d, _) in enumerate(curve) if d >= first)-1)
    segment = [(d, v) for d, v in curve[start:] if d < last]
    base = peak = segment[0][1]
    drawdown = 0.
    for _, v in segment:
        peak = max(v, peak)
        drawdown = min(drawdown, v/peak-1)
    days = (date.fromisoformat(segment[-1][0])-date.fromisoformat(segment[0][0])).days
    if not days:
        return None
    return dict(cagr=round(100*((segment[-1][1]/base)**(365.2425/days)-1), 2),
                drawdown=round(100*drawdown, 2))


def portfolios(raw, adj, predictions):
    pairs = {"TQQQ": (raw["QQQ"], adj["TQQQ"]), "SOXL": (raw["SMH"], adj["SOXL"])}
    gate = lambda name: {d: r[name] >= 0 for d, r in predictions.items()}
    scale = {d: 1. if eligible else .5 for d, eligible in gate("night").items()}
    # Fixed, simple competing rule: cap risk from the previous 20 daily returns.
    risk = {}
    days = sorted(raw["QQQ"])
    for i, day in enumerate(days):
        if day >= open_fit.START:
            x = open_fit.features([raw["QQQ"][d] for d in days[i-200:i]])
            risk[day] = min(1., .20/(math.sqrt(252)*x[4])) if x[4] else 1.
    variants = dict(original={}, third=dict(share=1/3), hold=dict(share=0, trend=False), ma200=dict(share=0),
                    past=dict(idle_gate=gate("past")), night=dict(idle_gate=gate("night")),
                    dip=dict(entry_scale=scale), volatility=dict(entry_scale=risk))
    first = max(d for d in days if d < open_fit.START)
    rows = {}
    for name, params in variants.items():
        def run(fee):
            return account.account(pairs, first=first, idle=adj["QQQ"], signal=raw["QQQ"], fee=fee, **params)
        curve = run(account.FEE)
        rows[name] = dict(full=performance(curve, open_fit.START, "9999"),
                          before=performance(curve, open_fit.START, CUT),
                          recent=performance(curve, CUT, "9999"),
                          stress=performance(run(account.FEE+.0015), open_fit.START, "9999"))
    return rows


def morning_rows(examples, prices, half):
    """Forecast the remaining return from the 09:59 close. Never model a fill at that close."""
    for day, end, x, actual in examples:
        if day not in half:
            continue
        move = half[day]/prices[day][0]-1
        yield day, end, x+[move], (1+actual)/(1+move)-1 if actual is not None else None


def morning_data(minutes, prices):
    half = {}
    for width in (1, 5):
        source = watching.read_bars(minutes, "SOXL", width)
        for day, bars in watching.sessions(source):
            if day in prices and 0 in bars and 30-width in bars:
                scale = watching.units(bars[0][1], prices[day][0])
                if scale:
                    half.setdefault(day, bars[30-width][4]/scale)
    return half


def breakouts(scores, morning, minutes, daily):
    """Does the SOXL fit improve the actual two-hour breakout? Only size is varied."""
    calendar = [r[0] for r in breakout_study.load(daily, "SPY")]
    prices = breakout_study.load(daily, "SOXL")
    out = {}
    for width in (1, 5):
        observations, negative, later, reduced = [], 0, 0, 0
        source = watching.read_bars(minutes, "SOXL", width)
        for day, bars, previous, step, exit_price in watching.windows(source, prices, calendar):
            if day < open_fit.START:
                continue
            trade = breakout.entries(bars, width, previous, step).get("early") if step else None
            choices = {}
            if trade:
                minute, paid = trade
                net = exit_price/paid-1-breakout.cost("SOXL")
                choices["early"] = (net, breakout.SHARE)
                for name in ("past", "night"):
                    reduce = scores.get(day, {}).get(name, 0) < 0
                    choices[name] = (net, breakout.SHARE*(.5 if reduce else 1.))
                    if name == "night" and reduce:
                        negative += 1
                # Allow at least one minute to receive the 10:00 close and change a pending order.
                eligible = minute >= 31 and day in morning
                later += int(eligible)
                reduce = eligible and morning[day]["half"] < 0
                reduced += int(reduce)
                choices["half"] = (net, breakout.SHARE*(.5 if reduce else 1.))
            observations.append((day, choices))
        if not observations:
            continue
        label = "minutes" if width == 1 else "recent"
        summary = {k: watching.summary(observations, k, intervals=False) for k in ("early", "past", "night", "half")}
        out[label] = dict(first=observations[0][0], last=observations[-1][0], reduced=negative,
                          afterTen=later, reducedAfterTen=reduced,
                          missing=sum("early" in row and d not in scores for d, row in observations), rules=summary)
    return out


def report(folder, minutes=None, daily=breakout_study.FOLDER):
    nights = nq_nights.read(folder)
    raw = {s: account.load(folder, s, signal=True) for s in SYMBOLS}
    adj = {s: account.load(folder, s) for s in SYMBOLS}
    account.whole(raw)
    last = max(raw["QQQ"])
    target = str(today.after(date.fromisoformat(last)))
    fits, tests, forecasts = {}, {}, {}
    specs = dict(open_fit.SPECS)
    if minutes:
        specs["SOXLhalf"] = ("SOXL", 1)
    for name, (symbol, horizon) in specs.items():
        source = open_fit.examples(raw[symbol], adj[symbol], nights, horizon)
        if name == "SOXLhalf":
            source = morning_rows(source, raw[symbol], morning_data(minutes, raw[symbol]))
        rows = list(source)
        scores, folds = open_fit.walk(rows, target)
        if target[:4] not in folds:
            raise ValueError("Insufficient completed training labels")
        fits[name] = folds[target[:4]]
        forecasts[name] = scores
        tests[name] = dict(full=open_fit.metrics(scores), before=open_fit.metrics(scores, last=CUT),
                           recent=open_fit.metrics(scores, first=CUT))
    count = sum(open_fit.START <= d <= last for d in raw["QQQ"])
    result = dict(first=open_fit.START, last=last, sessions=count, year=target[:4], models=fits, tests=tests,
                  portfolio=portfolios(raw, adj, forecasts["QQQ63"]))
    if minutes:
        result["breakout"] = breakouts(forecasts["SOXLnext"], forecasts["SOXLhalf"], minutes, daily)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=nq_nights.ROOT)
    parser.add_argument("--minutes", type=Path, help="optional SOXL minute and five-minute files")
    parser.add_argument("--daily", type=Path, default=breakout_study.FOLDER)
    parser.add_argument("--fetch", action="store_true", help="refresh the daily histories")
    parser.add_argument("--output", type=Path, default=Path("fit-results.json"))
    args = parser.parse_args()
    if args.fetch:
        account.fetch(args.folder, SYMBOLS)
    result = report(args.folder, args.minutes, args.daily)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(result["first"], result["last"], result["sessions"], "sessions")
