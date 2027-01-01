"""One new purchase an evening: the candidate that leads in share won and mean result. Raw signals and exits stay intact.

The owner asked for only the one with the highest win rate and the highest return. Often these are two different ones, and
then nothing at all was named. So both places are added up, and with equal sums the higher mean result decides. Each
candidate is compared with its results in the same kind of market, QQQ over its 200-day average or not. Of several large
stocks only one competes: those over their own 200-day average first, and among them the most traded.
"""
import json
from pathlib import Path

MIN_TRADES = 20
PAUSED = {"LABU"}         # by the owner, until told otherwise. Its breakout stays on the page
HISTORY = json.loads((Path(__file__).resolve().parents[1] / "pick-history.json").read_bytes())


def choose(board, history=HISTORY):
    b = board.get("breakout") or {}
    day = b.get("day")
    dips = board.get("dips") or {}
    large = board.get("large") or []
    orders = b.get("rows") or []
    result = dict(day=day, key=None, reason="pending", rows=[], minimum=MIN_TRADES,
                  first=history["first"], last=history["last"])
    if (not day or history["last"] >= day or not orders or not large or not dips.get("rows")
            or {s["fund"] for s in dips.get("inverses", [])} != {"SOXS", "SQQQ"}
            or any(r.get("state") == "loading" for r in orders)
            or any(r.get("next") != day for r in [*large, *dips["rows"]])):
        return result

    idle = dips.get("idle")
    market = "calm" if idle and idle.get("hold") else "weak"
    table = history.get("markets", {}).get(market) or history["stats"]
    result["market"] = market

    def add(kind, symbol, stats=None):
        key = kind + "|" + symbol
        stats = table.get(stats or key, {})
        result["rows"].append(dict(stats, key=key, symbol=symbol, kind=kind,
                                   eligible=stats.get("n", 0) >= MIN_TRADES and stats.get("mean", 0) > 0))

    # Keep the comparison set fixed after a trigger. A late/missed winner
    # cannot turn a different candidate into a second order.
    for row in orders:
        if row.get("step") and row["fund"] not in PAUSED:
            add("breakout", row["fund"])
    for row in dips["rows"]:
        if row["action"] == "buy":
            add("bounce", row["fund"])
    for short in dips.get("inverses", []):
        if short.get("next") != day:
            return dict(result, rows=[])
        if short.get("action") == "buy":
            add("short", short["fund"])
        if short.get("failed"):
            add("failure", short["fund"])
    stocks = sorted((r for r in large if r["action"] == "buy"), key=lambda r: (not r.get("above"), r.get("rank", 0)))
    for row in stocks[:1]:
        add("large", row["symbol"], "large|*" if "large|*" in table else None)
    result["others"] = [r["symbol"] for r in stocks[1:]]

    rows = [r for r in result["rows"] if r["eligible"]]
    result["inverseStats"] = {k:v for k, v in history["stats"].items() if k.startswith(("failure|", "short|"))}
    if not rows:
        few = any(r.get("n", 0) < MIN_TRADES for r in result["rows"])
        return dict(result, reason="sample" if few else "negative" if result["rows"] else "none")
    rate = lambda r: r["wins"]/r["n"]
    for r in rows:
        r["bestRate"] = rate(r) == max(map(rate, rows))
        r["bestNet"] = r["mean"] == max(x["mean"] for x in rows)
        r["places"] = sum(rate(x) > rate(r) for x in rows)+sum(x["mean"] > r["mean"] for x in rows)+2
    rows.sort(key=lambda r: (r["places"], -r["mean"], r["key"]))
    result["second"] = rows[1]["key"] if len(rows) > 1 else None
    if (b.get("busy") or {}).get("round") or (board.get("double") or {}).get("trade"):
        return dict(result, reason="busy")
    winner = rows[0]
    if winner["kind"] == "breakout":
        entry = next(r for r in orders if r["fund"] == winner["symbol"])
        if entry.get("state") == "hit" or entry.get("hit"):
            return dict(result, reason="hit")
        if entry.get("late") or b.get("warning"):
            return dict(result, reason="late")
    elif b.get("open"):
        return dict(result, reason="passed")
    return dict(result, key=winner["key"], reason="selected")
