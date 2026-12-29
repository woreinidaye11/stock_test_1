"""US late-session volume bar tests. Dates, signals and execution prices stay separate.

Usage: python tools/closing_volume.py --output .kantu-local/vwap/closing.json
Data format and limitations: docs/closing-volume.md
"""
import argparse
from collections import defaultdict
import csv
from datetime import date
import json
from pathlib import Path
import random
from statistics import mean, median

import market
import vwap_data
import vwap_study as vw
import watching_study

# Minute offsets from 09:30 Eastern. A bar ending at end excludes the minute starting there.
WINDOWS = {"1530": 360, "1545": 375, "1550": 380, "1555": 385}
LOOKBACK = 10


def load(path, step):
    days = {}
    for day, bars in vw.sessions(path):
        if day in vw.HALF:
            continue
        opening = market.session(date.fromisoformat(day))[0]
        data = {}
        for t, o, h, low, c, volume in bars:
            m, sec = divmod(t-opening, 60)
            if sec or m % step or not 330 <= m < 390:
                continue
            valid = all(market.positive(x) for x in (o,h,low,c,volume)) and low <= min(o,c) <= max(o,c) <= h
            data[m] = (o,c,volume) if valid and m not in data else None
        days[day] = data
    return days


def candle(bars, end, span, step=1, previous=False):
    """Green and red measure price direction, not buyer-initiated and seller-initiated volume."""
    if end > 390 or span < step or span % step:
        return None
    group = [bars.get(m) for m in range(end-span,end,step)]
    if not all(group):
        return None
    if previous:
        prior = bars.get(end-span-step)
        if not prior:
            return None
        base = prior[1]
    else:
        base = group[0][0]
    close = group[-1][1]
    return (close>base)-(close<base), sum(r[2] for r in group)


def balance(bars, end, step):
    parts = [candle(bars, t, 5, step) for t in range(end-25,end+1,5)]
    if not all(parts):
        return None
    difference = sum(side*volume for side,volume in parts)
    return (difference>0)-(difference<0)


def relative_volume(days, prior, end, step):
    """Compare the very same five-minute window. Skip gaps instead of borrowing remote months."""
    if len(prior) != LOOKBACK:
        return None
    values = [candle(days.get(d, {}),end,5,step) for d in prior]
    return median(x[1] for x in values) if all(values) else None


def adjusted_sale(day, next_day, daily, fund):
    """Next open, on the entry day's share scale. Ignore absent dates and unverified split factors."""
    if not next_day or day not in daily or next_day not in daily or not fund.get(389):
        return None
    now, after = daily[day], daily[next_day]
    # Rows: date, distribution-adjusted open/close, split-adjusted open/close.
    factor = watching_study.units(fund[389][1],now[4])
    if not factor or abs(fund[389][1]/(now[4]*factor)-1) > .005:
        return None
    return after[1]/now[2]*now[4]*factor


def trade(orders, funds, leave, sale=None):
    """Return one day of ETF legs. A flat candle preserves the existing position."""
    legs = []
    for i,(entry,side) in enumerate(orders):
        series = funds[side]
        end = orders[i+1][0] if i+1<len(orders) else leave
        if entry >= end or end > 390 or not series.get(entry):
            return None
        if i+1==len(orders) and sale is not None:
            exit_price = sale
        elif series.get(end):
            exit_price = series[end][0]
        else:
            return None
        legs.append((series[entry][0], exit_price))
    return legs or None


def flips(bars, width, step=1, lag=1):
    orders = []
    for end in range(360, min(386 if width==5 else 390,389-lag),width):
        signal = candle(bars,end,width,step)
        if signal is None:
            return []
        side = signal[0]
        if side and (not orders or orders[-1][1]!=side):
            orders.append((end+lag,side))
    return orders


def block_interval(records):
    """Month-block resampling of net returns. Related days from one month stay together."""
    blocks = defaultdict(list)
    for day,ret in records:
        blocks[day[:7]].append(ret)
    if len(blocks)<12:
        return None
    grouped = [(sum(r),len(r)) for r in blocks.values()]
    rng = random.Random(20261229)
    values = []
    for _ in range(2000):
        sample = rng.choices(grouped,k=len(grouped))
        values.append(sum(v for v,_ in sample)/sum(n for _,n in sample))
    values.sort()
    return [vw.percent(values[i]) for i in (50,1949)]


def direct_result(returns):
    """Directional price return before costs, including a hypothetical direct short on red."""
    return dict(days=len(returns), win=round(100*mean(x>0 for x in returns),2),
                grossMean=vw.percent(mean(returns)))


def filter_check(rows):
    """Compare the same long ETF after green vs red, resampling months with both sides together."""
    months = defaultdict(list)
    for d,side,legs in rows:
        months[d[:7]].append((side,vw.payout(legs,.01,1)))
    if len(months)<12:
        return None
    blocks = []
    for obs in months.values():
        green = [v for s,v in obs if s>0]
        red = [v for s,v in obs if s<0]
        blocks.append((sum(green),len(green),sum(red),len(red)))
    rng = random.Random(29)
    delta = []
    for _ in range(2000):
        gross,n,other,m = map(sum,zip(*rng.choices(blocks,k=len(blocks))))
        if n and m:
            delta.append(gross/n-other/m)
    delta.sort()
    if len(delta)<1900:
        return None
    return [vw.percent(delta[int(q*len(delta))]) for q in (.025,.975)]


def stats(rows, interval=False):
    """Per signal day. Multi-leg tests compound the same sleeve. Commission tests use whole shares."""
    if not rows:
        return None
    raw, base, fixed, tier = [], [], [], []
    for _, _, legs in rows:
        raw.append(vw.payout(legs,0,1))
        base.append(vw.payout(legs,.01,1))
        fixed.append(vw.small_account(legs,1.))
        tier.append(vw.small_account(legs,.35))
    def win(data):
        return round(100*sum(x>0 for x in data)/len(data),2)
    equity = peak = 1.
    dd = 0.
    for x in base:
        equity *= 1+vw.HOLD*x
        peak = max(peak,equity)
        dd = min(dd,equity/peak-1)
    out = dict(days=len(rows), first=rows[0][0], last=rows[-1][0], trades=sum(len(x[2]) for x in rows),
               grossWin=win(raw), grossMean=vw.percent(mean(raw)), win=win(base), netMean=vw.percent(mean(base)),
               median=vw.percent(median(base)), worst=vw.percent(min(base)),
               accountTotal=vw.percent(equity-1), accountDD=vw.percent(dd),
               tierWin=win(tier), tierUSD=round(mean(tier)*vw.EXAMPLE,3),
               fixedWin=win(fixed), fixedUSD=round(mean(fixed)*vw.EXAMPLE,3))
    if interval:
        out["mean95"] = block_interval([(x[0],r) for x,r in zip(rows,base)])
    return out


def trial(symbols, series, prices, step=1):
    signal, long, inverse = symbols
    tape = series[signal]
    calendar = sorted(prices["QQQ"])
    successor = dict(zip(calendar,calendar[1:]))
    regular = [d for d in calendar if d not in vw.HALF]
    index = {d:i for i,d in enumerate(regular)}
    results, direct = defaultdict(list), defaultdict(list)
    for day in sorted(tape):
        if day not in index:
            continue
        bars = tape[day]
        funds = {1:series[long].get(day,{}), -1:series[inverse].get(day,{})}
        lag, leave = (1,389) if step==1 else (5,385)
        def record(name,orders,sale=None,group=None):
            legs = trade(orders,funds,leave,sale)
            if legs:
                results[name].append((day,group or orders[0][1],legs))
        for label, end in WINDOWS.items():
            if end+lag >= leave:
                continue
            at = end+lag
            mark = candle(bars,end,5,step)
            i = index[day]
            ref = relative_volume(tape,regular[max(0,i-LOOKBACK):i],end,step)
            if mark and mark[0]:
                side, volume = mark
                order = [(at,side)]
                record(label,order)
                if bars.get(at) and bars.get(leave):
                    direct[label].append(side*(bars[leave][0]/bars[at][0]-1))
                if ref:
                    record(label+(".high" if volume>=1.5*ref else ".normal"),order)
                if step==1:
                    if at+1 < leave:
                        record(label+".later",[(at+1,side)])
                    sale = adjusted_sale(day,successor.get(day),prices[long if side>0 else inverse],funds[side])
                    if sale and funds[side].get(leave) and funds[side].get(at):
                        record(label+".overnight",order,sale)
                        record(label+".paired",order)
                        if label in ("1530","1555"):
                            long_sale = adjusted_sale(day,successor.get(day),prices[long],funds[1])
                            if long_sale:
                                record(label+".longOnly",[(at,1)],long_sale,group=side)
            prev = candle(bars,end,5,step,previous=True)
            if prev and prev[0]:
                record(label+".previous",[(at,prev[0])])
            signed = balance(bars,end,step)
            if signed:
                record(label+".balance",[(at,signed)])
            if step==1:
                minute = candle(bars,end,1)
                if minute and minute[0]:
                    record(label+".minute",[(at,minute[0])])
        if step==1:
            for width in (1,5):
                record("flip"+str(width),flips(bars,width))
    out = {}
    for name,rows in results.items():
        item = {"all":stats(rows, name in WINDOWS or name.endswith((".balance",".high",".overnight")))}
        if not name.startswith("flip"):
            item["green"] = stats([x for x in rows if x[1]>0])
            item["red"] = stats([x for x in rows if x[1]<0])
        if name in direct:
            item["direct"] = direct_result(direct[name])
        if name.endswith(".longOnly"):
            item["greenMinusRed95"] = filter_check(rows)
            item["green"] = stats([x for x in rows if x[1]>0],True)
            for period,first,last in (("earlyGreen","2018","2022"),("middleGreen","2022","2025"),
                                      ("lateGreen","2025","9999")):
                item[period] = stats([x for x in rows if x[1]>0 and first<=x[0]<last])
        if name in WINDOWS or name in ("1530.high","1555.high","1530.overnight","1555.overnight"):
            for tag,first,last in (("early","2018","2022"),("middle","2022","2025"),("late","2025","9999")):
                item[tag] = stats([x for x in rows if first<=x[0]<last])
        out[name] = item
    return out


def report(folder):
    symbols = vwap_data.ETF+vwap_data.CHIPS
    prices = {}
    for s in symbols:
        f = folder/"daily"/(s+".json")
        if f.exists():
            prices[s] = {r[0]:r for r in json.loads(f.read_bytes())}
    output = {}
    for source,path,step in (("long",folder,1),("recent",folder/"1m",1),("five",folder/"5m",5)):
        series = {s:load(path/(s+".csv"),step) for s in symbols if (path/(s+".csv")).exists()}
        for plain,long,inverse in (vwap_data.ETF,vwap_data.CHIPS):
            if all(s in series and s in prices for s in ("QQQ",long,inverse)):
                for signal in (plain,long):
                    if signal in series:
                        output[source+"."+signal] = trial((signal,long,inverse),series,prices,step)
    return output


def export_csv(results, path):
    """Compact comparison. Only aggregate research metrics leave the local data directory."""
    columns = ("first","last","days","trades","grossWin","grossMean","win","netMean","median","worst",
               "accountTotal","accountDD","tierWin","tierUSD","fixedWin","fixedUSD")
    with path.open("w",newline="",encoding="utf-8") as f:
        writer = csv.writer(f,lineterminator="\n")
        writer.writerow(["sample","signal","variant","color",*columns])
        for key, variants in results.items():
            source, symbol = key.split(".")
            for label, groups in variants.items():
                colors = ("all","green","red") if label in ("1530","1555","1530.overnight","1555.overnight",
                                                            "1530.longOnly","1555.longOnly") else ("all",)
                for color in colors:
                    row = groups.get(color)
                    if row:
                        writer.writerow([source,symbol,label,color,*(row[k] for k in columns)])


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder",type=Path,default=vwap_data.ROOT)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--csv",type=Path,help="write the aggregate table")
    args = parser.parse_args()
    results = report(args.folder)
    if not results:
        parser.error("Missing synchronized ETF prices. See docs/closing-volume.md")
    if args.csv:
        export_csv(results,args.csv)
    text = json.dumps(results,ensure_ascii=False,allow_nan=False,indent=2)
    if args.output:
        args.output.write_text(text+"\n",encoding="utf-8")
    else:
        print(text)
