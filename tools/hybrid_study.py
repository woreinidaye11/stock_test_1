"""Rebuild v47's paired research from local tapes. Only --refresh reads public quotes."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import random
import time
from statistics import mean, median

import bounce
import breakout
import breakout_study as daily
import confirm_study
import daily_review
import hybrid
import market
import watching_study as tape

OUTPUT = Path(__file__).resolve().parents[1]/"hybrid-results.json"
WINDOWS = {"year":("2025-04-01","2026-03-31"),"recent":("2026-10-02","2026-12-24"),
           "cycle":("2018-01-02","2022-12-30")}
EXTRA = daily.FOLDER.with_name("hybrid")/"extension.json"
FUNDS = ("SOXL","LABU","TQQQ")
INDICES = {"SOXL":"SMH","TQQQ":"QQQ"}
RULES = hybrid.RULES
FEE = {"SOXL":.001,"LABU":.002,"TQQQ":.001}


@dataclass
class Session:
    day: str
    start: int
    opening: float
    close: float
    adj: float
    atr: float
    frames: list
    trigger: float
    fill: tuple
    guard: bool
    action: str
    regime: str
    missing: int


def aggregate(raw,width,length,scale,start):
    """Convert as-traded prices to the historical daily series' split-adjusted units."""
    bars = {}
    missing = 0
    for m in range(0,length,5):
        group = [raw[k] for k in range(m,m+5,width) if k in raw]
        missing += 5//width-len(group)
        if group:
            bars[start+m*60] = (group[0][1]/scale,max(x[2] for x in group)/scale,
                                min(x[3] for x in group)/scale,group[-1][4]/scale,sum(x[5] for x in group))
    return bars,missing


def build(symbol,day,raw,width,history,action,regime):
    start,end = market.session(date.fromisoformat(day))
    length = 210 if day in confirm_study.HALF else (end-start)//60
    opening = raw[0][1]
    scale = tape.units(opening,history[-1][1])
    if not scale:
        return None
    bars,missing = aggregate(raw,width,length,scale,start)
    frames = list(hybrid.frames(bars,start,start+length*60))
    prev = history[-2]
    step = breakout.distance(history[-3][4],prev[2],prev[3],prev[4])
    trigger = fill = None
    guard = False
    if step and symbol in breakout.FUNDS:
        level = breakout.level(opening,step*scale)
        trigger = level/scale
        hit = breakout.reached([raw[k] for k in sorted(raw)],level)
        if hit:
            fill = start+hit[0]*60,hit[1]/scale
        guard = bool(daily_review.warnings(daily_review.factors(history[:-1],prev[0])))
    return Session(day,start,opening/scale,history[-1][4],history[-1][5],hybrid.atr(history[:-1]),
                   frames,trigger,fill,guard,action,regime,missing)


def extend(prices,refresh):
    """Append settled prices after the frozen daily archive, never rewrite the source."""
    cut = prices["SPY"][-1][0]
    if refresh:
        end = breakout.settled(time.time())
        extra = {"cut":cut,"last":end,"daily":{},"bars":{}}
        for symbol,history in prices.items():
            raw = market.fetch(symbol,"1d","3mo")
            adj = raw["indicators"]["adjclose"][0]["adjclose"]
            factors = dict(zip(raw["timestamp"],adj))
            added = []
            overlap = False
            for t,o,h,l,c,v in market.candles(raw):
                day = str(market.day_of(t))
                if day==cut and abs(history[-1][4]/c-1)<.001 and factors[t]:
                    scale = history[-1][5]*c/factors[t]
                    overlap = True
                if cut<day<=end and overlap and factors[t]:
                    added.append((day,o,h,l,c,factors[t]/c*scale))
            if not added or added[-1][0]!=end:
                raise ValueError("Incomplete daily extension for "+symbol)
            extra["daily"][symbol] = added
            if symbol in FUNDS:
                extra["bars"][symbol] = [r for r in market.candles(market.fetch(symbol,"5m","1mo"))
                                         if cut<str(market.day_of(r[0]))<=end]
        EXTRA.parent.mkdir(exist_ok=True)
        temp = EXTRA.with_suffix(".tmp")
        temp.write_text(json.dumps(extra,allow_nan=False),encoding="utf-8")
        temp.replace(EXTRA)
    if not EXTRA.exists():
        return {},cut
    extra = json.loads(EXTRA.read_bytes())
    if extra["cut"]!=cut:
        return {},cut
    for symbol,rows in extra["daily"].items():
        prices[symbol].extend(rows)
    return extra["bars"],extra["last"]


def extension(raw):
    for t,o,h,l,c,v in raw:
        day = market.day_of(t)
        start,end = market.session(day)
        if start<=t<end and (t-start)%300==0:
            yield str(day),(t-start)//60,o,h,l,c,v


def load(refresh=False):
    prices = {s:daily.load(daily.FOLDER,s) for s in (*FUNDS,"QQQ","SPY","SMH")}
    added,last = extend(prices,refresh)
    calendar = [r[0] for r in prices["SPY"]]
    previous = dict(zip(calendar[1:],calendar))
    q = prices["QQQ"]
    regimes = {q[i][0]:hybrid.regime([r[4] for r in q[i-200:i]]) for i in range(200,len(q))
               if q[i][0]>="2018"}
    books,excluded = {},{}
    for symbol in FUNDS:
        actions = {}
        if symbol in INDICES:
            rows = prices[INDICES[symbol]]
            steps = bounce.follow([r[4] for r in rows])
            actions = {r[0]:step[0] for r,step in zip(rows,steps)}
        days = prices[symbol]
        loc = {r[0]:i for i,r in enumerate(days)}
        book = books[symbol] = {}
        bad = Counter()
        for width,source in ((1,tape.read_bars(tape.ROOT,symbol,1)),(5,extension(added.get(symbol,[]))),
                             (5,tape.read_bars(tape.ROOT,symbol,5))):
            for d,raw in tape.sessions(source):
                if d not in loc or not "2018-01-01"<=d<=last or d in book:
                    continue
                i = loc[d]
                if not raw.get(0) or i<101 or days[i-1][0]!=previous[d]:
                    bad["openingOrHistory"]+=1
                    continue
                session = build(symbol,d,raw,width,days[i-101:i+1],actions.get(previous[d]),regimes[d])
                if session:
                    book[d] = session
                else:
                    bad["scale"]+=1
        excluded[symbol] = dict(bad)
    return calendar,books,prices,excluded


def play(p,s,entry_day,hit=None):
    p.streak = 0
    for f in s.frames:
        if not p.left:
            break
        if hit is not None and f[0]<=hit:
            continue  # discard the entire breakout touch candle, even if favourable
        p.advance(f,s.adj/entry_day.adj)


def single(s,next_open,next_adj,symbol):
    t,entry = s.fill
    out = {}
    for rule in RULES:
        p = hybrid.Position(rule,entry,s.atr,s.trigger)
        play(p,s,s,t)
        p.sell(s.start+86400,next_open,p.pending or "原退出",next_adj/s.adj)
        out[rule] = p.realized-FEE[symbol]
    return out


def pairs(book,symbol,calendar,prices):
    """All raw underlying signals, independent of cash, the guard or account overlap."""
    following = dict(zip(calendar,calendar[1:]))
    index = {d: (o,adj) for d,o,h,l,c,adj in prices}
    rows = []
    for day,s in sorted(book.items()):
        nxt = following.get(day)
        if not s.fill or nxt not in index:
            continue
        opening,adj = index[nxt]
        rows.append((day,s.regime,single(s,opening,adj,symbol),s.missing))
    return rows


@dataclass
class Lot:
    symbol: str
    kind: str
    money: float
    initial: Session
    p: hybrid.Position
    hit: int = None


def account(calendar,books,rule,guard=True,extra=0.,dip_share=.5,financing=None):
    """Close-to-close portfolio. Keep proceeds reserved until the original signal exits.

    Early sales stay in cash, with no interest. Reserve cash at the open for all
    eligible breakout orders, not just ones later known to fill. The original
    report never borrows. Only a separate, explicit financing study can do so.
    """
    value = cash = 1.
    lots,curve,settled = [],[],[]
    for day in calendar:
        rows = {s:books[s][day] for s in books}
        prior = value
        if financing:
            cash -= financing.accrue(day)
            financing.inspect(day,cash,lots,rows,"open")
        active = []
        for lot in lots:
            s,p = rows[lot.symbol],lot.p
            if lot.kind=="breakout" or s.action=="sell":
                p.sell(s.start,s.opening,p.pending or "原退出",s.adj/lot.initial.adj)
                net = p.realized-FEE[lot.symbol]-extra
                cash += lot.money*(1+net)
                settled.append((lot.initial.day,lot.kind,lot.symbol,lot.initial.regime,net))
            else:
                active.append(lot)
        lots = active
        multiplier = financing.multiple if financing else 1.
        full = financing and financing.full
        available = financing.capacity(prior,cash,lots,rows) if financing else cash
        if full and lots:
            available = 0.  # no stacking another full allocation before the original expiry
        # Deduct entry costs through the marked return, not again from the allocation.
        wanted = [name for name in INDICES if name in rows and rows[name].action=="buy" and
                  not any(x.symbol==name for x in lots)]
        budget = (available/len(wanted) if full else
                  min(prior*dip_share*multiplier,available/len(wanted))) if wanted else 0.
        for name in wanted:
            s = rows[name]
            if budget>1e-10:
                lots.append(Lot(name,"bounce",budget,s,hybrid.Position(rule,s.opening,s.atr,s.opening)))
                cash -= budget
                available -= budget
        # Use only prior-day risk labels, not the later performance of a signal.
        orders = [n for n in breakout.FUNDS if n in rows and rows[n].trigger and not (guard and rows[n].guard)]
        room = int((1-len(lots)*dip_share+1e-9)/breakout.SHARE)
        orders = orders[:max(0,room)]
        if full:
            # First trigger wins; fixed order resolves ties in the same source bar.
            hits = [n for n in orders if rows[n].fill]
            orders = sorted(hits,key=lambda n:rows[n].fill[0])[:1] if not lots else []
        each = (available if full else min(prior*breakout.SHARE*multiplier,available/len(orders))) if orders else 0.
        for name in orders:
            s = rows[name]
            if s.fill and each>1e-10:
                t,entry = s.fill
                lots.append(Lot(name,"breakout",each,s,hybrid.Position(rule,entry,s.atr,s.trigger),t))
                cash -= each
        if financing:
            financing.inspect(day,cash,lots,rows,"entry")
        elif cash< -1e-9:
            raise AssertionError("unfunded allocation")
        value = cash if financing else max(0.,cash)
        for lot in lots:
            s,p = rows[lot.symbol],lot.p
            play(p,s,lot.initial,lot.hit)
            net = p.mark(s.close,s.adj/lot.initial.adj,FEE[lot.symbol]+extra)
            value += lot.money*(1+net)
        curve.append((day,value/prior-1))
        if financing:
            financing.inspect(day,cash,lots,rows,"close")
            if value<=0:
                break
    # Close marks include everything. Trade stats only include matched original exits.
    return curve,settled,len(lots)


def pct(n):
    return round(n*100,5)


def trades(values):
    if not values:
        return dict(n=0)
    return dict(n=len(values),wins=sum(v>0 for v in values),win=pct(mean(x>0 for x in values)),
                avg=pct(mean(values)),worst=pct(min(values)),median=pct(median(values)))


def stats(curve):
    value = peak = 1.
    dd = 0.
    months = defaultdict(lambda:1.)
    values = []
    for day,r in curve:
        value *= 1+r
        peak = max(value,peak)
        dd = min(dd,value/peak-1)
        months[day[:7]] *= 1+r
        values.append(r)
    n = len(values)
    return dict(days=n,compound=pct(value**(1/n)-1),avg=pct(mean(values)),total=pct(value-1),
                plus=sum(x>=.02-1e-10 for x in values),minus=sum(x<=-.02+1e-10 for x in values),
                flat=sum(abs(x)<1e-10 for x in values),worst=pct(min(values)),drawdown=pct(dd),
                months={k:pct(v-1) for k,v in months.items()})


def interval(pairs):
    """Resample entire paired months. The unit is percentage points of return."""
    blocks = defaultdict(list)
    for day,delta in pairs:
        blocks[day[:7]].append(delta)
    if len(blocks)<12:
        return None
    data = [(sum(v),len(v)) for v in blocks.values()]
    rng = random.Random(47)
    def draw():
        sample = rng.choices(data,k=len(data))
        return sum(a for a,b in sample)/sum(b for a,b in sample)
    vals = sorted(draw() for _ in range(2000))
    return [pct(vals[i]) for i in (49,1949)]


def summarize(rows):
    result = {r:trades([v[r] for d,g,v,m in rows]) for r in RULES}
    result["delta95"] = interval([(d,v["mix"]-v["base"]) for d,g,v,m in rows])
    result["missing"] = sum(m>0 for d,g,v,m in rows)
    result["regimes"] = {g:{r:trades([v[r] for d,k,v,m in rows if k==g]) for r in RULES}
                         for g in hybrid.REGIMES}
    return result


def report(refresh=False):
    calendar,books,prices,skipped = load(refresh)
    windows = dict(WINDOWS,recent=(WINDOWS["recent"][0],calendar[-1]))
    result = dict(version=47,labels=RULES,excluded=skipped,accounts={},signals={})
    for s in breakout.FUNDS:
        cases = pairs(books[s],s,calendar,prices[s])
        result["signals"][s] = {name:summarize([x for x in cases if a<=x[0]<=b]) for name,(a,b) in
                                {"early":("2018","2024-12-31"),**windows}.items()}
        result["signals"][s]["complete"] = summarize([x for x in cases if not x[3] and x[0]<="2026-03-31"])
    for name,(first,last) in windows.items():
        days = [d for d in calendar if first<=d<=last]
        subset = {"SOXL":books["SOXL"]} if name=="cycle" else books
        if not days or any(set(days)-set(book) for book in subset.values()):
            raise ValueError("Cannot silently count missing trading dates as cash days")
        info = dict(first=first,last=last,days=len(days),missing={s:sum(books[s][d].missing>0 for d in days)
                                                                for s in subset},runs={})
        info["holes"] = {s:sum(any(f[-1] for f in books[s][d].frames) for d in days) for s in subset}
        for label,kwargs in (("main",{}),("raw",dict(guard=False)),("stress",dict(extra=.002))):
            group = {}
            for r in RULES:
                curve,closed,pending = account(days,subset,r,**kwargs)
                keys = [row[:4] for row in closed]
                if r=="base":
                    paired = keys
                elif keys!=paired:
                    raise AssertionError("Unpaired entries")
                group[r] = dict(stats(curve),open=pending,trades=trades([x[-1] for x in closed]),
                                byKind={k:trades([x[-1] for x in closed if x[1]==k]) for k in ("breakout","bounce")},
                                regimes={g:trades([x[-1] for x in closed if x[3]==g]) for g in hybrid.REGIMES})
                if r=="base":
                    baseline = dict(curve)
                    reference = closed
                else:
                    changed = [(x,y) for x,y in zip(reference,closed) if abs(x[-1]-y[-1])>1e-7]
                    group[r]["different"] = len(changed)
                    group[r]["entryDates"] = len({x[0] for x,y in changed})
                    group[r]["better"] = sum(y[-1]>x[-1] for x,y in changed)
                    group[r]["delta95"] = interval([(d,v-baseline[d]) for d,v in curve])
            info["runs"][label] = group
        result["accounts"][name] = info
    return result


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh",action="store_true")
    result = report(parser.parse_args().refresh)
    OUTPUT.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n",encoding="utf-8")
    for period,info in result["accounts"].items():
        print(period,info["first"],info["last"],"missing",info["missing"])
        for k,x in info["runs"]["main"].items():
            print(k,x["trades"],"account",*[x[m] for m in ("compound","total","drawdown","worst","plus","minus","flat")])
