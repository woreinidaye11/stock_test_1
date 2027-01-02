"""Daily audit of named dashboard setups. Never touches a broker or the strategy ledgers."""
from datetime import date
import json
import logging
from pathlib import Path
import time

import breakout
import exit_rules
import hybrid
import market
import multiframe as mt
import parallel
import rebound
import runner_study
import strategy
import today
import trend

LABELS = {"breakout":"基金突破", "hot":"热门股突破", "intraday":"日内回踩", "trend":"早盘顺势",
          "scan":"多周期独立观察", "pair":"多周期对照", "bounce":"急跌反弹", "classic":"经典反弹",
          "screen":"批量回踩", "double":"SOXL 长线观察", "note":"手工记录", "rebound":"反弹研究"}
OPEN = {"bounce", "classic", "double"}
OVERNIGHT = {"hot", "breakout"}
BAR = mt.BAR


def risk(history, day):
    """Only completed sessions strictly before the setup. Never use the setup day's extremes."""
    prior = strategy.previous(day)
    prices = {d:b[4] for d,b in history.items() if d < day}
    keys = sorted(prices)
    if len(keys)<22 or keys[-1]!=prior:
        return {}
    cursor = prior
    for d in reversed(keys[-22:]):
        if cursor!=d:
            return {}
        cursor = strategy.previous(d)
    return factors([history[d] for d in keys],prior)


def factors(bars, prior):
    """Same risk labels on contiguous live or historical sequences through the prior close."""
    values = [b[4] for b in bars]
    last = values[-1]
    fast, slow = (today.line(values,n)[-1] for n in (10,21))
    gain = last/values[-22]-1
    stretch = last/slow-1
    draw = last/max(b[2] for b in bars[-20:])-1
    rsi = market.rsi(values)
    return dict(prior=prior,prev=last,fast=round(fast,3),slow=round(slow,3),rsi=rsi,
                gain=round(gain,5),stretch=round(stretch,5),draw=round(draw,5),
                hot=gain>=.35 or stretch>=.12 or rsi>=75,
                depressed=draw<=-.15 or rsi<=30,
                bias="down" if last<min(fast,slow) else "up" if last>max(fast,slow) else "mixed")


def warnings(daily, side="long"):
    if not daily:
        return ["前一场日线不足"]
    why = []
    long = side=="long"
    if daily["hot"]:
        why.append("高位回撤风险" if long else "强势延续风险")
    if daily["depressed"]:
        why.append("深跌后反弹待确认" if long else "深跌反抽风险")
    if daily["bias"]==("down" if long else "up"):
        why.append("前收低于两条均线" if long else "前收高于两条均线")
    return why


def load_history(symbol):
    raw = market.fetch(symbol,"1d","1y")
    history = {str(market.day_of(b[0])):b for b in market.candles(raw)}
    meta = raw["meta"]
    stamp = meta.get("regularMarketTime")
    if stamp and stamp>=market.session(market.day_of(stamp))[1]:
        fields = [meta.get("regularMarket"+k) for k in ("Open","DayHigh","DayLow","Price")]
        if all(map(market.positive,fields)):
            history.setdefault(str(market.day_of(stamp)),(stamp,*fields,0))
    return history


def identity(r):
    return "|".join((r["source"],r["symbol"],r["side"],str(r.get("noteTime",""))))


def entry(source, day, name, side="long", **kwargs):
    return dict(source=source, label=LABELS[source], day=day, symbol=name, side=side, **kwargs)


def trigger(source,x):
    day = x["day"]
    hit = x.get("hit")
    detected = x.get("detected")
    late = x["seen"]>=parallel.session(day)[0] or bool(hit and
           (not detected or not 0 <= detected-hit <= breakout.SEEN))
    return entry(source,day,x["fund"],seen=x["seen"],hit=hit,detected=detected,late=late,
                 ref=x.get("paid"),level=x.get("level"),opening=x.get("opening"),sold=x.get("sold"),
                 net=x.get("net"),sale=breakout.sale(x),
                 state="done" if "net" in x else "hit" if hit else "expired" if x.get("over") else "waiting")


def collect(server, days, now):
    """Read named setups, including skips and failed observations. No account balances or positions."""
    ledger = server.watch.parallel.ledger
    records = list(ledger.records.copy().values()) if ledger else []
    pairs = {(r["day"],r["symbol"]):r for r in records if r["group"]=="pair"}
    for key,source in (("breakout",server.breakout),("hot",server.hot)):
        with source.lock:
            saved = source.items
        for name,group in saved.items():
            for day in days & group.keys():
                x = group[day]
                if x.get("rank") or not x["step"]:
                    continue
                row = trigger(key,x)
                pair = pairs.get((day,name))
                if pair:
                    row["confirmation"] = {k:pair[k] for k in ("end","state","why","notice","first") if k in pair}
                yield row
    for day in days:
        x = server.watch.intraday.history.get(day)
        if x:
            yield entry("intraday",day,x["symbol"],seen=x["seen"],detected=x["seen"],decision=x["end"],
                        ref=x["entry"],stop=x["stop"],target=x["target"],style=x["style"],ratio=x["volume"],
                        hit=x["fromTime"] if "net" in x else None, window=x["fromTime"],until=x["until"],
                        state=x.get("state","waiting"),at=x.get("at"),sold=x.get("price"),net=x.get("net"))
        x = server.trend.days.get(day,{}).get("signal")
        if x:
            # SQQQ itself is held long. Do not negate its return a second time.
            yield entry("trend",day,x["fund"],seen=x["seen"],detected=x["seen"],decision=x["time"],
                        ref=x["paid"],hit=x["time"],stop=x["stop"],state=x.get("state","hit"),
                        at=x.get("at"),sold=x.get("price") if "net" in x else None,net=x.get("net"),
                        late=not 0<=x["seen"]-x["time"]<trend.LATE
                        or trend.quiet(x["seen"]) or trend.quiet(x["time"]))
    for x in records:
        if x["day"] not in days or (x["group"]=="pair" and "limit" not in x):
            continue
        yield entry(x["group"],x["day"],x["symbol"],x["side"],seen=x["recorded"],detected=x["recorded"],
                    decision=x["end"],ref=x.get("paid"),level=x.get("limit"),hit=x.get("filled"),
                    state=x["state"],sale=x["sale"],sold=x.get("sold"),net=x.get("net"))
    screen = server.screen.snapshot()
    study = (screen.get("latest") or {}).get("strategy") or {}
    for plan in (study.get("plan"),study.get("review")):
        if plan and plan["target"] in days:
            for name,x in plan["candidates"].items():
                yield entry("screen",plan["target"],name,level=x["high"],stop=x["low"],
                            state=x["state"],seen=study.get("read"))
    for key,rows in (("bounce",(screen.get("bounce") or {}).get("rows",[])),
                     ("classic",server.classic.view(now)["rows"])):
        for r in rows:
            if r["next"] in days and r["action"] in ("buy","hold","sell"):
                yield entry(key,r["next"],r["fund"],action=r["action"],state=r["action"],index=r["index"])
    d = server.double.view(now)
    if (d.get("day") and (d.get("weather") or {}).get("fit") and not d.get("stopped")
            and not d.get("trade") and not (d.get("signal") or {}).get("wait")):
        day = str(today.after(date.fromisoformat(d["day"])))
        if day in days:
            yield entry("double",day,d["fund"],action="observe",state="observe")


def frame(row, bars, end, start):
    """Each checkpoint ends on a closed 5m bar. Never borrow a subsequent bar for a missing one."""
    group = [bars.get(t) for t in range(start,end,BAR)]
    if not group or not all(group):
        return dict(end=end,missing=True)
    last = group[-1]
    volume = sum(b[4] for b in group)
    avg = sum(sum(b[1:4])*b[4] for b in group)/(3*volume)
    sign = mt.SIDES[row["side"]]
    price = last[3]
    n = len(group)//3*3
    quarters = [mt.quarter(group[i:i+3]) for i in range(max(0,n-6),n,3)]
    structure = None
    if len(quarters)==2:
        a,b = quarters
        structure = all((b[i]-a[i])*sign>0 for i in (1,2)) and (b[3]-b[0])*sign>0
    ratio = 5*last[4]/sum(b[4] for b in group[-6:-1]) if len(group)>=6 else None
    why = []
    if n<6:
        why.append("不足两根15分钟线")
    elif not structure:
        why.append("15分钟结构未确认")
    if sign*(price-last[0])<=0:
        why.append("5分钟方向不符")
    if ratio is not None and ratio<mt.VOLUME:
        why.append("量比不足")
    if sign*(price-avg)<=0:
        why.append("未站上VWAP" if sign==1 else "未跌破VWAP")
    level = row.get("level") or row.get("ref")
    lost = bool(level and sign*(price-level)<0)
    if lost and (not row.get("hit") or end>row["hit"] or row.get("decision")):
        why.append("失守参考位" if sign==1 else "反弹越过参考位")
    return dict(end=end,price=round(price,4),vwap=round(avg,4),structure=structure,
                ratio=round(ratio,2) if ratio is not None else None,why=why,lost=lost,
                doubleLoss=lost and sign*(price-avg)<0)


def checkpoints(row,bars,start,close):
    """Separate pre-signal evidence from the earliest follow-up, including a later double failure."""
    hit = row.get("hit")
    decision = row.get("decision") or hit or start
    earlier = decision//BAR*BAR
    first = min(close,max(start+900,earlier+BAR))
    result = {}
    if earlier>start:
        result["before"] = frame(row,bars,earlier,start)
    result["first"] = frame(row,bars,first,start)
    for at in range(first,close+1,BAR):
        f = frame(row,bars,at,start)
        if f.get("doubleLoss"):
            result["failed"] = f
            break
    return result


def tape(symbol, day, history, now):
    start, end = parallel.session(day)
    raw = market.fetch(symbol,"1m","5d")
    minutes = {}
    for t,o,h,l,c,v in market.candles(raw):
        if start<=t<end and t%60==0 and v:
            minutes[t] = None if t in minutes else (o,h,l,c,v)
    stamp = raw["meta"].get("regularMarketTime")
    price = raw["meta"].get("regularMarketPrice")
    if not (stamp and stamp>=end and str(market.day_of(stamp))==day and market.positive(price)):
        price = history.get(day,[None]*5)[4]
    five = mt.closed(market.fetch(symbol,"5m","5d"),now)["bars"]
    return dict(minutes={k:b for k,b in minutes.items() if b},five=five,close=price)


def movement(ref, price, sign):
    return round((price/ref-1)*sign,6) if ref and price else None


def replay(row, data):
    """Counterfactual hold through close, independent of rule exits. Do not invent trades."""
    start, close = parallel.session(row["day"])
    mins, bars, price = data["minutes"],data["five"],data["close"]
    sign = mt.SIDES[row["side"]]
    hit, ref = row.get("hit"),row.get("ref")
    result = dict(close=price,coverage=len(mins),total=(close-start)//60,
                  gaps=sum(not bars.get(t) for t in range(start,close,BAR)))
    if row["source"] in OPEN:
        if row["action"]=="sell":
            return result
        # A day-of reconstruction never appears as a published pre-open entry.
        hit,ref = start,(mins.get(start) or bars.get(start) or [None])[0]
        if row["action"]=="hold":
            ref = row.get("daily",{}).get("prev")
        result["openingRef"] = ref
    if row["source"]=="screen":
        hit = next((t for t,b in sorted(mins.items()) if b[1]>=row["level"]),None)
        if hit:
            ref = max(row["level"],mins[hit][0])
            result.update(cross=hit,openingRef=ref)
    if hit or row.get("decision"):
        result.update(checkpoints(dict(row,hit=hit,ref=ref),bars,start,close))
    if hit and start <= hit < close:
        check = hit//BAR*BAR+2*BAR
        if check<=close:
            result["entryCheck"] = frame(dict(row,hit=hit,ref=ref),bars,check,start)
    if not (hit and ref):
        return result
    result["toClose"] = movement(ref,price,sign)
    # Exclude the touch candle entirely. For fills only known within a 5m bar, skip all five minutes.
    delay = BAR if row["source"] in ("scan","pair","rebound") else 60
    after = start if row["source"] in OPEN else hit+delay
    later = [b for t,b in mins.items() if after<=t<close]
    later.extend(bars[t] for t in range(start,close,BAR) if t>=after and bars.get(t))
    if later:
        high = max(b[1] for b in later)
        low = min(b[2] for b in later)
        worst,best = (low,high) if sign==1 else (high,low)
        result.update(worst=worst,best=best,mae=min(0,movement(ref,worst,sign)),mfe=max(0,movement(ref,best,sign)))
    if row["source"] in OVERNIGHT and row.get("detected"):
        minute = (row["detected"]//60+1)*60
        if minute in mins:
            actual = mins[minute][0]
            result.update(nextMinute=minute,nextPrice=actual,afterNotice=movement(actual,price,sign))
    return result


def current_warnings(row):
    why = warnings(row.get("daily"),row["side"])
    if row.get("late"):
        why.insert(0,"延迟或补录")
    if row.get("failure"):
        why.append("参考位与VWAP均已失守" if row["side"]=="long" else "价格已反弹越过参考位及VWAP")
    confirmation = row.get("confirmation")
    if confirmation and confirmation["state"] in ("review","skipped","missing","missed"):
        why.append("多周期未通过或已过期")
    return why


def risk_timing(row):
    """The daily input can predate a signal even when this service only evaluated it later."""
    if not row.get("checked"):
        return "missing"
    start,close = parallel.session(row["day"])
    event = row.get("decision") or row.get("hit") or (row.get("path") or {}).get("cross")
    if row["source"] in OPEN:
        event = start
    return "prior" if row["checked"]<=(event or close) else "replay"


def monitor(row, sample, now):
    """Keep the first observed failure even if price recovers before close. No new polling."""
    event = row.get("decision") or row.get("hit")
    level = row.get("level") or row.get("ref")
    if not event or not level or not sample or sample.get("error") or row.get("failure"):
        return
    start,close = parallel.session(row["day"])
    end = sample["end"]
    if not (max(start+900,event//BAR*BAR+BAR)<=end<=close and 0<=now-end<=mt.MAX_LAG):
        return
    sign = mt.SIDES[row["side"]]
    if all(sign*(sample["price"]-p)<0 for p in (level,sample["vwap"])):
        row["failure"] = dict(end=end,price=sample["price"],vwap=sample["vwap"],observed=now)


def coverage(session, now):
    start,close = parallel.session(session["day"])
    if min(now,close) <= start:
        return
    old = session.get("last",start)
    through = min(now,close)
    if old>=close or through-old<60 and through!=close:
        return
    session["gap"] = max(session.get("gap",0),through-old)
    session["last"] = through


def note(day, symbol, clock, price, side, now):
    """Explicitly timestamped off-dashboard ideas can be audited without introducing a live signal."""
    d = date.fromisoformat(day)
    h,m = map(int,clock.split(":"))
    start,end = market.session(d)
    at = start + ((h-9)*60+m-30)*60
    if (today.shut(d) or not 0<=m<60 or not start<=at<end or at>now or not market.positive(price)
            or side not in mt.SIDES or not market.SYMBOL.fullmatch(symbol) or d.isoformat()!=day):
        raise ValueError("请核对美东交易日期、常规盘时间、代码和参考价")
    return entry("note",day,symbol,side,seen=now,hit=at,noteTime=at,ref=price,state="observe",
                 late=now-at>mt.MAX_LAG)


class Book:
    """One writer. Keep one file per session, cache only recent sessions and retry incomplete tapes."""
    def __init__(self, folder):
        self.path = folder/"daily-reviews"
        self.path.mkdir(exist_ok=True,parents=True)
        self.sessions = {}
        self.saved = {}
        self.retry = {}
        self.blocked = 0
        self.latest = dict(updated=0,sessions=[],warning="正在核对本机记录")
        self.live = {}
        self.exit_rows = []
        self.rebounds = {}
        self.bad = set()
        for path in sorted(self.path.glob("????-??-??.json"))[-32:]:
            try:
                session = json.loads(path.read_bytes())
                if session["day"]!=path.stem or not isinstance(session["rows"],dict):
                    raise ValueError("bad audit")
                self.sessions[path.stem] = session
                self.saved[path.stem] = self.encode(session)
            except (OSError,KeyError,ValueError,TypeError):
                self.bad.add(path.stem)
                logging.exception("Cannot read daily review %s",path.stem)

    @staticmethod
    def encode(data):
        return json.dumps(data,ensure_ascii=False,allow_nan=False,sort_keys=True)

    def session(self, day):
        return self.sessions.setdefault(day,dict(day=day,rows={}))

    def save(self):
        changed = False
        for day,session in self.sessions.items():
            data = self.encode(session)
            if day in self.bad or data==self.saved.get(day):
                continue
            path = self.path/(day+".json")
            tmp = path.with_suffix(".tmp")
            tmp.write_text(data,encoding="utf8")
            tmp.replace(path)
            self.saved[day] = data
            changed = True
        for day in sorted(self.sessions)[:-32]:
            self.sessions.pop(day)
            self.saved.pop(day,None)
        return changed

    def merge(self, new, now):
        session = self.session(new["day"])
        key = identity(new)
        old = session["rows"].get(key,{})
        row = dict(old,**new)
        row.setdefault("archived",now)
        if row.get("sale")!=old.get("sale") or row.get("sold")!=old.get("sold"):
            row.pop("saleClose",None)
        # A signal or late fill can arrive after the first post-close report.
        if any(row.get(k)!=old.get(k) for k in ("hit","ref","stop","level","decision","detected","action")):
            row.pop("path",None)
            row.pop("runner",None)
            row.pop("ambiguousStop",None)
        session["rows"][key] = row

    def watch_rebounds(self, server, day, now):
        saved = self.sessions.get(day,{}).get("rows",{}).values()
        panel = rebound.snapshot(server,day,parallel.session(day)[0],now,saved)
        for item in panel["rows"]:
            plan,reading = item["plan"],item["status"]
            if "decision" not in reading:
                continue
            setup = {k:reading[k] for k in ("decision","price","vwap","active","expires")}
            self.merge(entry("rebound",day,plan["symbol"],plan=plan,setup=setup,experimental=True,
                             level=plan["ref"],stop=plan["stop"],target=plan["target"],
                             detected=reading["seen"],**{k:reading[k] for k in
                             ("decision","seen","late","state","hit","ref","sold","net","at") if k in reading}),now)
        changed = self.rebounds!=panel
        self.rebounds = panel
        return changed

    def enrich(self, days, settled, now):
        started = time.monotonic()
        pending = {}
        for day in days:
            for row in self.sessions.get(day,{}).get("rows",{}).values():
                path = row.get("path") or {}
                if (not row.get("daily") or day<=settled and
                        (not path.get("close") or not path.get("coverage") or path.get("gaps")
                         or (runner_study.terms(row) and not row.get("runner") and not row.get("ambiguousStop"))
                         or (exit_rules.study_mode(row) and "exitStudy" not in path)
                         or (row["source"]=="breakout" and row.get("hit") and "hybrid" not in path))):
                    pending.setdefault(row["symbol"],[]).append(row)
        for name, rows in pending.items():
            if now<self.blocked:
                break
            key = tuple(sorted((r["day"],identity(r),r["state"]) for r in rows))
            if now<self.retry.get(key,0):
                continue
            self.retry[key] = now+900
            try:
                history = load_history(name)
                tapes = {}
                for r in sorted(rows,key=lambda x:x["day"],reverse=True):
                    day = r["day"]
                    if not r.get("daily"):
                        r["daily"] = risk(history,day)
                        if r["daily"]:
                            r["checked"] = now+int(time.monotonic()-started)
                    if day>settled:
                        continue
                    if day not in tapes:
                        tapes[day] = tape(name,day,history,now)
                    path = replay(r,tapes[day])
                    if exit_rules.study_mode(r):
                        path["exitStudy"] = exit_rules.replay(r,history,tapes[day])
                    if r["source"]=="breakout" and r.get("hit"):
                        series = [(k,*history[k][1:]) for k in sorted(history) if k<day]
                        path["hybrid"] = hybrid.review(r,series,tapes[day]["five"],parallel.session(day)[1])
                    old = r.get("path") or {}
                    if (not old or path.get("close") and path["coverage"]>=old["coverage"] and path["gaps"]<=old["gaps"]):
                        r["path"] = path
                    if not r.get("runner") and runner_study.terms(r):
                        runner_study.seed(r,tapes[day]["five"],[(d,*history[d][1:]) for d in sorted(history)])
                if all(r.get("daily") and (r["day"]>settled or
                       (r.get("path") or {}).get("close") and r["path"]["coverage"]) for r in rows):
                    # Missing prints in thin ETFs can persist. Don't refetch them every cycle.
                    self.retry[key] = now+14400 if any(t.get("path",{}).get("gaps") or
                        runner_study.terms(t) and not t.get("runner") for t in rows) else 0
            except market.RateLimited:
                self.blocked = now+900
            except (market.FeedError,OSError,KeyError,TypeError,ValueError):
                logging.exception("Cannot review %s",name)

    def follow(self, watch, settled, now):
        """Continue old model entries with one completed daily bar per session.
        Share watchlist prices first. Limit fallback requests after a restart.
        """
        end = parallel.session(settled)[1]
        pending = {}
        for session in self.sessions.values():
            for row in session["rows"].values():
                book = row.get("runner")
                if runner_study.active(book) and (book["cursor"] < end or (
                        row.get("sold") and row.get("sale") and row["sale"]<=settled and not row.get("saleClose"))):
                    pending.setdefault(row["symbol"], []).append(row)
        budget = 4
        for symbol, rows in pending.items():
            key = ("runner", symbol, settled)
            if now < self.retry.get(key, 0):
                continue
            self.retry[key] = now+900
            try:
                cache = getattr(watch, "rows", {})
                cached = cache.get(symbol, {}) if isinstance(cache, dict) else {}
                history = cached.get("daily", [])
                if not history or history[-1][0] < settled or cached.get("asOf",0)<end:
                    if not budget or now < self.blocked:
                        self.retry.pop(key, None)
                        continue
                    budget -= 1
                    data = load_history(symbol)
                    history = [(d, *data[d][1:]) for d in sorted(data)]
                closes = {b[0]:b[4] for b in history if b[0]<=settled}
                for row in rows:
                    runner_study.advance(row["runner"], {}, history, end, daily=True)
                    if row.get("sold") and row.get("sale") in closes:
                        row["saleClose"] = closes[row["sale"]]
            except market.RateLimited:
                self.blocked = now+900
            except (market.FeedError, OSError, LookupError, ValueError, TypeError):
                logging.exception("Cannot extend holding study for %s", symbol)

    def publish(self, now, settled, live_day, warning):
        reports = []
        for day in sorted(self.sessions,reverse=True):
            if day>settled or day in self.bad:
                continue
            # Publish a detached tree so requests never observe partially updated rows.
            session = json.loads(self.saved[day])
            rows = list(session.pop("rows").values())
            for r in rows:
                r["warnings"] = current_warnings(r)
                r["diagnosis"] = runner_study.diagnose(r)
                study = r.get("path",{}).get("exitStudy")
                if study:
                    r["exitComparison"] = exit_rules.comparison(r,study)
                if r.get("path",{}).get("hybrid"):
                    r["hybridGross"] = hybrid.outcome(r,r["path"]["hybrid"])
            rows.sort(key=lambda x:(x.get("late",False),x.get("decision") or x.get("hit") or 0,x["symbol"]))
            missing = sum(not r.get("daily") or not (r.get("path") or {}).get("close")
                          or not (r.get("path") or {}).get("coverage") or bool((r.get("path") or {}).get("gaps")) for r in rows)
            reports.append(dict(session,rows=rows,missing=missing))
        live = {}
        for row in self.sessions.get(live_day,{}).get("rows",{}).values():
            live[identity(row)] = dict(why=current_warnings(row),daily=row.get("daily"),day=live_day)
        self.live = live
        self.exit_rows = [dict(r) for r in self.sessions.get(live_day,{}).get("rows",{}).values()
                          if exit_rules.study_mode(r) and not r.get("late")]
        self.latest = dict(updated=now,sessions=reports,warning=warning,settled=settled)

    def step(self,server,now):
        clock = market.market_clock(now)
        settled = breakout.settled(now)
        live_day = clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))
        days = {settled,clock["day"],live_day}
        # Resume partially collected days across holidays and short outages.
        cursor = settled
        for _ in range(4):
            cursor = strategy.previous(cursor)
            days.add(cursor)
        self.retry = {k:v for k,v in self.retry.items() if v>now}
        self.session(settled)
        self.session(clock["day"])
        for row in collect(server,days,now):
            self.merge(row,now)
        refresh = False
        try:
            refresh = self.watch_rebounds(server,live_day,now)
        except Exception:
            logging.exception("Rebound observation unavailable")
            refresh = bool(self.rebounds)
            self.rebounds = {}
        for path in (self.path/"notes").glob("*.json"):
            if path.name[:10] in days:
                try:
                    self.merge(note(**json.loads(path.read_bytes())),now)
                except (OSError,TypeError,ValueError):
                    logging.warning("Invalid manual review record %s",path.name)
        quotes = {s["symbol"]:s for s in server.watch.parallel.latest.get("rows",[])}
        for day in days:
            if day in self.sessions:
                coverage(self.sessions[day],now)
                if day==clock["day"] and now<=clock["close"]+mt.MAX_LAG:
                    for row in self.sessions[day]["rows"].values():
                        monitor(row,quotes.get(row["symbol"]),now)
        changed = self.save()
        self.enrich(days,settled,now)
        self.follow(server.watch,settled,now)
        for day in days & self.sessions.keys():
            for row in self.sessions[day]["rows"].values():
                row["riskTiming"] = risk_timing(row)
        changed = self.save() or changed
        warning = []
        if self.bad:
            warning.append("有复盘文件损坏，已保留原件")
        if now<self.blocked:
            warning.append("行情源限流，稍后补齐")
        if any(s.failed for s in (server.breakout,server.hot,server.watch.intraday,server.trend)):
            warning.append("原始记录读取异常")
        if not server.watch.parallel.ledger:
            warning.append("多周期记录尚未加载")
        note = " · ".join(warning)
        if (changed or refresh or self.latest.get("settled")!=settled or note!=self.latest.get("warning")
                or self.latest.get("active")!=live_day):
            self.publish(now,settled,live_day,note)
            self.latest["active"] = live_day
            server.updates.publish("board")
        return 20 if clock["open"] else 60

    def run(self,server):
        while True:
            try:
                pause = self.step(server,int(time.time()))
            except Exception:
                logging.exception("Recommendation review failed")
                self.latest = dict(self.latest,updated=int(time.time()),warning="复盘更新失败，等待重试")
                self.live = {}
                server.updates.publish("board")
                pause = 60
            time.sleep(pause)


if __name__=="__main__":
    import argparse
    parser = argparse.ArgumentParser(description="将聊天中的常规盘观察补入本机复盘，不能发单")
    parser.add_argument("day",help="美东 YYYY-MM-DD")
    parser.add_argument("symbol")
    parser.add_argument("clock",help="美东 HH:MM")
    parser.add_argument("price",type=float)
    parser.add_argument("--side",choices=mt.SIDES,default="long")
    args = parser.parse_args()
    args.symbol = args.symbol.upper()
    args.now = int(time.time())
    row = note(**vars(args))
    folder = Path(__file__).resolve().parents[1]/".kantu-local"/"daily-reviews"/"notes"
    folder.mkdir(parents=True,exist_ok=True)
    filename = f"{args.day}-{args.symbol}-{row['noteTime']}-{args.side}.json"
    with (folder/filename).open("x",encoding="utf8") as f:
        json.dump(vars(args),f,allow_nan=False)
    print(filename)
