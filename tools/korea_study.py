"""Compare same-date Korean opening gaps and US semiconductor moves.

Cache public Yahoo daily data with --fetch. Returns use percentages.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean, median
import urllib.parse
import urllib.request

import market

KOREA = ("000660.KS", "005930.KS", "^KS11")
US = ("SOXX", "MU", "SOXL", "SOXS", "QQQ")
START, END = "2022-01-01", "2026-12-24"
CACHE = Path(__file__).resolve().parents[1]/".kantu-local"/"kr-review"


def download(symbol):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/"+urllib.parse.quote(symbol)
    params = urllib.parse.urlencode({"period1":1640044800, "period2":1798156800, "interval":"1d"})
    req = urllib.request.Request(url+"?"+params, headers={"User-Agent":"Mozilla/5.0 Kantu/1.0"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read(1_000_000))["chart"]["result"][0]


def daily(symbol, chart):
    if chart["meta"]["symbol"] != symbol:
        raise ValueError("Wrong instrument")
    q = chart["indicators"]["quote"][0]
    dates = [datetime.fromtimestamp(t, timezone.utc).date().isoformat() for t in chart["timestamp"]]
    if sorted(set(dates)) != dates or len(q["open"]) != len(dates) or len(q["close"]) != len(dates):
        raise ValueError("Invalid history for "+symbol)
    observations = {}
    for i in range(1, len(dates)):
        opening, close, prior = q["open"][i], q["close"][i], q["close"][i-1]
        if all(market.positive(x) for x in (opening, close, prior)):
            observations[dates[i]] = dict(previous=dates[i-1], gap=100*(opening/prior-1),
                                           session=100*(close/opening-1))
    return observations


def compare(series):
    dates = sorted(set.intersection(*(set(v) for v in series.values())))
    # Match the previous local trading date too, avoiding different holiday gaps.
    days = [d for d in dates if START <= d <= END and len({v[d]["previous"] for v in series.values()}) == 1]
    hynix, samsung, kospi = [series[n] for n in KOREA]
    # Only prices already observed at the Seoul open enter the condition.
    matches = [d for d in days if max(hynix[d]["gap"], samsung[d]["gap"]) < min(0, kospi[d]["gap"])]

    def stats(values):
        return dict(mean=mean(values), median=median(values),
                    down=sum(x < 0 for x in values), up=sum(x > 0 for x in values))

    def report(sample):
        if not sample:
            return dict(count=0)
        results = {n: {key: stats([series[n][d][key] for d in sample]) for key in ("gap", "session")}
                   for n in US}
        return dict(count=len(sample), results=results)
    return dict(all=report(days), matched=report(matches),
                by_year={year: report([d for d in matches if d.startswith(year)])
                         for year in sorted({d[:4] for d in days})})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--data", type=Path, default=CACHE)
    args = parser.parse_args()
    series = {}
    for name in KOREA+US:
        path = args.data/(name+".json")
        if not path.exists():
            if not args.fetch:
                parser.error("Use --fetch once or provide daily chart files with --data")
            path.parent.mkdir(parents=True, exist_ok=True)
            chart = download(name)
            daily(name, chart)
            path.write_text(json.dumps(chart), encoding="utf-8")
        series[name] = daily(name, json.loads(path.read_bytes()))
    print(json.dumps(compare(series), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
