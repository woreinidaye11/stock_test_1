"""Price-signed minute volume, not inferred trader identities or executed aggressor volume."""
from math import isfinite


def pressure(bars):
    """Up and down refer to each minute's own open. Flat volume stays in the denominator."""
    up = down = flat = 0
    for b in bars:
        _,o,h,low,c,v = b[:6]
        if not all(isinstance(n,(int,float)) and isfinite(n) and n>0 for n in (o,h,low,c,v)):
            return None
        if not low<=min(o,c)<=max(o,c)<=h:
            return None
        if c>o:
            up += v
        elif c<o:
            down += v
        else:
            flat += v
    total = up+down+flat
    if not total:
        return None
    return dict(up=up,down=down,flat=flat,total=total,score=round(100*(up-down)/total,2),
                change=round(100*(bars[-1][4]/bars[0][1]-1),3))


def window(bars, end, count):
    """An exact contiguous window of completed minutes. Missing volume is not a neutral vote."""
    begin = end-count*60
    group = [b for b in bars if begin<=b[0]<end]
    if len(group)!=count or any(b[0]!=begin+i*60 for i,b in enumerate(group)):
        return None
    return pressure(group)


def reading(row, clock, now, error=False):
    """Regular hours only. Never use yesterday's, synthetic overnight, or unfinished bars."""
    if not clock["open"]:
        return {"state":"closed"}
    if (error or not row or row.get("day")!=clock["day"] or not row.get("asOf")
            or not 0<=now-row["asOf"]<=120):
        return {"state":"stale"}
    end = min(clock["close"],int(min(now,row["asOf"]))//60*60)
    five = window(row["minutes"],end,5)
    fifteen = window(row["minutes"],end,15)
    return dict(state="ready" if five else "incomplete",end=end,five=five,fifteen=fifteen)
