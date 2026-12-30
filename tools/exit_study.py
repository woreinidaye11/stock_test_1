"""Paired exit comparisons on local archives only. No parameter selection."""
from collections import Counter
from statistics import mean

import bounce_study as dip
import confirm_study
import market
import breakout
import breakout_study as daily
import exit_rules as ex
import watching_study as tape


def five_minutes(bars, start, close, strict=True):
    """Require every minute throughout the day, even after a profitable early exit."""
    result = {}
    for t in range(start,close,300):
        m = (t-start)//60
        block = [bars.get(i) for i in range(m,m+5)]
        if not any(block) or (strict and not all(block)):
            return {}
        block = [b for b in block if b]
        result[t] = (block[0][1],max(b[2] for b in block),min(b[3] for b in block),
                     block[-1][4],sum(b[5] for b in block))
    return result


def breakouts(symbol, excluded, strict=True):
    calendar = [r[0] for r in daily.load(daily.FOLDER,"SPY")]
    days = daily.load(daily.FOLDER,symbol)
    idx = {r[0]:i for i,r in enumerate(days)}
    fee = breakout.cost(symbol)
    src = tape.read_bars(tape.ROOT,symbol,1)
    for day,bars,prior,step,sold in tape.windows(src,days,calendar):
        if not step:
            continue
        fill = breakout.entries(bars,1,prior,step).get("early")
        if not fill:
            continue
        opened,end = ex.session(day)
        if day in confirm_study.HALF and end-opened!=210*60:
            excluded["short day"]+=1
            continue
        five = five_minutes(bars,opened,end,strict)
        if not five:
            excluded["missing minutes"]+=1
            continue
        i = idx[day]
        factor = tape.units(bars[0][1],days[i][1])
        hist = {d:(d,o*factor,h*factor,l*factor,c*factor,v) for d,o,h,l,c,v in days[max(i-100,0):i]}
        minute,entry = fill
        row = dict(day=day,source="breakout",ref=entry,level=breakout.level(bars[0][1],step),
                   hit=opened+minute*60,sale=True,sold=sold,net=sold/entry-1-fee)
        result = ex.replay(row,hist,dict(five=five),prior=days[i-1][0])
        if result.get("error"):
            excluded[result["error"]]+=1
            continue
        delta = ex.comparison(row,result)
        yield day,delta["baseGross"]-fee,delta["gross"]-fee


def bounces(symbol, index, excluded):
    signal = dip.load(dip.FOLDER,index,signal=True)
    fund = dip.load(dip.FOLDER,symbol)
    days = daily.load(daily.FOLDER,symbol)
    idx = {r[0]:i for i,r in enumerate(days)}
    for day,sale,_ in dip.trades(signal,fund,first="2018"):
        if day not in idx or sale not in idx:
            excluded["missing days"]+=1
            continue
        i,j = idx[day],idx[sale]
        if any(d not in idx for d in signal if day<=d<=sale):
            excluded["missing days"]+=1
            continue
        ctx = ex.context(days[max(0,i-100):i],{},day,ex.session(day)[0])
        entry = days[i][1]
        try:
            p = ex.design(ctx,"bounce",entry)
        except ValueError:
            excluded["no prior stop"]+=1
            continue
        # Daily candles, stop first if ambiguous. Keep the original exit as a time limit.
        for d,o,h,l,c,adj in days[i:j]:
            if not p["left"]:
                break
            ex.bar(p,ex.session(d)[0],(o,h,l,c,1))
        ratio = days[j][1]*days[j][5]/(entry*days[i][5])
        new = ratio*p["left"]
        for event in p["events"]:
            d = str(market.day_of(event["at"]))
            new += event["part"]*event["price"]*days[idx[d]][5]/(entry*days[i][5])
        yield day,ratio*(1-dip.FEE)**2-1,new*(1-dip.FEE)**2-1


def report(name,cases,excluded):
    print(name,"excluded",dict(excluded))
    for part in [cases,[x for x in cases if x[0]>="2025"]]:
        if not part:
            continue
        dates,base,test = zip(*part)
        def stats(values):
            return "win %.1f%%, avg %+.3f%%, worst %+.2f%%" % (
                100*mean(x>0 for x in values),100*mean(values),100*min(values))
        print(dates[0],dates[-1],len(dates),stats(base),"->",stats(test),
              "better",sum(b>a+1e-7 for a,b in zip(base,test)),"worse",sum(b<a-1e-7 for a,b in zip(base,test)))


if __name__=="__main__":
    for name in ("SOXL","LABU"):
        for strict in (True,False):
            counts = Counter()
            report(name+(" every minute" if strict else " every 5m"),list(breakouts(name,counts,strict)),counts)
    for name,proxy in (("SOXL","SMH"),("TQQQ","QQQ")):
        counts = Counter()
        report(name+" bounce",list(bounces(name,proxy,counts)),counts)
