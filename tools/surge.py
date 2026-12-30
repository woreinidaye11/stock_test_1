"""Intraday surge research. Completed regular bars only. No broker actions."""
MOVE = .05
COST = .002
STEP = 300
EXTRA = 8


def high_move(row):
    high, close = row.get("high"), row.get("close")
    return bool(high and close and high >= (1+MOVE)*close-1e-8)


def select(rows):
    """Keep both the strongest moves and the largest retreats from an intraday spike."""
    eligible = [r for r in rows if r["stock"] and not r["lag"] and high_move(r)
                and (r["watch"] or r["turnover"]>=50_000_000)]
    rising = sorted(eligible,key=lambda r:(-r["change"],r["symbol"]))
    fading = sorted(eligible,key=lambda r:(r["price"]/r["high"],r["symbol"]))
    # Independent of the original selloff and leader picks.
    result = {}
    for left,right in zip(rising,fading):
        for r in (left,right):
            result[r["symbol"]] = r
    return list(result)[:EXTRA]


def period(end, start, close):
    if end>=close-2*STEP:
        return "late"
    if end>=close-1800:
        return "tail"
    return "open" if end<start+3600 else "day"


def classify(prev, bar, start, close):
    """Compare both sides on the same information. This is a pattern label, not an expected return."""
    if not prev or not bar.get("end") or not bar.get("high") or not bar.get("vwap"):
        return None
    high, price, avg = bar["high"],bar["last"],bar["vwap"]
    if high < (1+MOVE)*prev-1e-8:
        return None
    gap = price/avg-1
    draw = price/high-1
    state = "mixed"
    quarter = bar.get("quarter")
    if quarter is None:
        state = "forming"
    elif gap>0 and price>=prev*(1+MOVE)-1e-8 and quarter>0 and bar["five"]>0 and draw>=-.01-1e-9:
        state = "trend"
    elif gap<0 and draw<=-.02+1e-9 and quarter<0 and bar["five"]<0:
        state = "failed"
    end = bar["end"]
    section = period(end,start,close)
    return dict(pattern=state, section=section, end=end, peak=round((high/prev-1)*100,3),
                change=round((price/prev-1)*100,3), retreat=round(draw*100,3), gap=round(gap*100,3),
                entry=end+STEP if section!="late" else None,
                exit=min(close-STEP,end+7*STEP) if section!="late" else None)


def matched(bars, entry, exit_at):
    """Prices at bar opens. No synthetic profit when an execution bar is missing."""
    if not entry or not exit_at or entry>=exit_at:
        return None
    first,last=bars.get(entry),bars.get(exit_at)
    if not first or not last or min(first[0],last[0],first[4],last[4])<=0:
        return None
    return last[0]/first[0]-1


def update(book, symbol, bar, bars, seen):
    """Log first observation in each phase/pattern. Do not turn an old signal into a live fill."""
    for rec in book:
        if rec["symbol"]!=symbol or rec["status"]!="pending":
            continue
        if bar.get("end",0) >= rec["exit"]+STEP:
            move = matched(bars,rec["entry"],rec["exit"])
            if move is None:
                rec["status"]="missing"
            else:
                rec.update(status="done",long=round(100*(move-COST),4),short=round(100*(-move-COST),4))
    setup=bar.get("surge")
    if not setup or not setup["entry"] or seen<setup["end"] or seen-setup["end"]>120:
        return
    if any(r["symbol"]==symbol and r["section"]==setup["section"] and r["pattern"]==setup["pattern"] for r in book):
        return
    book.append(dict(setup,symbol=symbol,seen=seen,status="pending",price=bar["last"]))
