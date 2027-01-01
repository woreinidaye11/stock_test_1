"""What the owner has to do, first in one sentence for the phone and then step by step. Reads the board, sends nothing.

Every message is dict(text, detail, act). text starts with the thing to do, or says that there is nothing to do. detail is
what stands behind it when the push is opened: steps with time, price and shares, when to sell, why this one, the risk.
"""
import math

import breakout
import picks
import strength
import tonight
from quiet_hours import adelaide

NAMES = {"SOXL": "半导体 3 倍", "TQQQ": "纳指 3 倍", "SQQQ": "做空纳指 3 倍", "SOXS": "做空半导体 3 倍", "LABU": "生物科技 3 倍"}
RULES = {"breakout": "突破单", "bounce": "急跌反弹", "large": "大公司急跌", "short": "弱市急涨后做空", "failure": "反弹失败"}
# Worst openings against the close before, one night in a hundred and the worst of all, 2018 to 2026. tools/gap_study.py
GAPS = {"SOXL": (-.125, -.309), "TQQQ": (-.078, -.288), "SQQQ": (-.070, -.228), "large": (-.062, -.312)}
MARKET = {"weak": "弱市", "calm": "大盘强的时候"}
ORDER = "IBKR：选 {s} → 买入 → 订单类型选 STP（止损）→ 停止价 {p:.2f} → 数量 {n} → 有效期 DAY → 提交"


def clock(stamp):
    return adelaide(stamp).strftime("%H:%M").lstrip("0") if adelaide(stamp).hour else adelaide(stamp).strftime("0:%M")


def day_name(stamp):
    t = adelaide(stamp)
    return f"周{'一二三四五六日'[t.weekday()]} {t.month}/{t.day}"


def eastern(stamp, board):
    start = board["breakout"]["start"]
    hour, minute = divmod(570+int(stamp-start)//60, 60)
    return f"{hour:02}:{minute:02} ET"


def short(size):
    """The number of shares for the first line: 94 股(50%)."""
    return size.split("，")[0].replace("（", "(")+(")" if "（" in size else "")


def money(settings, part, price):
    """Shares and dollars of one purchase. Without an account only the part of it."""
    account = settings.get("account") or 0
    count = math.floor(account*part/price) if account and price else 0
    return count, (f"{count} 股（{100*part:g}%，约 ${count*price:,.0f}）" if count else f"账户的 {100*part:g}%")


def pick(board, settings, key=None):
    """The one purchase of this session with everything an order needs, or None."""
    chosen = board.get("cashPick") or {}
    key = key or chosen.get("key")
    if not key:
        return None
    kind, symbol = key.split("|")
    dip, part = tonight.read(settings)(board)
    row = next((r for r in chosen.get("rows", []) if r["key"] == key), {})
    found = dict(key=key, kind=kind, symbol=symbol, odds=row if row.get("n") else None, market=chosen.get("market"))
    if kind == "breakout":
        order = next((r for r in board["breakout"]["rows"] if r["fund"] == symbol), None)
        if not order or not order.get("step"):
            return None
        found.update(part=part/2 if order.get("half") else part, step=order["step"], level=order.get("level"), opening=order.get("opening"),
                     state=order["state"], hit=order.get("hit"), paid=order.get("paid"), price=order.get("level") or order["close"]+order["step"])
    elif kind == "bounce":
        order = next((r for r in board["dips"]["rows"] if r["fund"] == symbol), {})
        found.update(part=dip, price=order.get("price"), index=order.get("index"), over=order.get("sellAbove"))
    elif kind == "large":
        order = next((r for r in board.get("large") or [] if r["symbol"] == symbol), {})
        found.update(part=.25, price=order.get("price"), over=order.get("sellAbove"))
    else:
        order = next((r for r in board["dips"].get("inverses", []) if r["fund"] == symbol), {})
        found.update(part=tonight.SHORT, price=order.get("price"), index=order.get("index"), under=order.get("sellBelow"))
    found["shares"], found["size"] = money(settings, found["part"], found["price"])
    return found


def leave(p, board):
    """When and how the pick is sold, in one sentence."""
    half = picks.runs(p["kind"], p.get("market")) and p.get("shares") != 1
    if p["kind"] in ("breakout", "failure"):
        return f"{tonight.when(board['breakout']['next'])} 开盘卖，"+("亏就全卖，赚就先卖一半、剩一半移动止盈" if half else "赚亏都卖")
    who = p.get("index") or p["symbol"]
    if p["kind"] == "short":
        return f"{who} 收盘跌回 5 日线下方，再下一个开盘卖，最多拿 10 个交易日"
    return f"{who} 收盘站上 5 日线{f'（现在约 {p['over']:.2f}）' if p.get('over') else ''}，再下一个开盘卖"+("：亏就全卖，赚就先卖一半、剩一半移动止盈" if half else "")+"，最多拿 10 个交易日"+("，中途跌 20% 先卖" if p["kind"] == "large" else "")


def soon(p, board):
    """The sale of a breakout in the few words a phone has room for."""
    return f"{tonight.when(board['breakout']['next'])}开盘卖"+("，赚就先卖一半" if picks.runs(p["kind"], p.get("market")) and p.get("shares") != 1 else "")


RUNNER = ("**移动止盈怎么做**　到该卖的开盘，赚钱就先卖一半。剩下一半挂卖出止损单 STP，有效期 GTC，停止价先填买入价，除非开盘直接跳空低开，这一半不会亏。"
          "以后每创新高，停止价跟着提到最高价下面 12%，只升不降，要改的时候会提醒你。碰到就自动卖，最多再拿 60 个交易日。")


def amount(count):
    return f" {count} 股" if count else "一半"


def sale(i):
    """What is sold of a pick at this opening: a few words, and the whole step."""
    first, rest = picks.halves(i.get("shares"))
    every, paid = f" {i['shares']} 股" if i.get("shares") else "", f"{i['paid']:.2f}"
    stop = lambda price: f"剩下{amount(rest)}挂卖出止损单 STP，停止价 {price}，有效期 GTC"
    if i.get("half"):
        if i.get("endOn") and i.get("halfOn") != i["endOn"]:
            return f"卖掉 {i['symbol']} 剩下的{amount(rest)}", f"卖掉 {i['symbol']} 剩下的{amount(rest)}，市价单 MKT，先撤掉它的止损单。拿满 60 个交易日了。"
        guard = f"{max(i['paid'], i['half']*(1-picks.TRAIL)):.2f}"
        return f"卖 {i['symbol']}{amount(first)}，剩{amount(rest)}挂止损 {guard}", f"卖 {i['symbol']}{amount(first)}，市价单 MKT。{stop(guard)}。"
    if i["state"] == "closed" or not i.get("run") or i.get("shares") == 1:
        return f"卖 {i['symbol']}{every}", f"卖掉 {i['symbol']}{every}，市价单 MKT，全部。"
    return (f"卖 {i['symbol']}：高于 {paid} 先卖{amount(first)}，剩下挂止损 {paid}；低于就全卖",
            f"看 {i['symbol']} 的开盘价。高于你的买入价（提醒价 {paid}）：卖{amount(first)}，市价单 MKT，{stop(paid)}。低于买入价：{every.strip() or '全部'}卖掉。")


def raised(held):
    """Runners whose stop has to be moved after the last close."""
    return [i for i in held if i["state"] == "half" and i.get("raisedOn") and i["raisedOn"] == i.get("lastClose")]


def odds(p):
    o = p.get("odds")
    return f"{MARKET.get(p.get('market'), '')}这样做过 {o['n']} 次，{100*o['wins']/o['n']:.0f}% 赚钱，平均 {100*o['mean']:+.1f}%，最差 {100*o['worst']:.0f}%" if o else ""


def waiting(board):
    """Prices the other rules wait for, nearest first."""
    found = []
    for r in (board.get("dips") or {}).get("rows", []):
        if r["action"] == "wait" and r.get("buyAt"):
            found.append((r["buyAt"]/r["close"]-1, f"{r['index']} 收在 {r['buyAt']:.2f} 或更低（上次收 {r['close']:.2f}）→ 下一场开盘买 {r['fund']}"))
    for r in board.get("large") or []:
        if r["action"] == "wait" and r.get("buyAt") and r["buyAt"] >= .96*r["price"]:
            found.append((r["buyAt"]/r["price"]-1, f"{r['symbol']} 收在 {r['buyAt']:.2f} 或更低（上次 {r['price']:.2f}）→ 下一场开盘买"))
    return [text for _, text in sorted(found, reverse=True)][:5]


def stress(items, settings):
    """What one bad opening does to everything that may be held tonight, and how much of it is the same industry."""
    if not items:
        return ""
    part = lambda i: i["part"]*(picks.kept(i) if i.get("state") == "half" else 1)
    chips = sum(part(i)*(3 if i["symbol"] in ("SOXL", "TQQQ") else 1) for i in items if i["symbol"] not in ("SQQQ", "SOXS", "LABU"))
    usual, worst = (sum(part(i)*GAPS.get(i["symbol"], GAPS["large"])[n] for i in items) for n in (0, 1))
    account = settings.get("account") or 0
    cash = lambda x: f"（约 ${-x*account:,.0f}）" if account else ""
    text = f"隔夜跳空：一百晚里最差的一晚，账户约 {100*usual:.1f}%{cash(usual)}；历史最差的一晚 {100*worst:.0f}%{cash(worst)}。止损单挡不住跳空。"
    if len(items) > 1 and chips:
        text += f"这几只都跟科技和芯片走，合起来相当于 {chips:.2f} 倍账户压在同一个方向，别再加同类的。"
    return text


def evening(board, settings, due=(), held=()):
    """Some hours before the opening."""
    b, p = board["breakout"], pick(board, settings)
    start, head, steps = b["start"], [], []
    for i in raised(held):
        rest = amount(picks.halves(i.get("shares"))[1])
        head.append(f"{i['symbol']} 剩下{rest}的止损改到 {i['guard']:.2f}")
        steps.append(f"**现在就能改**　{i['symbol']} 剩下{rest}的止损单，停止价改到 {i['guard']:.2f}（最高价下面 12%）。改过或没买过就跳过。")
    for i in due:
        brief, step = sale(i)
        head.append(f"{clock(start)} 开盘{brief}")
        steps.append(f"**{clock(start)} 开盘**　{step}（{i['day'][5:].replace('-', '/')} 提醒你买的那笔，没买过就跳过。）")
    if p and p["kind"] == "breakout":
        head.append(f"{clock(start+60)} 挂 {p['symbol']} 买入STP，触发价=开盘价+{p['step']:.2f}，{short(p['size'])}，碰到才买，{soon(p, board)}")
        steps += [f"**{clock(start+60)}**　挂 {p['symbol']}（{NAMES.get(p['symbol'], '')}）买入止损单 STP，{p['size']}，当天有效 DAY。触发价 = 开盘价 + {p['step']:.2f}，准确的价开盘后马上再发一条。",
                  f"**挂好就能睡**　没碰到自动作废，不花钱。碰到就买到了，{leave(p, board)}。"]
    elif p:
        head.append(f"{clock(start)} 开盘买 {p['symbol']} {short(p['size'])}")
        steps += [f"**{clock(start)} 开盘**　买 {p['symbol']}{f'（{NAMES[p['symbol']]}）' if p['symbol'] in NAMES else ''}，{p['size']}。市价单 MKT，也可以提前挂 MKT + OPG。",
                  f"**什么时候卖**　{leave(p, board)}。到时候会提醒你。"]
    wait = waiting(board)
    if head:
        text = "今晚要做："+"；".join(head)+"。"
    else:
        near = f"在等：{wait[0]}。" if wait else ""
        text = f"今晚不用操作，没有新单。{near}"
    lines = [f"**要做的 · {day_name(start)}**" if steps else f"**不用操作 · {day_name(start)}**", ""]
    lines += [f"{n}. {s}" for n, s in enumerate(steps, 1)]
    if p:
        if picks.runs(p["kind"], p.get("market")) and p.get("shares") != 1:
            lines += ["", RUNNER]
        lines += ["", f"**为什么是它**　{RULES[p['kind']]}：{odds(p)}。今晚的候选里胜率和平均收益合起来排第一。"]
        second = pick(board, settings, (board.get("cashPick") or {}).get("second"))
        if second:
            lines.append(f"**第二名**　{second['symbol']}（{RULES[second['kind']]}，{odds(second)}）。不用一起做，第一名不想做再换它。")
    kept = [i for i in held if i not in due]
    if kept:
        lines += ["", "**还拿着的**　"+"；".join(f"{i['symbol']}，{i['paid']:.2f} 买的"+(f"，剩{amount(picks.halves(i.get('shares'))[1])}，止损应该挂在 {i['guard']:.2f}" if i["state"] == "half"
                  else f"，跌到 {i['stop']:.2f} 先卖" if i.get("stop") else "") for i in kept)+"。"+("" if raised(kept) else "今晚不用动。")]
    if wait:
        lines += ["", "**在等的价**", *[f"- {w}" for w in wait]]
    risk = stress([*kept, *([p] if p else [])], settings)
    if risk:
        lines += ["", f"**风险**　{risk}"]
    return dict(text=text, detail="\n".join(lines), act=bool(head))


def opening(board, settings):
    """The order itself, as soon as the opening price is there. None when there is nothing to place."""
    b, p = board["breakout"], pick(board, settings)
    if not p:
        return None
    if p["kind"] != "breakout":
        return dict(text=f"现在做：买 {p['symbol']} {p['size']}，市价单。{leave(p, board)}。",
                    detail=f"**现在买 {p['symbol']}**\n\n1. IBKR：选 {p['symbol']} → 买入 → 订单类型 MKT（市价）→ 数量 {p['shares'] or '按 '+p['size']} → 提交。\n"
                           f"2. {leave(p, board)}。到时候会提醒你。\n3. 先看可用资金够不够。开盘 15 分钟内买都行，再晚就别追。\n\n{odds(p)}。", act=True)
    if not p.get("level"):
        return None
    if p["state"] == "hit":
        return trigger(board, settings)
    return dict(text=f"现在做：挂 {p['symbol']} 买入STP {p['level']:.2f}，{short(p['size'])}，当天有效。挂好就能睡，{soon(p, board)}。",
                detail=f"**现在挂 {p['symbol']} 突破单**\n\n1. {ORDER.format(s=p['symbol'], p=p['level'], n=p['shares'] or '按 '+p['size'])}。\n"
                       f"2. 开盘价 {p['opening']:.2f}，触发价 {p['level']:.2f}。涨到这个价才会自动买，没碰到收盘自动作废。\n"
                       f"3. 买到的，{leave(p, board)}。\n4. 先看可用资金，要够 {p['size']}。\n\n{odds(p)}。", act=True)


def at_open(order, due):
    """What is sold at the opening goes before what is bought."""
    if not due:
        return order
    sold = "；".join(sale(i)[0] for i in due)
    lines = ["**现在卖**", "", *[f"- {sale(i)[1]}" for i in due], "", "IBKR：持仓里点它 → 卖出 → 订单类型 MKT（市价）→ 填数量 → 提交。没买过就跳过。"]
    if any(i.get("half") and i.get("endOn") is None for i in due):
        lines += ["", RUNNER]
    if not order:
        return dict(text=f"现在做：{sold}。没买过就跳过。今晚没有新单。"[:200], detail="\n".join(lines+["", "今晚没有新单。"]), act=True)
    return dict(text=order["text"].replace("现在做：", f"现在做：先{sold}；再", 1)[:200], detail="\n".join(lines)+"\n\n"+order["detail"], act=True)


def trigger(board, settings):
    """The price of the order was reached."""
    b, p = board["breakout"], pick(board, settings)
    if not p or p["kind"] != "breakout" or p["state"] != "hit":
        return None
    limit = p["paid"]*1.006
    return dict(text=f"{p['symbol']} {eastern(p['hit'], board)} 碰到 {p['paid']:.2f}。挂了单的已买到，现在不用动，{soon(p, board)}。没挂的：15 分钟内、{limit:.2f} 以下可补，过了别追。",
                detail=f"**{p['symbol']} 突破单触发了**\n\n- 触发时间 {eastern(p['hit'], board)}（阿德莱德 {clock(p['hit'])}），价格 {p['paid']:.2f}。\n- **挂了单的**　去 IBKR 看一眼成交。不用设止损，{leave(p, board)}。\n"
                       f"- **没挂的**　15 分钟内、价格在 {limit:.2f} 以下还可以补 {p['size']}，过了就算了。\n\n{odds(p)}。", act=True)


def digest(report, board, settings, slot, held=()):
    """The hourly scan. It starts with what it means for tonight's order, movers are only there to look at."""
    at, p = eastern(slot, board), pick(board, settings)
    rows = {r["symbol"]: r for r in report.get("rows", []) if r.get("stock") and not r.get("lag") and r.get("change") is not None}
    quotes = {q["symbol"]: q["price"] for q in board.get("quotes", []) if q.get("price") and not q.get("error")}
    state = ""
    if p and p["kind"] == "breakout" and p.get("level"):
        live = next((r.get("live") for r in board["breakout"]["rows"] if r["fund"] == p["symbol"]), None) or {}
        price = live.get("price") or quotes.get(p["symbol"])
        state = f"{p['symbol']} 已触发，等{tonight.when(board['breakout']['next'])}开盘卖" if p["state"] == "hit" else \
            f"{p['symbol']} 还没到 {p['level']:.2f}"+(f"，现在 {price:.2f}，差 {100*(p['level']/price-1):.1f}%" if price else "")
    for i in held:
        price = quotes.get(i["symbol"]) or (rows.get(i["symbol"]) or {}).get("price")
        if price and not (p and p["symbol"] == i["symbol"] and p["kind"] == "breakout"):
            state += ("；" if state else "")+f"{i['symbol']} {price:.2f}，比买入{100*(price/i['paid']-1):+.1f}%"+(f"，止损 {i['guard']:.2f}" if i["state"] == "half" else "")
    moves = strength.movers(list(rows.values()))
    brief = lambda side: " ".join(f"{s} {rows[s]['change']:+.1f}%" for s in moves[side])
    text = f"{at} 不用操作。"+(state+"。" if state else "今晚没有单。")+(f"涨 {brief('up')}；" if moves["up"] else "")+(f"跌 {brief('down')}。" if moves["down"] else "")
    lines = [f"**{at}（阿德莱德 {clock(slot)}）整点扫描 · 不用操作**", "", "**今晚的单**　"+(state or "没有")+"。", ""]
    for side, name in (("up", "涨最多"), ("down", "跌最多")):
        if moves[side]:
            lines += [f"**{name}**", *[f"- {s}　{rows[s]['price']:.2f}　{rows[s]['change']:+.1f}%　{rows[s].get('sector') or ''}" for s in moves[side]], ""]
    lines.append("**要不要追**　不追，也不做空。个股一天涨 5% 以后追，36,171 次里 46% 赚钱，平均 −0.13%；反手做空平均 −0.27%。")
    return dict(text=text, detail="\n".join(lines), act=False)


def outcome(item):
    if item.get("half"):
        return f"{item['symbol']} {item['paid']:.2f} 买，{item['half']:.2f} 先卖一半，剩下的 {item['sold']:.2f} 卖，整笔 {100*item['net']:+.1f}%"
    return f"{item['symbol']} {item['paid']:.2f} 买、{item['sold']:.2f} 卖，{100*item['net']:+.1f}%"+("（跌 20% 止损）" if item.get("why") == "stop" else "")


def morning(board, settings, last, due=(), held=(), closed=()):
    """After the close: what became of the pick of the night, and what comes next."""
    day = (board.get("clock") or {}).get("day")
    done = "；".join([*(outcome(i) for i in closed), *(f"{i['symbol']} 先卖的一半 {100*(i['half']/i['paid']-1):+.1f}%，剩下的还拿着" for i in held if i["state"] == "half" and i.get("halfOn") == day)])
    if not last:
        result = "" if done else "昨晚没有单"
    elif last["state"] == "missed":
        result = f"{last['symbol']} 昨晚没触发，没有成交"
    elif last["state"] == "closed":
        result = "" if last in closed else outcome(last)
    elif last["state"] in ("open", "sell"):
        result = f"{last['symbol']} 按 {last['paid']:.2f} 买到了"
    else:
        result = f"{last['symbol']} 的结果还没读到"
    result = "；".join(x for x in (done, result) if x)
    later = evening(board, settings, due, held)
    follow = later["text"].replace("今晚要做：", f"{tonight.when(board['breakout']['start']).split()[0]}要做：").replace("今晚不用操作，没有新单。", "下一场还没有新单。")
    return dict(text=(result+"。"+follow)[:200], detail=f"**昨晚的结果**　{result}。\n\n"+later["detail"].replace("**不用操作 ·", "**还没有新单 ·", 1), act=later["act"])


def test(board, settings, held=()):
    """A real example of the message, so that the owner can see what opening a push shows."""
    sample = evening(board, settings, (), held)
    day = tonight.when(board["breakout"]["start"])
    return dict(text=f"测试，不用操作。正式提醒会这样写：{sample['text'].replace('今晚', '下一场', 1)}"[:200],
                detail="**这是一条测试，不用操作**\n\n点开推送能看到下面这样的完整说明，就说明好了。之前的提醒也都留在这里，看板「提醒记录」里还有一份。\n\n---\n\n"
                       + sample["detail"]+f"\n\n（按 {day} 那一场写的，到时会再发正式的。）", act=False)
