"""Local-only, cross-device tracking. Price experiments never edit a position or send an order."""
from copy import deepcopy
import json
import logging
import threading
import time
import uuid

import breakout
import daytrade
import exit_rules as rules
import hybrid
import market
import multiframe
import runner_study
import strategy

STEP = rules.STEP
CORE = ("SOXL","TQQQ","LABU","SOXX")


def frame(row, cache, now, error=False):
    """Share v42's closed candles. Fill missing intervals only from five complete cash minutes."""
    clock = market.market_clock(now)
    stamp = min(row["asOf"],now,clock["close"])
    bars = {t:b for t,b in cache.get("bars",{}).items() if b and t+STEP<=stamp}
    mins = {b[0]:b for b in row["minutes"] if b[5]>0}
    for t in list(mins):
        if t%STEP or t+STEP>stamp or t in bars:
            continue
        group = [mins.get(k) for k in range(t,t+STEP,60)]
        if all(group):
            bars[t] = (group[0][1],max(b[2] for b in group),min(b[3] for b in group),
                       group[-1][4],sum(b[5] for b in group))
    day = clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))
    start = rules.session(day)[0]
    ctx = rules.context(row["daily"],bars,day,max(start,stamp))
    last = stamp//60*60-60
    if last>=start and last in mins:
        ctx["pivots"]["1"] = [mins[last][3],mins[last][2]]
    warning = ""
    if error or market.stale(row,clock,now):
        warning = "常规盘行情延迟或读取失败"
    elif not clock["open"] and (now<clock["close"]+breakout.READY or stamp<clock["close"]):
        warning = "等待收盘行情确认"
    elif not any(b[0]==strategy.previous(day) for b in row["daily"]):
        warning = "缺前一交易日"
    quote = dict(price=row["price"],asOf=row["asOf"],day=row["day"],warning=warning)
    return dict(ctx=ctx,bars=bars,days=row["daily"],quote=quote,stamp=stamp)


def prepare(data, source, now):
    ctx,quote = source["ctx"],source["quote"]
    symbol,mode = data["symbol"],data.get("mode")
    entry = data.get("entry")
    p = rules.design(ctx,mode,quote["price"] if entry is None else entry,data.get("stop"),
                     data.get("anchor","auto"),data.get("trigger"))
    p["size"] = rules.sizing(p["entry"],p["stop"],data.get("equity"),data.get("percent"),data.get("qty"))
    clock = market.market_clock(now)
    start,close = rules.session(ctx["day"])
    cursor = (now//STEP+1)*STEP if clock["open"] else clock["nextOpen"]
    warning = quote["warning"]
    if market.stale(quote,clock,now) or not start<=cursor<=close:
        warning = "时段已切换或行情延迟，等下一轮刷新"
    if cursor==close:
        cursor = rules.next_open(ctx["day"])
        warning = "已到最后一根 5 分钟线，等待收盘确认"
    if mode=="intraday":
        p["deadline"] = close
        if not clock["open"]:
            warning = "日内模式只在常规盘登记"
    if (quote["price"]-p["stop"])*p["sign"]<=0:
        warning = "常规盘价格已越过保护位，请先核对"
    if p["targets"] and (quote["price"]-p["targets"][0]["price"])*p["sign"]>=0:
        warning = "常规盘价格已到第一目标，不能补记此前的止盈"
    if ctx["gaps"] and mode=="breakout":
        warning = "5 分钟行情不全，无法连续判断突破"
    p.update(symbol=symbol,active=cursor,cursor=cursor,created=now,warning=warning,
             incomplete=ctx["gaps"],estimated=entry is None)
    return p


class Desk:
    def __init__(self,folder,updates):
        self.file = folder/"exit-watch.json"
        self.lock = threading.RLock()
        self.updates = updates
        self.updated = self.blocked = 0
        self.feed = market.Feed()
        self.extra,self.retry,self.cache = {},{},{}
        self.frames,self.items,self.signals,self.issues = {},[],[],{}
        self.warning = ""
        if self.file.exists():
            try:
                records = json.loads(self.file.read_bytes())
                if not isinstance(records,list) or not all(
                    isinstance(p,dict) and isinstance(p.get("id"),str) and isinstance(p.get("symbol"),str)
                    and market.SYMBOL.fullmatch(p["symbol"]) and p.get("mode") in rules.MODES
                    and all(k in p for k in ("cursor","entry","stop","left","events","size","targets","sign"))
                    for p in records):
                    raise ValueError("Invalid tracking records")
                self.items = records
            except (OSError,TypeError,ValueError):
                self.warning = "本机跟踪文件损坏，保留原文件，暂停写入"
                logging.exception("Cannot read exit records")

    def save(self,items):
        if self.warning:
            raise ValueError(self.warning)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(items,ensure_ascii=False,allow_nan=False),encoding="utf8")
        tmp.replace(self.file)
        self.items = items

    def snapshot(self):
        with self.lock:
            return dict(updated=self.updated,warning=self.warning,
                        quotes={k:f["quote"] for k,f in self.frames.items()},signals=self.signals,
                        plans=[dict(p,issue=self.issues.get(p["id"],"")) for p in self.items])

    def request(self,data,now):
        if not isinstance(data,dict) or data.get("op") not in ("preview","track","remove"):
            raise ValueError("未知跟踪操作")
        with self.lock:
            if data["op"]=="remove":
                items = [p for p in self.items if p["id"]!=data.get("id")]
                if len(items)==len(self.items):
                    raise ValueError("跟踪记录已变化，请刷新")
                self.save(items)
            else:
                name = data.get("symbol")
                if not isinstance(name,str) or name not in self.frames:
                    raise ValueError("未读到该标的常规盘行情")
                p = prepare(data,self.frames[name],now)
                if name=="SOXL" and "SOXX" in self.frames:
                    q = self.frames["SOXX"]
                    p["proxy"] = dict(q["quote"],ema=q["ctx"]["ema"],
                                      gaps=[v for k,v in q["ctx"]["levels"] if "下跳" in k and v>q["quote"]["price"]])
                if data["op"]=="preview":
                    return p
                if p["warning"]:
                    raise ValueError(p["warning"])
                if p["estimated"] or not data.get("qty"):
                    raise ValueError("跟踪需要手填成交价和股数")
                if data.get("confirmed")!=[p[k] for k in ("day","initial","targets","active")]:
                    raise ValueError("结构或起始时间已变化，请重新核算")
                if len(self.items)>=24 or any(x["symbol"]==name and x["left"] for x in self.items):
                    raise ValueError("已有同标的跟踪或达到 24 条上限，请先结束旧记录")
                p["id"] = uuid.uuid4().hex
                p["runner"] = runner_study.create(p["entry"],p["initial"],p["sign"],p["active"],"manual")
                self.save([p,*self.items])
            self.updated = max(now,self.updated+1)
        self.updates.publish("board")
        return dict(ok=True)

    def supplement(self,name,now,clock,need_bars,need_quote):
        """Only for tracked names outside the watchlist or missing v42 feeds."""
        if now<self.blocked:
            return
        for kind in ("quote","five"):
            if ((kind=="five" and not need_bars) or (kind=="quote" and not need_quote) or
                    now<self.retry.get((name,kind),0)):
                continue
            self.retry[name,kind] = now+60
            try:
                if kind=="quote":
                    self.extra[name] = self.feed.regular_row(name)
                else:
                    self.cache[name] = multiframe.closed(market.fetch(name,"5m","5d"),int(time.time()))
                if not clock["open"]:
                    until = clock["close"]+breakout.READY+10
                    retry = max(now+60,until) if now<until else now+1800
                    self.retry[name,kind] = min(retry,clock["nextOpen"]+3)
                elif kind=="five":
                    self.retry[name,kind] = now//STEP*STEP+STEP+15
                else:
                    self.retry[name,kind] = now+30
            except market.RateLimited:
                self.blocked = now+900
                return
            except (market.FeedError,OSError,ValueError,TypeError,KeyError):
                logging.warning("No exit data for %s",name)

    def process(self,frames,rows,now):
        signals,issues = [],{}
        for row in rows:
            f = frames.get(row["symbol"])
            if not f or f["ctx"]["day"]!=row["day"] or f["quote"]["warning"]:
                continue
            t = row.get("hit") or rules.session(row["day"])[0]
            if t//STEP*STEP+STEP>f["stamp"]:
                continue
            study = rules.replay(row,{b[0]:b for b in f["days"]},dict(five=f["bars"]),through=f["stamp"])
            if row["source"]=="breakout":
                study["hybrid"] = hybrid.review(row,f["days"],f["bars"],f["stamp"])
            signals.append(dict(study,symbol=row["symbol"],source=row["label"],hit=t))
        with self.lock:
            items = deepcopy(self.items)
            for p in items:
                if p["left"] and "runner" not in p and p.get("active"):
                    p["runner"] = runner_study.create(p["entry"],p.get("initial"),p["sign"],p["active"],"manual")
                if not p["left"] and not runner_study.active(p.get("runner")):
                    continue
                f = frames.get(p["symbol"])
                if not f:
                    issues[p["id"]] = "等待行情"
                    continue
                runner_study.advance(p.get("runner"),f["bars"],f["days"],f["stamp"])
                if not p["left"]:
                    continue
                issue = rules.advance(p,f["bars"],f["days"],f["stamp"])
                if not issue and p["left"] and not f["quote"]["warning"]:
                    day = str(market.day_of(p["cursor"]))
                    if day==f["ctx"]["day"]:
                        try:
                            rules.tighten(p,f["days"],day)
                        except ValueError as exc:
                            issue = str(exc)
                if issue or f["quote"]["warning"]:
                    issues[p["id"]] = issue or f["quote"]["warning"]
            changed = (items!=self.items or issues!=self.issues or signals!=self.signals or
                       {s:f["quote"] for s,f in frames.items()} != {s:f["quote"] for s,f in self.frames.items()})
            if items!=self.items:
                self.save(items)
            self.frames,self.signals,self.issues = frames,signals,issues
            if changed:
                self.updated = max(now,self.updated+1)
        if changed:
            self.updates.publish("board")

    def step(self,watch):
        now = int(time.time())
        clock = market.market_clock(now)
        with watch.lock:
            main,errors = dict(watch.rows),dict(watch.errors)
        with self.lock:
            tracked = {p["symbol"] for p in self.items if p["left"] or runner_study.active(p.get("runner"))}
        rows = list(watch.audit.exit_rows)
        # The original observer persists its result only after the trade ends.
        # Use its own retest check before showing an intraday position in progress.
        x = watch.intraday.history.get(clock["day"])
        if clock["open"] and x and x.get("state") not in daytrade.FINAL and x["symbol"] in main:
            r = main[x["symbol"]]
            end = min(now,r["asOf"],x["exitBy"])//STEP*STEP
            if x["until"]<=end<x["exitBy"]:
                signal = daytrade.follow(x,daytrade.aggregate(r["minutes"],x["end"],end),end)
                if signal["state"]=="tracking":
                    rows.append(dict(source="intraday",label="日内回踩",symbol=x["symbol"],day=clock["day"],
                                     hit=x["fromTime"],ref=x["entry"],stop=x["stop"]))
        wanted = tracked.union(CORE,(r["symbol"] for r in rows))
        parallel = watch.parallel.cache.copy()
        for s in sorted(wanted):
            self.supplement(s,now,clock,s in tracked and s not in parallel,s not in main)
            if s not in main and s in self.extra:
                main[s] = self.extra[s]
        now = int(time.time())
        frames = {s:frame(row,parallel.get(s) or self.cache.get(s,{}),now,bool(errors.get(s)))
                  for s,row in main.items()}
        self.process(frames,rows,now)
        if any(msg=="上次缓存，等待更新" for msg in errors.values()):
            return 5
        return 15 if clock["open"] else 45

    def run(self,server):
        while True:
            try:
                delay = self.step(server.watch)
            except Exception:
                logging.exception("Exit study unavailable")
                delay = 30
            time.sleep(delay)
