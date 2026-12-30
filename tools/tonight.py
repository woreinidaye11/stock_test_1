"""One line for the phone: what the rules say about the coming US session, in Adelaide time. Reads the local dashboard only.

python tools/tonight.py            the plan, any time before the opening
python tools/tonight.py --open     the exact trigger of the order, or nothing when there is none. Started in the evening
                                   it waits for the opening and prints as soon as the price is there.

The followed rules are the dip purchases of SOXL and TQQQ and the breakout of SOXL. LABU is left out: since 2024 it added
almost nothing and made the deepest fall deeper. CIBR, cybersecurity, is watched as well and only named on the evenings when
the dip rule buys, keeps or sells it: of the ways tested there only that rule held up (docs/bounce.md). The account and the size stay on this computer in .kantu-local/push.json,
for example {"account": 10000, "size": "weak"}. Nothing is sent from here.
"""
import argparse
import json
import math
import sys
import time
from datetime import date
from pathlib import Path

import bounce
import breakout
import claude_alerts
import today
from quiet_hours import adelaide

SETTINGS = Path(__file__).resolve().parents[1]/".kantu-local"/"push.json"
# Parts of the account for a dip and for a breakout, the same while QQQ is under its 200-day average. As SIZES in live.js.
SIZES = {"calm": (.25, .25, .25, .25), "weak": (.25, .25, .5, .5), "1": (.5, .25, .5, .25), "cash": (.5, .5, .5, .5)}
FUND = "SOXL"
WATCHED = "CIBR"
MOST = 200          # characters a phone shows
DOWN = "看板没有连上，今晚的价位算不出来。请在电脑上打开看图五步。"


def when(stamp):
    t = adelaide(stamp)
    return f"周{'一二三四五六日'[t.weekday()]} {t.hour}:{t.minute:02d}"


def order(settings, part, price):
    """How much of the account, and how many shares when the account is known."""
    count = math.floor(settings["account"]*part/price) if settings.get("account") and price else 0
    return f"{part:.0%}"+(f"约{count}股" if count else "")


def level(row):
    """The level of the plain fund in the price of its 3x fund."""
    return row["price"]*(1+3*(row["buyAt"]/row["close"]-1)) if row.get("price") and row.get("buyAt") else None


def read(settings):
    size = SIZES.get(settings.get("size"), SIZES["weak"])

    def parts(board):
        idle = (board.get("dips") or {}).get("idle")
        weak = bool(idle) and not idle["hold"]
        return size[2 if weak else 0], size[3 if weak else 1]
    return parts


def watched(board):
    """The dip rule for the watched fund after its last full session, from the bars of the watchlist. None without them."""
    detail = board.get("detail") or {}
    if detail.get("symbol") != WATCHED:
        return None
    rows = detail["daily"][:-1] if board["clock"]["open"] else detail["daily"]
    return dict(bounce.state([r[0] for r in rows], [r[4] for r in rows]), next=str(today.after(date.fromisoformat(rows[-1][0]))))


def plan(board, settings, now):
    b, dips = board.get("breakout"), (board.get("dips") or {}).get("rows", [])
    if not b:
        return DOWN
    if b["start"]-now > 20*3600:
        return f"今晚美股休市，不用看盘。下一场{when(b['start'])}开盘。"
    dip, part = read(settings)(board)
    first, later, waiting = [], [], []
    row = next((r for r in b["rows"] if r["fund"] == FUND), None)
    held = (row or {}).get("held")
    if held and held.get("hit") and "net" not in held:
        first.append(f"昨晚的{FUND}买到了就开盘卖")
    for r in dips:
        if r["next"] != b["day"]:
            waiting.append(f"{r['fund']}抄底价还没更新")
        elif r["action"] == "sell":
            first.append(f"抄底的{r['fund']}开盘卖")
        elif r["action"] == "buy":
            first.append(f"开盘买{r['fund']} {order(settings, dip, r.get('price'))}，{r['index']}跌到恐慌价了")
        elif r["action"] == "hold":
            later.append(f"抄底的{r['fund']}继续拿")
        elif level(r):
            waiting.append(f"{r['fund']}约{level(r):.1f}({r['index']}收≤{r['buyAt']:.2f})")
    w = board.get("watched")
    if w and w["next"] == b["day"]:
        if w["action"] == "buy" and not any(r["action"] == "buy" for r in dips):         # the 3x funds earn more on the same money
            first.append(f"开盘买{WATCHED} {order(settings, dip, w['close'])}，网络安全急跌到位了")
        elif w["action"] == "sell":
            first.append(f"{WATCHED}买了的话开盘卖")
        elif w["action"] == "hold":
            later.append(f"{WATCHED}买了的话继续拿")
    if row and row.get("step"):
        risky = (board.get("guards") or {}).get(f"breakout|{FUND}|long|", {}).get("why")
        later.append(f"{FUND}涨到开盘价+{row['step']:.2f}才买，{order(settings, part, row['close']+row['step'])}，{when(b['next'])}开盘卖"+("(有风险提示)" if risky else ""))
    elif row and row["state"] == "loading":
        later.append(f"{FUND}的触发价还没算出来")
    else:
        later.append(f"{FUND}昨天没跌，不挂突破单")
    text = f"{when(b['start'])}开盘："+"；".join(first+later)+"。"
    levels = [w for w in waiting if "≤" in w]
    if levels:
        more = "抄底等"+"或".join(levels)+"。"
        text += more if len(text+more) <= MOST else ""
    return (text+"".join(w+"。" for w in waiting if "≤" not in w))[:MOST]


def opening(board, settings, now):
    """The order with its price, once the opening is known. An empty line when there is nothing to do."""
    b = board.get("breakout")
    row = next((r for r in (b or {}).get("rows", []) if r["fund"] == FUND), None)
    if not row or not row.get("step") or now < b["start"]:
        return ""
    detail = board.get("detail") or {}
    if not row.get("level") and detail.get("symbol") == FUND and detail.get("day") == b["day"]:
        first = detail["daily"][-1][1]          # the watchlist has its own reading when the rule could not get one
        row = dict(row, opening=first, level=breakout.level(first, row["step"]))
    if not row.get("level"):
        return f"{FUND}的开盘价还没读到。触发价=开盘价+{row['step']:.2f}，自己加一下，挂买入STP，当天有效。"
    if row["state"] == "hit":
        return f"{FUND}已经碰到触发价{row['level']:.2f}。挂了单的去看成交，没挂就别追。"
    _, part = read(settings)(board)
    return f"{FUND}开{row['opening']:.2f}，触发价{row['level']:.2f}：挂买入STP，{order(settings, part, row['level'])}，当天有效，挂好可以睡。先看可用资金。{when(b['next'])}开盘卖。"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--open", action="store_true", help="the exact order after the opening")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    text, until, slept = DOWN, time.time()+(150 if args.open else 20), False
    while True:
        try:
            board = claude_alerts.get_board(FUND)
            if not args.open:
                board["watched"] = watched(claude_alerts.get_board(WATCHED))
            ahead = board["breakout"]["start"]-time.time() if args.open and board.get("breakout") else 0
            if 0 < ahead < 8*3600 and not slept:
                time.sleep(ahead+40)
                until, slept = time.time()+600, True
                continue
            text = (opening if args.open else plan)(board, settings, time.time())
            if "还没" not in text:
                break
        except (OSError, ValueError, KeyError):
            pass
        if time.time() > until:
            break
        time.sleep(5)
    if text:
        print(text)


if __name__ == "__main__":
    main()
