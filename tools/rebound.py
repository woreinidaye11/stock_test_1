"""Long-only research after a selloff. All decisions use completed regular-session bars."""
from decimal import Decimal, ROUND_HALF_UP

import market
import setups
import strategy

STEP = 300
COST = .002
WINDOW = 2*3600
HOLD = 3600


def cents(price):
    return int((Decimal(str(round(price,5)))*100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))


def levels(daily):
    """Last four completed OHLCV rows, oldest first. Today's open and low cannot affect these levels."""
    if len(daily)<4:
        return None
    closes = [row[4] for row in daily[-4:]]
    streak = all(a>b for a,b in zip(closes,closes[1:]))
    drop = closes[-1]/closes[-2]-1
    if not streak and drop>-.02+1e-9:
        return None
    return bracket(closes[-1],daily[-1][3],prior=str(daily[-1][0]),streak=streak,change=round(drop,6))


def falls(history, day):
    """Lower closes in a row up to that session. A missing session ends the count."""
    count = 0
    while day in history:
        before = strategy.previous(day)
        if before not in history or history[day][4]>=history[before][4]:
            break
        count,day = count+1,before
    return count


def bracket(reference, floor, **info):
    ref,low = cents(reference),cents(floor)
    risk = ref-low+1
    if low<=1 or ref<=0 or not .003<=risk/ref<=.03:
        return None
    return dict(info,ref=ref/100,low=low/100,
                stop=(low-1)/100,target=(ref+(3*risk+1)//2)/100)


def intraday(bars, start, through):
    """Independent benchmark after a 1% fall from the open. Fix the limit on the first higher-low reversal."""
    tape = []
    end = min(through,start+WINDOW)
    for t in range(start,end-STEP+1,STEP):
        bar = bars.get(t)
        if not bar or bar[4]<=0:
            return dict(state="missing")
        tape.append(bar)
        if len(tape)<6 or len(tape)%3:
            continue
        trough = min(range(len(tape)),key=lambda i:(tape[i][2],-i))
        if tape[trough][2]>.99*tape[0][0]:
            continue
        left = min(b[2] for b in tape[-6:-3])
        right = min(b[2] for b in tape[-3:])
        if right<=left:
            continue
        volume = sum(b[4] for b in tape[trough:])
        avg = sum(sum(b[1:4])*b[4] for b in tape[trough:])/(3*volume)
        edge = tape[-2][1]
        if bar[3]<=max(edge,bar[0],avg):
            continue
        plan = bracket(edge,right)
        if not plan:
            continue
        at = t+STEP
        return dict(plan,decision=at,active=at+STEP,expires=at+4*STEP,price=bar[3],vwap=avg,
                    state="extended" if bar[3]>=plan["target"] else "confirm")
    return dict(state="expired" if end>=start+WINDOW else "waiting")


def signal(plan, bars, start, through):
    """Only inspect completed opening quarters, in order. A broken previous low cancels the setup."""
    top = min(through,start+WINDOW)
    crossed = False
    amount = volume = 0
    for t in range(start,top-STEP+1,STEP):
        bar = bars.get(t)
        if not bar or bar[4]<=0:
            return dict(state="missing")
        o,h,l,c,v = bar
        if l<=plan["stop"]+1e-7:
            return dict(state="invalid",at=t+STEP)
        crossed |= l<plan["ref"]-1e-7
        amount += (h+l+c)*v/3
        volume += v
        end = t+STEP
        if (end-start)%900 or not crossed:
            continue
        if c>max(o,bars[t-2*STEP][0],plan["ref"],amount/volume):
            if c>=plan["target"]:
                return dict(state="extended",at=end)
            return dict(state="confirm",decision=end,price=c,vwap=amount/volume,
                        active=end+STEP,expires=end+4*STEP)
    return dict(state="expired" if top>=start+WINDOW else "reclaim" if crossed else "dip")


def follow(plan, bars, decision, through, mode="limit"):
    """Use the first signal only. Freeze limit, skip a bar, allow 3 bars to retest and 12 to exit."""
    if mode=="touch":
        active = decision["active"]
        expiry = active+WINDOW
        # A gap already through the failure level at the opening is not an eligible setup.
        if not bars.get(active) or bars[active][0]<=plan["stop"]:
            return dict(state="invalid",at=active)
    elif "decision" not in decision:
        return decision
    else:
        active = decision["active"]
        expiry = active+STEP if mode=="market" else decision["expires"]
        if through<active:
            return dict(state="delay")
        wait = bars.get(active-STEP)
        if not wait:
            return dict(state="missing")
        if wait[2]<=plan["stop"]+1e-7 or wait[1]>=plan["target"]-1e-7:
            return dict(state="cancelled",at=active)
    stop,target = plan["stop"],plan["target"]
    ref = plan["ref"]
    for t in range(active,expiry,STEP):
        if t+STEP>through:
            return dict(state="waiting")
        bar = bars.get(t)
        if not bar or bar[4]<=0:
            return dict(state="missing")
        o,h,l,c,v = bar
        if mode=="market":
            if not stop<o<target:
                return dict(state="cancelled",at=t)
            paid = o
        else:
            if l>ref-.01+1e-7:
                if mode!="touch" and h>=target-1e-7:
                    return dict(state="extended",at=t+STEP)
                continue
            paid = min(ref,o)
        break
    else:
        return dict(state="missed",at=expiry)
    base = dict(hit=t,ref=paid)
    for at in range(t,t+HOLD,STEP):
        if at+STEP>through:
            return dict(base,state="tracking")
        b = bars.get(at)
        if not b or b[4]<=0:
            return dict(base,state="missing")
        if b[2]<=stop+1e-7:
            sold,state = min(stop,b[0]),"stopped"
        elif b[1]>=target-1e-7 and (at>t or b[0]<=paid):
            sold,state = target,"target"
        elif at+STEP==t+HOLD:
            sold,state = b[3],"time"
        else:
            continue
        return dict(base,state=state,sold=sold,net=round(sold/paid-1-COST,6),at=at+STEP)


def candidates(server, day):
    """Never use today's partial daily candle. Other basket constituents are context only."""
    prior = strategy.previous(day)
    days = [prior]
    for _ in range(3):
        days.insert(0,strategy.previous(days[0]))
    with server.watch.lock:
        watch = {s:server.watch.rows.get(s) for s in server.watch.names}
    plans = {}
    missing = []
    for s,row in watch.items():
        history = {b[0]:b for b in (row or {}).get("daily",[])}
        if (not all(d in history for d in days) or row["day"]<prior or
                row["day"]==prior and row["asOf"]<market.session(market.day_of(row["asOf"]))[1]):
            missing.append(s)
            continue
        plan = levels([history[d] for d in days])
        if plan:
            plans[s] = dict(plan,symbol=s,tracked=True,fell=falls(history,prior))
    latest = server.screen.snapshot().get("latest") or {}
    if latest.get("day")==prior and not latest.get("provisional"):
        basket = set(" ".join(setups.THEMES[k] for k in ("半导体","存储","芯片设备")).split())
        for row in latest.get("rows",[]):
            s = row["symbol"]
            if s in basket and s not in watch and row.get("confirmed") and row["change"]<=-2:
                plan = bracket(row["price"],row["low"],prior=prior,streak=False,change=row["change"]/100)
                if plan:
                    plans[s] = dict(plan,symbol=s,tracked=False)
    return plans,missing


def observe(plan, quote, start, now, previous=None):
    """Show only the first test. Freeze its decision through revisions or a service restart."""
    if now<start:
        return dict(state="before")
    if now<start+STEP:
        return dict(state="dip")
    through = min(now//STEP*STEP,start+200*60)
    if quote.get("end",0)<through or quote.get("stamp",0)<through:
        return dict(state="missing")
    bars = quote.get("bars",{})
    if previous:
        result = previous["setup"]
        now_seen = previous["seen"]
        if previous["state"] in ("time","stopped","target","cancelled","missed","extended"):
            return dict(result,**{k:previous[k] for k in ("state","ref","hit","net","at","sold","seen","late")
                                  if k in previous})
    else:
        result = signal(plan,bars,start,through)
        now_seen = now
    if "decision" not in result:
        return dict(result,end=through)
    outcome = follow(plan,bars,result,through)
    return dict(result,seen=now_seen,late=now_seen-result["decision"]>120,**outcome)


def snapshot(server, day, start, now, saved):
    plans,missing = candidates(server,day)
    # The three sectors overlap. Keep one record per instrument.
    earlier = {r["symbol"]:r for r in saved if r["source"]=="rebound"}
    for s,r in earlier.items():
        plans[s] = r["plan"]
    rows = []
    for s,plan in plans.items():
        q = server.watch.parallel.cache.get(s,{})
        status = observe(plan,q,start,now,earlier.get(s)) if plan["tracked"] else dict(state="daily")
        rows.append(dict(plan=plan,status=status))
    rows.sort(key=lambda r:(not r["plan"]["tracked"],r["plan"]["change"],r["plan"]["symbol"]))
    return dict(day=day,start=start,missing=missing,rows=rows)
