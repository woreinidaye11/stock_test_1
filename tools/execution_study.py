"""Compare delayed observation and retests at equal cost. See docs/execution.md."""
import argparse
import json
from pathlib import Path
from statistics import mean

import breakout
import breakout_study
import entry_timing
import watching_study as study

SETUPS = ("early", "hold5", "range15")


def replay(folder, history, symbol, width, calendar):
    daily = breakout_study.load(history, symbol)
    prev_closes = {r[0]: r[4] for r in daily}
    dates = {d: i for i, d in enumerate(calendar)}
    source = study.read_bars(folder, symbol, width)
    for day, bars, previous, step, exit_price in study.windows(source, daily, calendar):
        triggers = breakout.entries(bars, width, previous, step) if step else {}
        i = dates[day]
        # Data known at the last close. No part of today's range enters sizing.
        size = entry_timing.exposure([prev_closes.get(d) for d in calendar[max(i-21, 0):i]])
        record = {}
        for name in SETUPS:
            if name not in triggers:
                continue
            start, price = triggers[name]
            level = (breakout.level(max(bars[m][2] for m in range(0, 15, width)), .01)
                     if name == "range15" else breakout.level(bars[0][1], step))
            alternatives = entry_timing.decision(bars, start, level, breakout.WINDOW, breakout.WINDOW, width)
            record[name] = (price, alternatives)
        yield day, size, exit_price, record


def compare(rows, setup, width, fee, intervals=False):
    """Use a common set of observable events. Expiries are zero, unknown fills are excluded for all methods."""
    keys = ["trigger", *(["wait1", "wait2"] if width == 1 else []), "wait5", "retest", "scaled", "matched"]
    data = []
    excluded = 0
    for day, size, sale, setups in rows:
        if setup not in setups:
            data.append((day, {}))
            continue
        trigger, variations = setups[setup]
        if size is None or any(v["state"] in ("missing", "working", "pending") for v in variations.values()):
            excluded += 1
            continue
        trades = {"trigger": (sale/trigger-1-fee, breakout.SHARE)}
        for key, fill in variations.items():
            if fill["state"] == "filled":
                trades[key] = sale/fill["price"]-1-fee, breakout.SHARE
        if "wait5" in trades:
            trades["scaled"] = trades["wait5"][0], size
        data.append((day, trades))
    # Same average exposure is a retrospective benchmark, not a tradable signal.
    sizes = [r["scaled"][1] for _, r in data if "scaled" in r]
    if sizes:
        reference = mean(sizes)
        for _, r in data:
            if "scaled" in r:
                r["matched"] = r["scaled"][0], reference
    stats = {}
    for name in keys:
        stats[name] = study.summary(data, name, intervals=False)
        if intervals and name != "trigger":
            base = "matched" if name == "scaled" else "wait5" if name == "retest" else "trigger"
            pairs = [(d, {"early": r.get(base, (0, 0)), "candidate": r.get(name, (0, 0))}) for d, r in data]
            stats[name]["deltaVs"] = base
            stats[name]["deltaBps95"] = study.delta_interval(pairs, "candidate")
    # How did the entries that never retested fare if taken after five minutes?
    missed = [r["wait5"][0] for _, r in data if "wait5" in r and "retest" not in r]
    return dict(first=rows[0][0], last=rows[-1][0], width=width, excluded=excluded, fee=fee, rules=stats,
                skipped=len(missed), skippedMean=round(100*mean(missed), 4) if missed else None)


def report(folder, history, dashboard=False):
    result = {}
    calendar = [r[0] for r in breakout_study.load(history, "SPY")]
    for symbol in breakout.FUNDS if dashboard else study.FUNDS:
        for width, suffix in ((1, ".csv"), (5, "-5m.json")):
            if not (folder/(symbol+suffix)).exists():
                continue
            rows = list(replay(folder, history, symbol, width, calendar))
            samples = {"recent" if width == 5 else "all": rows}
            if width == 1 and not dashboard:
                samples["before2024"] = [r for r in rows if r[0] < "2024-01-01"]
                samples["from2024"] = [r for r in rows if r[0] >= "2024-01-01"]
            for period, sample in samples.items():
                if not sample:
                    continue
                for setup in SETUPS:
                    fee = .002 if symbol == "LABU" else .001
                    key = f"{symbol}.{period}.{setup}"
                    record = compare(sample, setup, width, fee, not dashboard and symbol in breakout.FUNDS)
                    if dashboard:
                        for name, item in record["rules"].items():
                            record["rules"][name] = {k: item[k] for k in
                                ("trades", "fundMean", "accountMean", "drawdown", "plus2", "minus2", "share")}
                    else:
                        record["stress"] = compare(sample, setup, width, fee+.003)["rules"]
                    result[key] = record
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=study.ROOT)
    parser.add_argument("--history", type=Path, default=breakout_study.FOLDER)
    parser.add_argument("--dashboard", type=Path, help="write public aggregate results for the dashboard")
    args = parser.parse_args()
    reports = report(args.folder, args.history, bool(args.dashboard))
    if not reports:
        parser.error("No observations. See docs/execution.md")
    if args.dashboard:
        if len(reports) != len(breakout.FUNDS)*len(SETUPS)*2:
            parser.error("Incomplete timing samples")
        args.dashboard.write_text("{\n"+",\n".join(f'  "{key}": '+json.dumps(row, allow_nan=False)
                                               for key, row in reports.items())+"\n}\n", encoding="utf-8")
    else:
        print(json.dumps(reports, indent=2, allow_nan=False))
