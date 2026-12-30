"""v46 research overlay. All bar times are cash-session opens in Unix seconds."""
from datetime import date
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING

import market
import strategy
import today

STEP = 300
MODES = {"trend":"主升趋势", "pullback":"普通回踩", "breakout":"突破", "bounce":"急跌反弹",
         "intraday":"日内反弹", "short":"做空"}
TRAIL = {"trend":9, "breakout":9, "pullback":21, "short":9}


def session(day):
    return market.session(date.fromisoformat(day))


def next_open(day):
    return market.session(today.after(date.fromisoformat(day)))[0]


def number(v, label, maximum=1e7):
    if type(v) not in (int, float) or not .0001<=v<=maximum:
        raise ValueError(f"{label}必须介于 0.0001 和 {maximum:g} 之间")
    return v


def sizing(entry, stop, equity, percent, qty=None):
    """Budget is an account fraction, not a distance from the entry."""
    equity = Decimal(str(number(equity, "账户金额", 1e9)))
    percent = Decimal(str(number(percent, "风险百分比", 100)))
    price = Decimal(str(entry))
    gap = abs(price-Decimal(str(stop)))
    budget = equity * percent / 100
    lots = int(min(budget // gap, equity // price))
    if qty is not None and (type(qty) is not int or not 1 <= qty <= 10**8):
        raise ValueError("股数请填写正整数")
    shares = qty if qty is not None else lots
    risk = gap * shares
    return dict(budget=float(budget), limit=lots, shares=shares, loss=round(float(risk), 4),
                pct=round(float(100*risk/equity), 4), over=risk > budget, leverage=price*shares>equity)


def context(days, bars, day, end):
    """days: [ISO day or epoch, O,H,L,C,V]. Exclude the decision day regardless of input."""
    since, close = session(day)
    end = min(close, end//STEP*STEP)
    daily = [b for b in days if (b[0] if isinstance(b[0],str) else str(market.day_of(b[0]))) < day][-100:]
    c = [b[4] for b in daily]
    ema = {str(n):round(today.line(c,n)[-1],4) for n in (9,21) if len(c)>=n}
    levels, pivots = [], {}
    for n, price in ema.items():
        levels.append(("EMA"+n,price))
    if daily:
        pivots["prior"] = [daily[-1][3],daily[-1][2]]
        levels += [("前日高",daily[-1][2]),("前日低",daily[-1][3])]
        # An unfilled down/up gap. Later bars may fill all of it, never use future bars.
        for i in range(max(1,len(daily)-20),len(daily)):
            prev, tail = daily[i-1],daily[i:]
            if max(b[2] for b in tail) < prev[3]:
                levels.append(("下跳缺口上沿",prev[3]))
            if min(b[3] for b in tail) > prev[2]:
                levels.append(("上跳缺口下沿",prev[2]))
    times = list(range(since, end, STEP))
    complete = all(bars.get(t) for t in times)
    for key, ts in (("5",times[-1:]),("15",list(range(end//900*900-900,end//900*900,STEP))),
                    ("day",times)):
        if ts and ts[0]>=since and all(bars.get(t) for t in ts):
            pivots[key] = [min(bars[t][2] for t in ts),max(bars[t][1] for t in ts)]
    if complete and times:
        v = sum(bars[t][4] for t in times)
        if v:
            levels.append(("VWAP",sum(sum(bars[t][1:4])/3*bars[t][4] for t in times)/v))
        levels += [("盘中前高",pivots["day"][1]),("盘中前低",pivots["day"][0])]
    return dict(day=day, end=end, pivots=pivots, ema=ema, levels=levels, gaps=not complete)


def design(ctx, mode, entry, stop=None, anchor="auto", trigger=None):
    if not isinstance(mode,str) or mode not in MODES:
        raise ValueError("请选择交易类型")
    number(entry,"入场价")
    side = -1 if mode=="short" else 1
    if stop is not None:
        number(stop,"止损价")
        label = "手填或原信号"
    else:
        labels = {"1":"1 分钟","5":"5 分钟","15":"15 分钟","day":"盘中","prior":"前日"}
        if not isinstance(anchor,str) or anchor not in (*labels,"auto"):
            raise ValueError("请选择结构周期")
        keys = {"intraday":["5","15","day","prior"],"bounce":["day","prior"],
                "trend":["day","prior"],"pullback":["15","day","prior"]}.get(mode,["15","5","day","prior"])
        for key in keys if anchor=="auto" else [anchor]:
            pair = ctx["pivots"].get(key)
            if not pair:
                continue
            # The feed often encodes 223.18 as 223.17999267578125.
            pivot = Decimal(str(round(pair[side<0],4)))
            rounded = pivot.quantize(Decimal(".01"),rounding=ROUND_FLOOR if side>0 else ROUND_CEILING)
            candidate = float(rounded-Decimal(".01")*side)
            if candidate > 0 and (entry-candidate)*side>0:
                stop,label = candidate,labels[key]+("低点下" if side>0 else "高点上")+" 0.01"
                break
        else:
            raise ValueError("所选结构没有有效的保护位，请改选周期或手填止损价")
    risk = round((entry-stop)*side, 6)
    if risk <= 0:
        raise ValueError("空单止损须高于入场价" if side<0 else "多单止损须低于入场价")
    if mode=="breakout":
        trigger = number(entry if trigger is None else trigger,"突破位")
        if trigger>entry:
            raise ValueError("突破位不能高于突破成交价")
    else:
        trigger = None
    candidates = {}
    for name,value in ctx["levels"]:
        if mode=="bounce" and name in ("VWAP","盘中前高","盘中前低"):
            continue
        if mode=="intraday" and name.startswith("EMA"):
            continue
        p = round(value,2)
        if (p-entry)*side > 0 and p>0:
            candidates.setdefault(p,[]).append(name)
    targets = []
    if mode in ("bounce","intraday","short"):
        if mode=="short":
            ceiling = round(entry-3*risk,2)
            candidates = {p:n for p,n in candidates.items() if p>=ceiling}
            if ceiling>0 and ceiling<entry:
                candidates.setdefault(ceiling,[]).append("3R")
        if mode=="intraday" and len(candidates)<2:
            p = round(entry+1.5*risk,2)
            if p>entry:
                candidates.setdefault(p,[]).append("1.5R 备选")
        for p in sorted(candidates,reverse=side<0)[:2]:
            targets.append(dict(price=p,name=" / ".join(candidates[p]),r=round((p-entry)*side/risk,2)))
    return dict(mode=mode,label=MODES[mode],entry=entry,sign=side,initial=stop,stop=stop,reason=label,
                risk=risk,trigger=trigger,targets=targets,trail=TRAIL.get(mode),ema=ctx["ema"],
                day=ctx["day"],basis=ctx["end"],left=1.0,events=[],realized=0.0)


def close_part(plan, at, price, why, fraction=1):
    size = min(plan["left"],fraction)
    plan["events"].append(dict(at=at,price=round(price,4),reason=why,part=size))
    plan["left"] = round(plan["left"]-size,8)
    plan["realized"] = round(plan["realized"] + size*(price/plan["entry"]-1)*plan["sign"],9)


def tighten(plan, days, day):
    """An EMA from a completed session is actionable only during the next session."""
    if not plan["trail"] or day <= plan["day"] or plan.get("rolled")==day:
        return
    history = [b for b in days if b[0]<day][-100:]
    if not history or history[-1][0]!=strategy.previous(day) or len(history)<plan["trail"]:
        raise ValueError("缺上一场日线，暂停移动止损")
    level = round(today.line([b[4] for b in history], plan["trail"])[-1],2)
    if (level-plan["stop"])*plan["sign"]>0:
        plan["stop"] = level
    plan["rolled"] = day


def bar(plan,t,b,vwap=None,allow_profit=True):
    """Consume one post-entry bar. Gap losses use the open. Ambiguous extremes favour the stop."""
    if not plan["left"]:
        return
    o,h,low,c,_ = b
    side,stop = plan["sign"],plan["stop"]
    if plan.pop("fail",False):
        close_part(plan,t,o,"突破失效后开盘")
        return
    if (o-stop)*side<=0:
        close_part(plan,t,o,"开盘越过保护位")
        return
    if (low<=stop if side>0 else h>=stop):
        close_part(plan,t+STEP,stop,"触及保护位")
        return
    if allow_profit:
        for i,target in enumerate(plan["targets"]):
            if i<len(plan["events"]) or not plan["left"]:
                continue
            if (h>=target["price"] if side>0 else low<=target["price"]):
                part = .5 if i==0 and len(plan["targets"])==2 else 1
                close_part(plan,t+STEP,target["price"],target["name"],part)
    if plan["left"] and plan["trigger"] and vwap and c<min(vwap,plan["trigger"]):
        plan["fail"] = True
        plan["failedAt"] = t+STEP
    if plan["left"] and plan.get("deadline") and t+STEP>=plan["deadline"]:
        close_part(plan,t+STEP,c,"日内到期")


def advance(plan, bars, days, through):
    """Only consume a continuous sequence, never skip a missed stop on reconnect."""
    while plan["left"] and plan["cursor"]+STEP<=through:
        t = plan["cursor"]
        day = str(market.day_of(t))
        start, close = session(day)
        b = bars.get(t)
        if not b:
            return "缺少连续 5 分钟行情，暂停在缺口前"
        try:
            tighten(plan,days,day)
        except ValueError as exc:
            return str(exc)
        vwap = None
        if plan["trigger"]:
            window = [bars.get(k) for k in range(start,t+STEP,STEP)]
            if all(window):
                vol = sum(x[4] for x in window)
                if vol:
                    vwap = sum(sum(x[1:4])/3*x[4] for x in window)/vol
            if not vwap:
                plan["noVWAP"] = True
        bar(plan,t,b,vwap)
        plan["cursor"] = next_open(day) if t+STEP==close else t+STEP
    return ""


def study_mode(row):
    if row.get("action")=="buy" and row["source"] in ("bounce","classic"):
        return "bounce"
    if row.get("hit") and row.get("ref"):
        if row.get("side")=="short" and row["source"] in ("scan","pair"):
            return "short"
        return {"breakout":"breakout","hot":"trend","intraday":"intraday","rebound":"intraday",
                "pair":"pullback","scan":"pullback","trend":"trend"}.get(row["source"])


def replay(row, history, data, prior=None, through=None):
    """One-session attribution. A later baseline sale is attached at read time."""
    mode = study_mode(row)
    day = row["day"]
    start,close = session(day)
    bars = data["five"]
    hit = start if mode=="bounce" else row["hit"]
    entry = (bars.get(start) or [None])[0] if mode=="bounce" else row["ref"]
    if not entry or not start<=hit<close:
        return dict(error="缺少入场记录")
    days = [history[d] for d in sorted(history) if d<day]
    if (prior or strategy.previous(day)) not in history:
        return dict(error="缺前一交易日")
    ctx = context(days,bars,day,hit)
    if ctx["gaps"]:
        return dict(error="入场前 5 分钟行情不全")
    try:
        p = design(ctx,mode,entry,row.get("stop"),trigger=row.get("level"))
    except ValueError as err:
        return dict(error=str(err))
    touch = hit//STEP*STEP
    p["cursor"] = touch+STEP
    if mode=="intraday":
        p["deadline"] = min(close,hit+(1800 if row["source"]=="intraday" else 3600))
    if row["source"]=="trend":
        p["deadline"] = close
    if mode=="bounce":
        p["cursor"] = start
    elif row["source"] in ("intraday","rebound","pair","scan"):
        # A resting limit traverses the stop after entry. Don't award an earlier target.
        b = bars.get(touch)
        if not b:
            return dict(error="缺少触价 K 线")
        bar(p,touch,b,allow_profit=(b[0]-entry)*p["sign"]<=0)
    # For a breakout the sequence of the extremes on the fill candle is unknown.
    # Begin at the next full 5m and label the unobservable part in the UI.
    error = advance(p,bars,days,min(close,through) if through else close)
    if error or p.get("noVWAP"):
        return dict(error=error or "缺少 VWAP 成交量",stop=p["initial"])
    return {k:p[k] for k in ("mode","label","entry","sign","initial","reason","targets","left",
                               "realized","events","trail","trigger","failedAt","fail","deadline") if k in p}


def comparison(row,plan):
    """Compare gross with gross, using the original next open for the unexited balance."""
    if plan.get("error"):
        return {}
    result = {}
    sold = row.get("sold")
    if sold and row.get("net") is not None:
        result["baseGross"] = round((sold/plan["entry"]-1)*plan["sign"],6)
    if not plan["left"]:
        result["gross"] = round(plan["realized"],6)
    elif row.get("sale") and "baseGross" in result:
        result["gross"] = round(plan["realized"] + plan["left"]*result["baseGross"],6)
    return result
