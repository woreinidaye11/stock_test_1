"""Limit new cash allocations to a unique joint leader. Raw signals and exits stay intact."""
import json
from pathlib import Path

MIN_TRADES = 20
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

    def add(kind, symbol):
        key = kind + "|" + symbol
        stats = history["stats"].get(key, {})
        result["rows"].append(dict(stats, key=key, symbol=symbol, kind=kind,
                                   eligible=stats.get("n", 0) >= MIN_TRADES))

    # Keep the comparison set fixed after a trigger. A late/missed winner
    # cannot turn a different candidate into a second order.
    for row in orders:
        if row.get("step"):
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
    for row in large:
        if row["action"] == "buy":
            add("large", row["symbol"])

    rows = [r for r in result["rows"] if r["eligible"]]
    result["inverseStats"] = {k:v for k, v in history["stats"].items() if k.startswith(("failure|", "short|"))}
    if not rows:
        return dict(result, reason="sample" if result["rows"] else "none")
    best_rate = max(r["wins"]/r["n"] for r in rows)
    best_net = max(r["mean"] for r in rows)
    for r in rows:
        r["bestRate"] = r["wins"]/r["n"] == best_rate
        r["bestNet"] = r["mean"] == best_net
    both = [r for r in rows if r["bestRate"] and r["bestNet"]]
    if (b.get("busy") or {}).get("round") or (board.get("double") or {}).get("trade"):
        return dict(result, reason="busy")
    if best_net <= 0:
        return dict(result, reason="negative")
    if len(both) != 1:
        return dict(result, reason="tie" if both else "split")
    winner = both[0]
    if winner["kind"] == "breakout":
        entry = next(r for r in orders if r["fund"] == winner["symbol"])
        if entry.get("state") == "hit" or entry.get("hit"):
            return dict(result, reason="hit")
        if entry.get("late") or b.get("warning"):
            return dict(result, reason="late")
    elif b.get("open"):
        return dict(result, reason="passed")
    return dict(result, key=winner["key"], reason="selected")
