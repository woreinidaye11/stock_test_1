"""Recheck the late volume rule across all applicable local data. See docs/closing-all.md."""
import argparse
import csv
import json
from collections import defaultdict
from dataclasses import dataclass, replace
from statistics import mean, median
from pathlib import Path

import closing_inputs as inputs
import closing_volume as cv
import vwap_study as vw

RECENT = "2026-10-01"
PRIMARY = (("SOXL","SOXL"),("QQQ","TQQQ"))


@dataclass(frozen=True)
class Tape:
    bar_open: float
    bar_close: float
    volume: float
    opening: float
    vwap: float
    entry: float
    later: float
    leave: float
    last: float
    at_1535: float = None
    at_1555: float = None
    origin: str = ""

    @property
    def color(self):
        if not self.bar_open or not self.bar_close:
            return None
        return (self.bar_close > self.bar_open) - (self.bar_close < self.bar_open)

    @property
    def aligned(self):
        return bool(self.color and self.vwap and self.opening and
                    self.color*(self.bar_close-self.vwap)>0 and
                    self.color*(self.bar_close-self.opening)>0)


def tapes(path):
    with path.open(encoding="utf-8",newline="") as f:
        rows = csv.reader(f)
        if next(rows)!=inputs.FIELDS:
            raise ValueError("Unexpected snapshot format")
        for group,step,symbol,day,*values,source in rows:
            yield group,int(step),symbol,day,Tape(*(float(x) if x else None for x in values),source)


def read_json(path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def daily(root):
    prices = {}
    for folder in ("breakout","bounce","fit","vwap/daily"):
        for path in sorted((root/folder).glob("*.json")):
            if path.stem=="nights":
                continue
            table = prices.setdefault(path.stem,{})
            for row in read_json(path):
                if len(row)==6 and folder=="breakout":
                    d,o,_,_,c,adj = row
                    row = [d,o*adj,c*adj,o,c]
                if len(row)==5 and all(x and x>0 for x in row[1:]):
                    table[row[0]]=row
    return prices


class Calendar:
    def __init__(self, prices, nights):
        self.prices = prices
        self.nights = nights
        days = sorted(prices["QQQ"])
        self.after = dict(zip(days,days[1:]))
        regular = [d for d in days if d not in vw.HALF]
        self.prior = {d:regular[i-cv.LOOKBACK:i] for i,d in enumerate(regular) if i>=cv.LOOKBACK}
        self.trend = {}
        close = [prices["QQQ"][d][2] for d in days]
        for i in range(200,len(days)):
            self.trend[days[i]] = close[i-1] > mean(close[i-200:i])

    def high(self, series, d):
        bars = [series.get(day) for day in self.prior.get(d,())]
        if len(bars)==cv.LOOKBACK and all(b and b.bar_open and b.volume for b in bars):
            return series[d].volume >= 1.5*median(b.volume for b in bars)
        return None

    def sale(self, symbol, d, tape):
        if tape.last:
            return cv.adjusted_sale(d,self.after.get(d),self.prices.get(symbol,{}),
                                    {389:(tape.leave,tape.last,tape.volume)})


def era(day):
    return "pre2022" if day<"2022" else "2022-24" if day<"2025" else "2025+"


def subsets(tape, high, day, cal):
    tags = ["all",era(day)]
    if high is not None:
        tags.append("high" if high else "normal")
    if tape.aligned:
        tags.append("aligned")
        if high:
            tags.append("high-aligned")
    if day in cal.trend:
        tags.append("bull" if cal.trend[day] else "weak")
    night = cal.nights.get(day)
    if night and night[0] and night[1] and night[0]!=night[1]:
        tags.append("NQ-up" if night[1]>night[0] else "NQ-down")
    return tags


def trade_rows(tapes, step, signal, long, inverse, cal):
    """A full-history long control is separate from dates with BOTH real ETF price series."""
    source = tapes[signal]
    rows = defaultdict(list)
    for day,bar in sorted(source.items()):
        side = bar.color
        if side is None:
            continue
        up = tapes[long].get(day)
        dn = tapes[inverse].get(day) if inverse else None
        tags = subsets(bar,cal.high(source,day),day,cal)
        check_time = step==1 and (signal,long) in PRIMARY
        window = "past" if day<RECENT else "recent"
        if check_time or step=="merged":
            tags.append(window)

        def add(mode, hold, buy, sell, choices):
            if buy and sell:
                for tag in choices:
                    rows[mode,hold,tag].append((day,side,[(buy,sell)]))

        if up and up.entry and up.leave:
            sale = cal.sale(long,day,up)
            long_tags = tags
            if check_time:
                old = day<"2026-04" and bar.origin==up.origin=="vwap"
                long_tags = tags+["original" if old else "added"]
                if side>0:
                    add("green-long","1535-next",up.at_1535,sale,[window])
                    if up.at_1535:
                        add("green-long","1531-matched",up.entry,sale,[window])
            for hold,buy,sell in (("close",up.entry,up.leave),("next",up.entry,sale),
                                  ("late-next",up.leave,sale)):
                add("any-long",hold,buy,sell,["all"])
                if side:
                    add("green-long" if side>0 else "red-long",hold,buy,sell,long_tags)
        if not side or not inverse:
            continue
        fund,symbol = (up,long) if side>0 else (dn,inverse)
        if not fund or not fund.entry or not fund.leave:
            continue
        add("selected", "close",fund.entry,fund.leave,["all"])
        if not all(t and t.entry and t.leave for t in (up,dn)):
            continue
        other = dn if side>0 else up
        if check_time and all(t.at_1535 and t.at_1555 for t in (up,dn)):
            for hold,buy,sell in (("1531-1559",fund.entry,fund.leave),
                                  ("1531-1555",fund.entry,fund.at_1555),
                                  ("1535-1559",fund.at_1535,fund.leave),
                                  ("1535-1555",fund.at_1535,fund.at_1555)):
                add("pair",hold,buy,sell,["matched",window])
        for hold, buy, sell in (("close",fund.entry,fund.leave),("next",fund.entry,cal.sale(symbol,day,fund))):
            add("pair",hold,buy,sell,tags)
            add("pair-green" if side>0 else "pair-red",hold,buy,sell,["all"])
        add("opposite","close",other.entry,other.leave,["all"])
        if step!="merged":
            add("delayed","close",fund.later,fund.leave,["all"])
    return rows


def trade_summary(tapes, step, signal, long, inverse, cal):
    rows = trade_rows(tapes,step,signal,long,inverse,cal)
    name = f"{signal}>{long}" + (f"/{inverse}" if inverse else "")
    for (mode,hold,tag),values in sorted(rows.items()):
        if not values:
            continue
        if tag!="all" and (signal,long) not in PRIMARY:
            continue
        if tag!="all" and (mode=="red-long" or hold=="late-next"):
            continue
        main = (tag=="all" and mode in ("pair","green-long","red-long","opposite","any-long")
                or tag in ("high-aligned","added","2025+") and mode in ("green-long","pair"))
        stats = cv.stats(values,interval=main and step!=5)
        dollars = [round(vw.small_account(legs,1.)*7000,6) for _,_,legs in values]
        stats["accountUp2"] = sum(x>=140 for x in dollars)
        stats["accountDown2"] = sum(x<=-140 for x in dollars)
        if main:
            returns = sorted((vw.payout(legs,.01,1),d) for d,_,legs in values)
            stats["worstDate"] = returns[0][1]
            if len(returns)>5:
                stats["withoutTop5"] = vw.percent(mean(x for x,_ in returns[:-5]))
        if tag=="all" and mode=="green-long":
            red = rows.get(("red-long",hold,tag))
            if red:
                stats["greenRed95"] = cv.filter_check(values+red)
                stats["greenRed"] = round(stats["netMean"]-cv.stats(red)["netMean"],4)
        yield dict(kind="ETF",market=name,step=step,mode=mode,hold=hold,subset=tag,**stats)


class Direction:
    """Count signals, but equally weight dates for returns and resample months, not names."""
    def __init__(self):
        self.names = set()
        self.returns = defaultdict(list)
        self.hits = 0

    def add(self, symbol, day, value):
        self.names.add(symbol)
        self.returns[day].append(value)
        self.hits += value>0

    def result(self):
        daily = [(d,mean(self.returns[d])) for d in sorted(self.returns)]
        n = sum(map(len,self.returns.values()))
        return dict(symbols=len(self.names),days=len(daily),first=daily[0][0],last=daily[-1][0],
                    trades=n,hit=round(100*self.hits/n,2),
                    grossWin=round(100*mean(x>0 for d,x in daily),2),
                    grossMean=vw.percent(mean(x for d,x in daily)),
                    mean95=cv.block_interval(daily))


def direction(datasets, group, step, symbol, day, tape, watch):
    if not tape.color or not tape.entry or not tape.leave:
        return
    change = tape.color*(tape.leave/tape.entry-1)
    if group=="hot":
        buckets = ["movers"]
    elif symbol=="NQ":
        buckets = ["NQ"]
    else:
        buckets = ["universe"]
        if symbol in watch:
            buckets.append("watch")
        if symbol in watch or step==1:
            buckets.append(symbol)
    for bucket in buckets:
        for key in ("both","green" if tape.color>0 else "red"):
            datasets[step,bucket,key].add(symbol,day,change)
        if tape.aligned:
            datasets[step,bucket,"aligned"].add(symbol,day,change)


PAIRS = (("SOXL","SOXL","SOXS"),("SOXX","SOXL","SOXS"),("SMH","SOXL","SOXS"),
         ("QQQ","TQQQ","SQQQ"),("TQQQ","TQQQ","SQQQ"),("SPY","UPRO",None),
         ("IWM","TNA",None),("XBI","LABU",None))


def common_clock(minutes, five):
    """Fixed 15:35 to 15:55 clock. Select one grid per date for all three symbols together."""
    result = defaultdict(dict)
    for name,series in minutes.items():
        for day,b in series.items():
            if day<RECENT:
                result[name][day] = replace(b,entry=b.at_1535,leave=b.at_1555,later=None)
    for name,series in five.items():
        result[name].update((day,b) for day,b in series.items() if day>=RECENT)
    return result


def study(root, path):
    watch = set(read_json(root/"watchlist.json"))
    cal = Calendar(daily(root),read_json(root/"fit/nights.json") if (root/"fit/nights.json").exists() else {})
    groups = defaultdict(Direction)
    store = {1:defaultdict(dict),5:defaultdict(dict)}
    targets = {x for trio in PAIRS for x in trio if x} | {"LABU","TECL","TNA","UPRO","DPST"}
    for group,step,k,d,bar in tapes(path):
        direction(groups,group,step,k,d,bar,watch)
        if group=="main" and step in store and k in targets:
            store[step][k][d] = bar
    for (step,name,mode),values in sorted(groups.items()):
        yield dict(kind="price",market=name,step=step,mode=mode,hold="close",subset="all",
                   **values.result())
    for step,series in store.items():
        for signal,long,inverse in PAIRS:
            yield from trade_summary(series,step,signal,long,inverse,cal)
        for k in ("LABU","TECL","TNA","UPRO","DPST"):
            yield from trade_summary(series,step,k,k,None,cal)
    merged = common_clock(store[1],store[5])
    for signal,long,inverse in PAIRS:
        if (signal,long) in PRIMARY:
            yield from trade_summary(merged,"merged",signal,long,inverse,cal)


def save(records,path):
    rows = list(records)
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w",encoding="utf-8",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=columns,lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(len(rows),"summaries written to",path)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs",type=Path,default=inputs.OUTPUT)
    parser.add_argument("--output",type=Path,default=inputs.OUTPUT.with_name("closing-all.csv"))
    args=parser.parse_args()
    save(study(inputs.ROOT,args.inputs),args.output)
