"""Local market briefings. Quotes are sampled, reports are observations, never orders."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import logging
from statistics import mean
import threading
import time

import briefing_wake
import market
import night_quotes
import order_flow
from quiet_hours import adelaide
import setups
import strength
import today


FOCUS = "QQQ SMH SOXX SOXL SOXS TQQQ CIBR ANT MU SNDK STX WDC MRNA NVDA TSM AMD".split()
THEMES = {name: pool.split() for name, pool in setups.THEMES.items()}
STALE = 120


def bars_at_close(bars, bell):
    """Use the regular session only. Never turn a missing minute into a flat one."""
    start, end = market.session(market.day_of(bell))
    end = min(end, bell//300*300)
    series = [x for x in bars if start <= x[0] < end and x[5] > 0]
    if not series:
        return {}
    volume = sum(x[5] for x in series)
    vwap = sum((x[2]+x[3]+x[4])*x[5] for x in series)/(3*volume)
    tail = order_flow.window(series, end, 30)

    def trend(width):
        window = series[-2*width:]
        if len(window) < 2*width or any(x[0] != end-(2*width-i)*60 for i,x in enumerate(window)):
            return None
        prev, last = window[:width], window[width:]
        a,b = (max(x[2] for x in side) for side in (prev,last))
        c,d = (min(x[3] for x in side) for side in (prev,last))
        return "抬升" if b>a and d>c else "降低" if b<a and d<c else "交错"

    return dict(vwap=round(vwap,4), minutes=len(series), expected=(end-start)//60,
                five=trend(5), fifteen=trend(15), tail=tail and tail["change"],
                pressure=tail and tail["score"], end=end)


def themes(rows, extended=False):
    """Do not mix prior turnover with off-hours quotes, or rank a one-stock basket."""
    result = []
    benchmark = rows.get("QQQ",{}).get("change")
    for name, members in THEMES.items():
        valid = sorted((rows[s] for s in members if s in rows), key=lambda x:(-x["change"],x["symbol"]))
        n = len(valid)
        enough = n >= 3 and 2*n >= len(members)
        value = round(mean(r["change"] for r in valid),3) if enough else None
        ratios = [r["ratio"] for r in valid if r.get("ratio") is not None and not extended]
        ratio = round(mean(ratios),2) if enough and len(ratios)*2 >= n else None
        breadth = sum(r["change"]>0 for r in valid)
        tape = [r for r in valid if r.get("vwap") and not extended]
        tails = [r["tail"] for r in tape if r.get("tail") is not None]
        edge = round(value-benchmark,3) if enough and benchmark is not None else None
        label = "样本不足"
        if enough:
            label = "涨跌分化"
            if value>0 and breadth*2>n:
                label = "普遍走强" if extended or ratio is None else ("放量走强" if ratio>=1 else "缩量上涨")
            if value<0 and breadth*2<n:
                label = "普遍走弱" if extended or ratio is None else ("放量走弱" if ratio>=1 else "缩量下跌")
        result.append(dict(name=name, n=n, total=len(members), up=breadth, change=value, edge=edge,
                           ratio=ratio, ratioN=len(ratios), label=label, leader=valid[0]["symbol"] if enough else None,
                           above=sum(r["price"]>r["vwap"] for r in tape), covered=len(tape), tailN=len(tails),
                           tail=round(mean(tails),2) if tails and len(tails)*2>=n else None))
    return sorted(result,key=lambda t:(t["change"] is None,-(t["change"] or 0)))


def preference(groups):
    ranked = [t for t in groups if t["change"] is not None]
    if len(ranked)<2:
        return f"有效样本不足，仅 {len(ranked)} 个板块达到门槛，暂不比较资金偏好。"
    top = ranked[0]
    note = f'{top["name"]}相对最强，{top["change"]:+.2f}%，{top["up"]}/{top["n"]} 上涨。'
    note += f'{ranked[-1]["name"]}最弱，{ranked[-1]["change"]:+.2f}%。'
    if top["covered"]>=3 and top["above"]*2<top["covered"] and top["change"]>0:
        note += "领先板块多数仍低于日内均价，注意冲高回落。"
    return note


def compare(rows, groups, before):
    """Measure the move only in names quoted in both samples."""
    for name,row in rows.items():
        price = before.get(name,{}).get("price")
        if price:
            row["since"] = round(100*(row["price"]/price-1),3)
    for group in groups:
        names = THEMES[group["name"]]
        moves = [rows[s]["since"] for s in names if s in rows and "since" in rows[s]]
        group["compared"] = len(moves)
        if len(moves)>=3 and 2*len(moves)>=len(names):
            group["since"] = round(mean(moves),3)


def audit_rows(audit, day):
    session = next((s for s in audit.get("sessions",[]) if s["day"]==day),None)
    if not session:
        return None
    records = []
    for item in session.get("rows",[]):
        ref, price = item.get("ref"), (item.get("path") or {}).get("close")
        move = None
        if item.get("hit") and market.positive(ref) and market.positive(price) and item.get("side") in ("short","long"):
            move = round(100*(price/ref-1)*(-1 if item["side"]=="short" else 1),2)
        records.append(dict(symbol=item["symbol"], label=item["label"], side=item.get("side"), state=item["state"],
                            level=item.get("level"), ref=ref, hit=item.get("hit"), close=price, move=move,
                            late=bool(item.get("late")), net=item.get("net")))
    return dict(rows=records, gap=session.get("gap"), missing=session.get("missing"), warning=audit.get("warning"))


def closing_plan(screen, day):
    """Keep the model's previous holding distinct from a new signal."""
    large = []
    for r in screen.get("rows",[]):
        item = r.get("large")
        if item and item["day"]==day and r.get("confirmed"):
            large.append(dict(item, symbol=r["symbol"],price=r["price"]))
    large.sort(key=lambda r:1-r["buyAt"]/r["price"] if r.get("buyAt") else -100)
    dips = [r for r in (screen.get("bounce") or {}).get("rows",[]) if r["day"]==day]
    return dict(large=large, dips=dips)


def valid_extra(row, clock, now):
    return (row and row.get("phase")==clock["phase"] and row.get("day")==market.phase_day(clock,clock["phase"])
            and market.positive(row.get("price")) and market.positive(row.get("ref"))
            and market.positive(row.get("asOf")) and 0<=now-row["asOf"]<=STALE
            and market.extra_period(row["asOf"])==(clock["phase"],row["day"]))


def quoted(row, clock, now):
    if not valid_extra(row,clock,now):
        return None
    return dict(price=row["price"], change=round(100*(row["price"]/row["ref"]-1),3),
                asOf=row["asOf"], source=row.get("source","Yahoo Finance"))


def read_many(names, fetch):
    """Bound additional fetches. Stop dispatching batches on throttling."""
    result = {}
    stop = threading.Event()

    def attempt(name):
        if stop.wait(.25):
            return
        try:
            return fetch(name)
        except market.RateLimited:
            stop.set()
        except (market.FeedError,OSError,ValueError,TypeError,LookupError) as exc:
            if getattr(exc,"code",None)==429:
                stop.set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for name, data in zip(names,pool.map(attempt,names)):
            if data:
                result[name] = data
    return result, stop.is_set()


def sample_extra(symbol, clock, quote, now):
    if clock["phase"]=="night":
        return night_quotes.fetch(symbol,clock)
    # The most recent confirmed close anchors pre/post changes. No synthetic quotes.
    if not quote or not market.positive(quote.get("price")):
        return None
    data = market.fetch(symbol,"1m","1d",extended=True)
    daily = [(clock["day"],None,None,None,quote["price"])]
    return market.extra_series(market.candles(data),daily,now,summary=True).get(clock["phase"])


def extended_rows(server, clock, names, quotes, source):
    watch = server.watch

    def latest(s):
        options = [q for q in (source.get(s,{}).get("outer"),market.current_extra(watch.rows.get(s,{}),clock),
                               watch.nights.last(s,clock)) if q]
        return max((q for q in options if valid_extra(q,clock,time.time())),key=lambda q:q["asOf"],default=None)

    pending = [s for s in names if not latest(s)]
    # Reuse the continuously sampled watchlist and limit extra overnight page transfers.
    if clock["phase"]=="night":
        pending = pending[:48] if watch.nights.pause<=time.time() else []
    fetched,limited = read_many(pending,lambda s:sample_extra(s,clock,quotes.get(s),int(time.time())))
    rows = {}
    now = int(time.time())
    for s in names:
        options = [q for q in (latest(s),fetched.get(s)) if valid_extra(q,clock,now)]
        if options:
            row = quoted(max(options,key=lambda q:q["asOf"]),clock,now)
            rows[s] = dict(row,symbol=s)
    return rows,limited


def regular_rows(server, names, quotes, source, day, end, settled):
    watch = server.watch

    def minute(s):
        cached = watch.rows.get(s,{})
        try:
            data = market.fetch(s,"1m","5d")
        except market.RateLimited:
            raise
        except market.FeedError:
            if cached.get("day")==day and cached.get("asOf",0)>=end:
                return bars_at_close(cached.get("minutes",[]),end)
            return {}
        tape = bars_at_close(market.candles(data),end)
        meta = data["meta"]
        volume = meta.get("regularMarketVolume")
        stamp = meta.get("regularMarketTime")
        if not (settled and market.positive(volume) and market.positive(stamp)
                and end<=stamp<=end+900 and s in quotes):
            return tape
        amount = quotes[s]["price"]*volume
        tape["amount"] = round(amount)
        if not source.get(s,{}).get("turnoverRatio"):
            try:
                daily = market.fetch(s,"1d","3mo")
                prior = [c*v for t,_,_,_,c,v in market.candles(daily) if str(market.day_of(t))<day][-20:]
                if len(prior)==20 and min(prior)>0:
                    tape["ratio"] = round(amount/mean(prior),3)
            except market.RateLimited:
                raise
            except market.FeedError:
                pass
        return tape

    tape,limited = read_many([s for s in names if s in quotes],minute)
    rows = {}
    for s in names:
        if s not in quotes:
            continue
        q = quotes[s]
        # Intraday accumulated volume and all-day turnover are not comparable.
        ratio = source.get(s,{}).get("turnoverRatio") if settled else None
        rows[s] = dict(symbol=s,price=q["price"],change=q["change"],asOf=q["stamp"],ratio=ratio)
        rows[s].update(tape.get(s,{}))
    return rows, limited


def make_report(server, event, started):
    kind, day, slot = event["kind"],event["day"],event["slot"]
    clock = market.market_clock(started)
    cash = kind=="close" or clock["open"]
    base = day if cash else clock["day"]
    _,bell = market.session(date.fromisoformat(base))
    scanner = server.watch.strength
    broad = scanner.snapshot(started)
    screen = server.screen.snapshot().get("latest") or {}
    if broad.get("day")!=base or broad.get("slot")!=strength.schedule(started)[1]:
        raise market.FeedError("等候跨行业扫描更新")
    if screen.get("day")!=base or bool(screen.get("provisional"))!=clock["open"]:
        raise market.FeedError("等候批量筛选完成")
    audit = audit_rows(server.watch.audit.latest,base)
    if (not audit and kind=="close" and started<slot+240):
        raise market.FeedError("等候逐笔复盘完成")
    source = {r["symbol"]:r for r in screen["rows"] if r.get("confirmed") or clock["open"]}
    quotes = {r["symbol"]:r for r in broad["rows"] if not r["lag"] and
              (r["stamp"]>=bell if not clock["open"] else started-STALE<=r["stamp"]<=started)}
    if not quotes:
        raise market.FeedError("有效报价不足，等待重试")
    for s,r in source.items():
        if s not in quotes and r.get("confirmed"):
            quotes[s] = dict(price=r["price"],change=r["change"],stamp=r["asOf"])
    with server.watch.lock:
        watch = list(server.watch.names)
        for s,q in server.watch.rows.items():
            if (q.get("day")==base and q.get("asOf",0)>=bell and q.get("change") is not None):
                quotes.setdefault(s,dict(price=q["price"],change=q["change"],stamp=q["asOf"]))
    picks = [p["symbol"] for p in broad.get("picks",[])]
    leaders = broad.get("leaders",[])
    # Give different sectors an opportunity before spending the overnight quote budget.
    baskets = [ls[i] for i in range(max(map(len,THEMES.values()))) for ls in THEMES.values() if i<len(ls)]
    names = list(dict.fromkeys(FOCUS+watch+leaders+picks+baskets))
    notes = list(broad.get("warnings",[]))
    if broad.get("missed"):
        notes.append(f'跨行业漏扫 {len(broad["missed"])} 轮，详见跨板块选股。')
    if broad.get("kind")=="补扫":
        notes.append("跨行业基准来自补扫。")
    if cash:
        end = bell if kind=="close" else started//300*300
        rows, limited = regular_rows(server,names,quotes,source,base,end,kind=="close")
        if len(rows)<len(names)*.5:
            notes.append("常规盘覆盖不足一半。")
    else:
        rows,limited = extended_rows(server,clock,names,quotes,source)
        notes.append("仅比较盘外有效报价，未确认资金净流入。")
    if limited:
        notes.append("行情源限流，部分数据缺失。")
    now = int(time.time())
    if not cash and market.market_clock(now)["phase"]!=clock["phase"]:
        raise market.FeedError("行情时段已切换")
    if not rows:
        raise market.FeedError("暂无及时报价")
    if not cash and len(rows)<5 and started-slot<180:
        raise market.FeedError("等待更多盘外报价")
    groups = themes(rows,not cash)
    for s,row in rows.items():
        if s in quotes and not cash:
            row["lastChange"] = quotes[s]["change"]
    def eligible(s):
        x = rows.get(s,{})
        return (x.get("change",0)>0 and x.get("amount",0)>100_000_000 and (x.get("ratio") or 0)>=1.5 and x.get("vwap")
                and x["price"]>x["vwap"] and x["five"]==x["fifteen"]=="抬升")
    strong = [s for s in leaders if eligible(s)] if kind=="close" else []
    top = sorted((s for s in rows if rows[s]["change"]>0 and s not in ("SOXL","SOXS","TQQQ","CIBR","QQQ","SOXX","SMH","SPY")),
                 key=lambda s:-rows[s]["change"])[:5]
    if audit and audit.get("gap",0) and audit["gap"]>=300:
        notes.append("逐笔记录曾中断，不能据此确认所有信号。")
    reference = [] if cash else [dict(name=t["name"],change=t["change"],ratio=t["turnover"])
                                 for t in screen.get("themes",[])]
    return dict(event,started=started,finished=now,late=started-slot>300,base=base,reference=reference,
                phase="close" if kind=="close" else clock["phase"],cash=cash,
                themes=groups,preference=preference(groups),requested=len(names),rows=rows,
                missing=[s for s in names if s not in rows],notes=notes,watch=watch,top=top,strong=strong,
                plan=closing_plan(screen,base),audit=audit,leaders=leaders,picks=broad.get("picks",[]),
                broadAt=broad["updated"],broadCount=broad["stockCount"],broadUp=sum(s["up"] for s in broad["sectors"]),
                sectors=broad["sectors"],missed=broad.get("missed",[]),firstSeen=broad.get("firstSeen",[]))

def slots(day):
    """Day is the US trading date, even when the owner's pre-open is after midnight."""
    if today.shut(day):
        return []
    start, end = market.session(day)
    local = adelaide(start)
    noon = local.replace(year=day.year, month=day.month, day=day.day, hour=11, minute=30)
    checkpoints = [(int(noon.timestamp()),"morning","11:30 观察"),
                   (int(noon.timestamp())+8*3600,"evening","19:30 观察"),
                   (start-900,"before","开盘前"), (end+900,"close","收盘复盘")]
    return [dict(day=str(day),slot=t,kind=k,title=title) for t,k,title in sorted(checkpoints)]


def calendar(now):
    d = market.day_of(now)
    return [event for i in range(-8,9) for event in slots(d+timedelta(days=i))]


def eligible(event, now):
    slot = event["slot"]
    if slot>now:
        return False
    clock = market.market_clock(now)
    if event["kind"]=="close":
        return not clock["open"] and event["day"]==clock["day"]
    expected = market.market_clock(slot)
    if expected["phase"]!=clock["phase"] or expected["day"]!=clock["day"]:
        return False
    if clock["open"]:
        return now-slot<300
    if event["kind"]=="before":
        return now<clock["nextOpen"]-90
    return now<min(slot+4*3600,clock["boundary"]-90,clock["nextOpen"]-900)


class Book:
    """One immutable gzip per checkpoint. A later observation cannot impersonate a missed one."""
    def __init__(self, folder, updates):
        self.root = folder/"briefings"
        self.root.mkdir(exist_ok=True)
        self.updates = updates
        self.history = []
        for path in sorted(self.root.glob("*.json.gz"),reverse=True)[:80]:
            row = strength.read(path,{})
            if row.get("finished"):
                self.history.append(self.summary(row))
        self.error = ""
        self.busy = None
        self.retry = {}
        self.wake = None
        self.since = strength.read(self.root/"since.json",None)
        if not self.since:
            self.since = int(time.time())
            strength.save(self.root/"since.json",self.since)

    @staticmethod
    def summary(report):
        return {k:report[k] for k in ("day","slot","title","kind","started","finished","late")}

    def path(self, slot):
        return self.root/f"{slot}.json.gz"

    def snapshot(self, now, selected=0):
        history = self.history
        when = calendar(now)
        done = {e["slot"] for e in history}
        missing = [e for e in when if self.since<=e["slot"]<=now-300 and e["slot"] not in done and not eligible(e,now)]
        key = selected or (history[0]["slot"] if history else None)
        report = strength.read(self.path(key),None) if key in done else None
        if report:
            report["preference"] = preference(report["themes"])
            if not report["cash"] and not report.get("reference"):
                prior = next((r for r in history if r["kind"]=="close" and r["day"]==report["base"]),None)
                if prior:
                    report["reference"] = strength.read(self.path(prior["slot"]),{}).get("themes",[])
        return dict(report=report,history=history,now=now,upcoming=[e for e in when if e["slot"]>now][:4],
                    missed=missing[-8:],busy=self.busy,error=self.error,
                    wake=self.wake.status if self.wake else "unavailable")

    def record(self, data):
        previous = next((r for r in self.history if r["day"]==data["day"] and r["slot"]<data["slot"]),None)
        if previous:
            last = strength.read(self.path(previous["slot"]),{})
            data["previous"] = previous
            compare(data["rows"],data["themes"],last.get("rows",{}))
        strength.save(self.path(data["slot"]),data)
        self.history = sorted([self.summary(data)]+self.history,key=lambda r:-r["slot"])[:80]
        self.error = ""
        self.updates.publish("board")

    def step(self, server, now):
        events = calendar(now)
        next_slot = min(e["slot"] for e in events if e["slot"]>now)
        if self.wake:
            try:
                self.wake.schedule(next_slot,now)
            except OSError:
                logging.warning("Wake timer unavailable, scanning when awake")
                self.wake = None
        done = {e["slot"] for e in self.history}
        for event in reversed(events):
            slot = event["slot"]
            if slot in done or not eligible(event,now) or now<self.retry.get(slot,0):
                continue
            self.busy = event
            try:
                data = make_report(server,event,now)
                if (event["kind"]!="close" and market.market_clock(data["finished"])["phase"]
                        != market.market_clock(now)["phase"]):
                    raise market.FeedError("时段已切换，跳过过期数据")
                self.record(data)
                self.retry.pop(slot,None)
            except Exception as exc:
                elapsed = now-slot
                wait = 15 if elapsed<300 else 180
                if not isinstance(exc,market.FeedError):
                    logging.exception("Checkpoint unavailable")
                self.error = event["title"]+" · "+(str(exc) if isinstance(exc,market.FeedError) else "暂不可用")
                self.retry[slot] = now+wait
            finally:
                self.busy = None
            return 2
        return max(1,min(10,next_slot-now))

    def run(self,server):
        try:
            self.wake = briefing_wake.create()
        except (AttributeError,OSError):
            logging.warning("This system does not support scheduled wake")
        while True:
            try:
                time.sleep(self.step(server,int(time.time())))
            except Exception:
                logging.exception("Checkpoint scheduler failed")
                time.sleep(30)
