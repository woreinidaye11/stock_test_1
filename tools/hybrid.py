"""v47. Long-only v45 exit experiments, driven solely by closed cash-session bars.

All variants use identical entries. A signal on a close can only exit on a subsequent
open. Stops and partial limits count as resting orders in the model, never broker orders.
"""
from dataclasses import dataclass, field
from statistics import mean

import market

RULES = {"base":"v45 原退出","atr":"ATR 移动止损","two":"连续两根 5 分钟",
         "structure":"15 分钟破位","trim":"2R 减半","mix":"v47 混合"}
REGIMES = {"up":"牛市","flat":"震荡","down":"熊市"}
STEP = 300


def atr(days, n=14):
    """Wilder ATR on the last 100 completed sessions, excluding the decision session."""
    rows = days[-100:]
    if len(rows)<n+1:
        return None
    values = [max(b[2],a[4])-min(b[3],a[4]) for a,b in zip(rows,rows[1:])]
    value = mean(values[:n])
    for x in values[n:]:
        value += (x-value)/n
    return value if value>0 else None


def regime(closes):
    """QQQ prior close and 50/200 session simple averages. Never label using future returns."""
    if len(closes)<200:
        return None
    fast,slow = mean(closes[-50:]),mean(closes[-200:])
    return "up" if closes[-1]>fast>slow else "down" if closes[-1]<fast<slow else "flat"


def frames(bars, start, end):
    """Yield (time, OHLCV, VWAP, prior two quarter lows' minimum, gap).

    Each hole breaks the VWAP and the two-close streak. A structure break needs
    three complete consecutive quarters, including the just-completed quarter.
    """
    total = volume = 0.
    complete = True
    for t in range(start,end-STEP+1,STEP):
        b = bars.get(t)
        if not b or b[4]<=0:
            complete = False
            yield t,None,None,None,True
            continue
        total += sum(b[1:4])/3*b[4]
        volume += b[4]
        floor = None
        if (t+STEP-start)%900==0 and t+STEP-start>=2700:
            window = [bars.get(k) for k in range(t-8*STEP,t+STEP,STEP)]
            if all(x and x[4]>0 for x in window):
                floor = min(x[2] for x in window[:6])
        yield t,b,total/volume if complete else None,floor,False


@dataclass
class Position:
    rule: str
    entry: float
    risk: float
    level: float
    stop: float = field(init=False)
    left: float = 1.
    realized: float = 0.
    streak: int = 0
    pending: str = ""
    events: list = field(default_factory=list)
    gaps: int = 0

    def __post_init__(self):
        if self.rule not in RULES or not all(market.positive(x) for x in (self.entry,self.risk,self.level)):
            raise ValueError("Invalid exit inputs")
        self.stop = max(0.,self.entry-self.risk)

    def sell(self,t,price,why,adj=1.,part=1.):
        if not self.left:
            return
        size = min(self.left,part)
        self.realized += (price*adj/self.entry-1)*size
        self.left -= size
        self.events.append(dict(at=t,price=round(price,4),reason=why,part=size))
        self.pending = ""

    def mark(self,price,adj=1.,fee=0.):
        # Half of a round trip paid at entry, remaining cost only on liquidated shares.
        return self.realized+self.left*(price*adj/self.entry-1)-fee*(1-self.left/2)

    def advance(self,frame,adj=1.):
        t,b,vwap,floor,gap = frame
        if not self.left or self.rule=="base":
            return
        if gap:
            self.gaps += 1
            self.streak = 0
            return
        o,h,low,c,_ = b
        if self.pending:
            self.sell(t,o,self.pending,adj)
            return
        trail = self.rule in ("atr","mix")
        if trail and low<=self.stop:
            self.sell(t if o<=self.stop else t+STEP,min(o,self.stop),"ATR 保护",adj)
            return
        if self.rule in ("trim","mix") and self.left==1 and h>=self.entry+2*self.risk:
            self.sell(t+STEP,self.entry+2*self.risk,"2R 减半",adj,.5)
        if trail:
            # A new high close cannot tighten the stop for this same candle's low.
            self.stop = max(self.stop,c-self.risk)
        self.streak = self.streak+1 if vwap and c<min(self.level,vwap) else 0
        if self.rule in ("two","mix") and self.streak>=2:
            self.pending = "连续两根失守"
        elif self.rule in ("structure","mix") and floor is not None and c<floor:
            self.pending = "15 分钟破位"


def review(row,days,bars,through):
    """First-session shadow for a recorded v45 breakout. No position is opened here."""
    if row["source"]!="breakout" or not row.get("hit") or not row.get("ref") or not row.get("level"):
        return None
    start,close = market.session(market.day_of(row["hit"]))
    prior = [b for b in days if b[0]<row["day"]]
    width = atr(prior)
    if not width:
        return dict(error="ATR 日线不足")
    p = Position("mix",row["ref"],width,row["level"])
    cursor = row["hit"]//STEP*STEP+STEP
    holes = 0
    for f in frames(bars,start,min(close,through)):
        if not p.left:
            break
        holes += int(f[-1])
        if f[0]>=cursor:
            p.advance(f)
    return dict(atr=round(width,4),stop=round(p.stop,4),target=round(p.entry+2*width,4),
                events=p.events,left=p.left,pending=p.pending,gaps=holes,realized=p.realized)


def outcome(row,study):
    """A new next-open observation must not change the frozen intraday path."""
    if not study or study.get("error") or study["gaps"] or (study["left"] and not row.get("sold")):
        return None
    return round(study["realized"]+study["left"]*((row.get("sold") or row["ref"])/row["ref"]-1),6)
