"""The owner's current round: equity and positions typed in by hand, next to the screen's candidates.

Everything stays in .kantu-local/plan.json. Nothing here reaches a broker, and the data provider
only ever sees ticker symbols. The rules themselves live in tools/sprint.py.

Decisions use confirmed closes, as the replay does. The latest price only feeds a second, purely
informative estimate. Orders are fixed before the open and never replaced during the session.
"""
import copy
from datetime import date
import json
import logging
import threading

import market
import sprint
import strategy
import today


KINDS = {1: "正股", 2: " 2 倍 ETF", 3: " 3 倍 ETF"}


class Conflict(ValueError):
    """The plan changed in another window after this one was opened."""


def number(value, label, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{label}需要是 {low:,.10g} 到 {high:,.10g} 之间的数字")
    return float(value)


def positions(values, latest):
    """Check the typed rows. The stop is always a price of the stock, also for a fund on it."""
    if not isinstance(values, list) or len(values) > sprint.SLOTS:
        raise ValueError(f"这套规则最多同时持有 {sprint.SLOTS} 只")
    result = []
    for p in values:
        if not isinstance(p, dict):
            raise ValueError("持仓格式不正确")
        symbol = market.symbols([p.get("symbol")])[0]
        multiple = p.get("multiple", 1)
        if isinstance(multiple, bool) or multiple not in KINDS:
            raise ValueError(f"请选择 {symbol} 是正股还是杠杆 ETF")
        stock = symbol if multiple == 1 else market.symbols([p["stock"]])[0] if p.get("stock") else None
        try:
            day = str(date.fromisoformat(p.get("day")))
        except (TypeError, ValueError):
            raise ValueError(f"请填写 {symbol} 的买入日期") from None
        if day > latest:
            raise ValueError(f"{symbol} 的买入日期还没到")
        result.append(dict(symbol=symbol, stock=stock, multiple=multiple, day=day,
                           shares=number(p.get("shares"), f"{symbol} 股数", .0001, 1e7),
                           entry=number(p.get("entry"), f"{symbol} 买入价", .01, 1e6),
                           stop=number(p.get("stop"), f"{symbol} 止损价", .01, 1e6)))
    if len({p["symbol"] for p in result}) != len(result):
        raise ValueError("同一只请合并成一行")
    return result


def identify(p, quote):
    """Compare the typed kind with the fund's own name, and find the stock its rules look at."""
    fund = quote and quote["leveraged"]
    if fund and fund["inverse"]:
        raise ValueError(f"{p['symbol']} 是反向 ETF，这套规则只做多")
    if quote and fund is not False:          # False: a row cached before the kind was recorded
        actual = fund["multiple"] if fund else 1
        if actual != p["multiple"]:
            raise ValueError(f"{p['symbol']} 是{KINDS.get(actual, f' {actual:g} 倍 ETF，暂不支持')}" +
                             ("，请改一下类型" if actual in KINDS else ""))
    known = fund and fund["stock"]
    if known and p["stock"] and p["stock"] != known:
        raise ValueError(f"{p['symbol']} 跟踪的是 {known}")
    p["stock"] = known or p["stock"] or p["symbol"]      # an index fund is judged on its own chart


def plausible(p, stock):
    """Catch a swapped row or a fund price typed as the stock's stop, for a newly added position."""
    if p["stock"] == p["symbol"] and p["stop"] >= p["entry"]:
        raise ValueError(f"{p['symbol']} 的止损价应低于买入价，请检查是不是填反了")
    if stock:
        if not .5 <= p["stop"]/stock["regular"] <= 1.3:
            raise ValueError(f"止损价请填 {p['stock']} 的价格（现在 {stock['regular']:,.2f}）" +
                             (f"，不是 {p['symbol']} 的价格" if p["stock"] != p["symbol"] else ""))
        if stock["bars"] and p["day"] < stock["bars"][0][0]:
            raise ValueError(f"{p['symbol']} 的买入日期太早，请检查年份")


def upcoming(clock):
    """The session a new order belongs to: today's while it is open, otherwise the next one."""
    return clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))


def finished(clock):
    """The newest session that has closed."""
    return strategy.previous(clock["day"]) if clock["open"] else clock["day"]


def sessions(first, last):
    """Trading days from first to last, both included."""
    day, count = date.fromisoformat(first), 0
    while str(day) <= last:
        count += 1
        day = today.after(day)
    return count


def last_session(first):
    day = date.fromisoformat(first)
    for _ in range(sprint.SESSIONS-1):
        day = today.after(day)
    return str(day)


def close_on(quote, day):
    """The confirmed close of one session, or None."""
    bars = (quote["bars"] if quote["final"] else quote["bars"][:-1]) if quote else []
    return next((b[2] for b in reversed(bars) if b[0] == day), None)


def noted(quote):
    """A dated close to recognise a later split by."""
    bars = (quote["bars"] if quote["final"] else quote["bars"][:-1]) if quote else []
    return [bars[-1][0], bars[-1][2]] if bars else None


def rescaled(quote, note):
    past = quote and note and next((b[2] for b in quote["bars"] if b[0] == note[0]), None)
    return bool(past) and abs(past/note[1]-1) > .02


def restore(data):
    """Everything view() relies on, so that a damaged file is refused at start-up and not on every page."""
    for key in ("first", "start", "equity"):
        number(data[key], key, .01, 1e9)
    number(data["leverage"], "leverage", 1, sprint.LEVERAGE)
    for key in ("rounds", "revision", "updated"):
        if isinstance(data[key], bool) or not isinstance(data[key], int):
            raise ValueError(key)
    sessions(data["began"], data["began"])
    checked = positions(data["positions"], "9999-12-31")
    for p, extra in zip(checked, data["positions"]):
        p.update(stock=market.symbols([extra["stock"]])[0], since=str(date.fromisoformat(extra["since"])),
                 due=extra["due"] and str(date.fromisoformat(extra["due"])),
                 mark=extra["mark"] if extra["mark"] is None else number(extra["mark"], "mark", .0001, 1e7),
                 seen=dict(extra["seen"]))
    if data["reached"] is not None:
        date.fromisoformat(data["reached"])
    return dict(data, positions=checked, traded=bool(data["traded"]), log=list(data["log"]),
                orders=data["orders"] and dict(data["orders"]), earlier=data["earlier"] and dict(data["earlier"]))


class Plan:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data, self.warning = None, ""
        if path.exists():
            try:
                self.data = restore(json.loads(path.read_bytes()))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                logging.exception("Could not read the local plan")
                self.warning = "本轮计划读取失败，请重新填写。原文件已改名保留。"
                try:
                    path.replace(path.with_suffix(".bad.json"))
                except OSError:
                    logging.exception("Could not keep the damaged plan")

    def write(self, data):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.replace(self.path)
        self.data = data

    def update(self, payload, quote, clock, now):
        """Save one consistent snapshot of the account. `begin` closes the round and opens another."""
        if not isinstance(payload, dict):
            raise ValueError("格式不正确")
        target = upcoming(clock)
        equity = number(payload.get("equity"), "账户净值", 1, 1e9)
        leverage = number(payload.get("leverage", sprint.LEVERAGE), "总倍数", 1, sprint.LEVERAGE)
        held = positions(payload.get("positions", []), target)
        with self.lock:
            old = self.data
            if old and payload.get("revision") != old["revision"]:
                raise Conflict("另一个窗口刚改过。请关闭这个窗口，重新打开再填。")
            before = {(p["symbol"], p["day"]): p for p in old["positions"]} if old else {}
            for p in held:
                q = quote(p["symbol"])
                same = before.get((p["symbol"], p["day"]))
                identify(p, q)
                stock = quote(p["stock"])
                if not same:
                    plausible(p, stock)
                since = same["since"] if same else p["day"]
                if same and same["stop"] != p["stop"]:       # a moved stop only counts from the next session
                    since = str(today.after(date.fromisoformat(clock["day"])))
                p.update(since=since, due=same["due"] if same else None, mark=q["price"] if q and not q["late"] else None,
                         seen={s: note for s, note in ((p["symbol"], noted(q)), (p["stock"], noted(stock))) if note})
            added = any((p["symbol"], p["day"]) not in before for p in held) or payload.get("closed") is True
            data = copy.deepcopy(old) if old else dict(rounds=1, revision=0, traded=False, reached=None,
                                                       log=[], orders=None, earlier=None)
            if payload.get("undo") is True:
                data["reached"] = None
            if not old or payload.get("begin"):
                if old:
                    ended = data["reached"] or sprint.state(old["start"], equity, sessions(old["began"], target),
                                                            old["rounds"], old["first"]) in ("goal", "quit")
                    data["log"] = [*old["log"], dict(began=old["began"], ended=clock["day"], start=old["start"], end=equity)][-20:]
                    # A finished series, or one that never traded, starts counting afresh.
                    if ended or (old["rounds"] == 1 and not old["traded"]):
                        data["rounds"], old = 1, None
                    else:
                        data["rounds"] += bool(old["traded"])
                if not old:
                    data["first"] = equity
                data.update(start=equity, began=target, traded=False, reached=None, orders=None)
            elif payload.get("start") is not None:
                data["start"] = number(payload["start"], "本轮起点", 1, 1e9)
                if data["rounds"] == 1:
                    data["first"] = data["start"]
            data.update(equity=equity, leverage=leverage, positions=held, updated=int(now),
                        traded=data["traded"] or added, revision=data["revision"]+1)
            self.write(data)
            self.warning = ""

    def follow(self, p, quote, clock, now, updated):
        """One position: its share of the closing and the live equity, and what to do with it."""
        q, s = quote(p["symbol"]), quote(p["stock"])
        done = finished(clock)
        if p["mark"] is None and q and not q["late"] and now-updated <= 900:
            p["mark"] = q["price"]          # the first quote after saving a symbol that had none yet
        base = close_on(q, done) if p["day"] <= done else p["entry"]
        problem = ("split" if any(rescaled(x, p["seen"].get(k)) for x, k in ((q, p["symbol"]), (s, p["stock"]))) else
                   "quote" if not q or not s else "mark" if p["mark"] is None else "close" if base is None else None)
        item = {k: p[k] for k in ("symbol", "stock", "multiple", "shares", "entry", "stop", "day")}
        item.update(problem=problem, price=q and round(q["price"], 4), late=bool(q and q["late"] or s and s["late"]),
                    gain=q and round(100*(q["price"]/p["entry"]-1), 2), action=None, line=None, touched=False)
        if s and problem != "split":
            bars = [b for b in s["bars"] if b[3] is not None]
            closed = bars if s["final"] else bars[:-1]
            action = sprint.advice(p["day"], p["stop"], bars, s["final"], s["regular"] if s["day"] >= p["day"] else None, p["since"])
            if action == "sell" and not p["due"]:
                p["due"] = closed[-1][0]        # sold at the next open, whatever that session's close does
            decided = next((b for b in closed if b[0] == p["due"]), closed[-1] if closed else None)
            item.update(action="sell" if action == "hold" and p["due"] else action, due=p["due"],
                        line=decided and round(decided[3], 2), lineDay=decided and decided[0],
                        touched=any(b[0] == p["day"] and b[1] <= p["stop"] for b in closed))
        worth = p["shares"]*(base or (q["price"] if q else p["entry"]))*p["multiple"]
        return item, worth, *((p["shares"]*(base-p["mark"]), p["shares"]*(q["price"]-p["mark"])) if not problem else (0, 0))

    @staticmethod
    def filled(data, plan, review, clock):
        """Orders of the session that just ended which could have filled, until the account is saved again."""
        past, day = data["earlier"], clock["day"]
        if not past or past["target"] != day or data["updated"] >= clock["close"]:
            return []
        source = next((x for x in (review, plan) if x and x["target"] == day), None)
        states = {s: c["state"] for s, c in source["candidates"].items()} if source else {}
        recorded = {(p["stock"], p["day"]) for p in data["positions"]}
        return [dict({k: o[k] for k in ("symbol", "trigger", "floor", "shares")}, day=day, state=states[o["symbol"]])
                for o in past["items"] if states.get(o["symbol"]) in ("hit", "both") and (o["symbol"], day) not in recorded]

    def view(self, quote, observation, clock, now):
        """Everything the page shows. observation is the screen's latest next-session result."""
        plan, review = ((observation or {}).get(k) for k in ("plan", "review"))
        target, done = upcoming(clock), finished(clock)
        fresh = bool(plan and plan["target"] == target)
        result = dict(state="setup", target=target, open=clock["open"], warning=self.warning, positions=[], orders=[],
                      scan=dict(count=plan["count"], minimum=plan["minimum"]) if fresh else None,
                      rules=dict(slots=sprint.SLOTS, leverage=sprint.LEVERAGE, goal=sprint.GOAL, pause=sprint.PAUSE,
                                 rounds=sprint.ROUNDS, ruin=sprint.RUIN, sessions=sprint.SESSIONS, chase=sprint.CHASE))
        with self.lock:
            if not self.data:
                return result
            data = copy.deepcopy(self.data)
            closing = live = data["equity"]
            exposure, bought = {}, 0
            for p in data["positions"]:
                item, worth, settled, latest = self.follow(p, quote, clock, now, data["updated"])
                closing += settled
                live += latest
                result["positions"].append(item)
                if p["day"] < target:        # one bought in this session fills an order that is already listed
                    exposure[p["stock"]] = exposure.get(p["stock"], 0)+worth
                    bought += 1
            ready = not any(item["problem"] for item in result["positions"])
            listed = data["orders"]
            if listed and listed["target"] != target:
                data["earlier"], data["orders"], listed = listed, None, None
            result["filled"] = [] if clock["open"] else self.filled(data, plan, review, clock)
            # Something was probably bought or sold that the saved equity does not know about.
            pending = bool(result["filled"]) or any(i["action"] == "stop" or i.get("due") and i["due"] < done
                                                    for i in result["positions"])
            session = sessions(data["began"], target)
            state = sprint.state(data["start"], closing, session, data["rounds"], data["first"])
            if state == "goal" and ready and not data["reached"]:
                data["reached"] = done       # a later price, or a poor sale, does not undo the double
            state = "goal" if data["reached"] else state
            if not clock["open"] or not listed:
                if state != "open" or pending:
                    data["orders"] = None
                elif fresh and ready:
                    items, skipped = sprint.tickets(closing, exposure, [(s, c["high"], c["low"]) for s, c in plan["candidates"].items()],
                                                    data["leverage"], sprint.SLOTS-bought)
                    for order in items:
                        drop = 1-order["floor"]/order["trigger"]
                        order.update({k: round(v, 2) for k, v in order.items() if isinstance(v, float)},
                                     lossShare=round(100*order["loss"]/closing, 1),
                                     fund=dict(cost=round(order["cost"]/2, 2), loss=round(200*drop, 1)))
                    data["orders"] = dict(target=target, items=items, skipped=skipped)
            if data != self.data:
                self.write(data)
        recorded = {(p["stock"], p["day"]) for p in data["positions"]}
        listed = data["orders"]
        if listed:
            for order in listed["items"]:
                status = plan["candidates"].get(order["symbol"], {}).get("state") if fresh and clock["open"] else None
                result["orders"].append(dict(order, status="recorded" if (order["symbol"], target) in recorded else status))
            result["skipped"] = listed["skipped"]
        reason = "rounds" if data["rounds"] > sprint.ROUNDS else "loss"
        result.update(state=state, ready=ready, pending=pending, reason=reason if state == "quit" else None, revision=data["revision"],
                      updated=data["updated"], leverage=data["leverage"], entered=data["equity"], reached=data["reached"],
                      closed=done, closing=round(closing, 2), live=round(live, 2), start=data["start"], first=data["first"],
                      change=round(100*(closing/data["start"]-1), 2), goalAt=round(data["start"]*(1+sprint.GOAL), 2),
                      pauseAt=round(data["start"]*(1-sprint.PAUSE), 2), quitAt=round(data["first"]*(1-sprint.RUIN), 2),
                      round=data["rounds"], traded=data["traded"], began=data["began"], ends=last_session(data["began"]),
                      session=session, log=data["log"][-4:])
        return result
