"""Close-confirmed, next-session observation rules shared by the screen and replay."""
from datetime import date, timedelta

import sprint
import today


WINDOW = 3
MIN_REBOUNDS = 3


def qualified(count):
    return count >= MIN_REBOUNDS


def rebound(study, index):
    hit = today.fit(study, index)
    return bool(hit and hit["k"] == "look")


def touched(high, trigger):
    # Compare actual bars, never the two-decimal labels from the practice page.
    return high >= trigger


def recent(study):
    """High, low, whether it rebounded, and the strongest gain, for each of the last days."""
    bars = study[0]
    return {bars[i][0]: (bars[i][2], bars[i][3], rebound(study, i), round(max(today.pullback(study, i)["g"]), 2))
            for i in range(max(130, len(bars)-WINDOW-1), len(bars))}


def previous(day):
    d = date.fromisoformat(day) - timedelta(days=1)
    while today.shut(d):
        d -= timedelta(days=1)
    return str(d)


def outcome(high, low, trigger, floor, complete):
    if touched(high, trigger):
        return "both" if low <= floor else "hit"
    return "expired" if complete else "waiting"


def window(histories, signal_day, current_day, is_open):
    days = [signal_day]
    for _ in range(WINDOW-1):
        days.append(previous(days[-1]))
    target = str(today.after(date.fromisoformat(signal_day)))
    counts = [sum(bool(bars.get(day) and bars[day][2]) for bars in histories.values())
              for day in reversed(days)]
    total = sum(counts)
    candidates = {}
    if qualified(total):
        ranked = [(-(bars[signal_day][3] if len(bars[signal_day]) > 3 else 0), symbol) for symbol, bars in histories.items()
                  if signal_day in bars and bars[signal_day][2]]
        # The replay's order: strongest gain on the signal day, whatever the price has done since.
        for _, symbol in sorted(ranked):
            bars = histories[symbol]
            high, low = bars[signal_day][:2]
            state = "next"
            if target == current_day:
                bar = bars.get(target)
                state = outcome(*bar[:2], high, low, not is_open) if bar else "unknown"
            candidates[symbol] = dict(high=high, low=low, state=state)
    return dict(first=days[-1], day=signal_day, target=target, count=total, counts=counts,
                minimum=MIN_REBOUNDS, candidates=candidates)


def strongest(rows, clock, count=10):
    """The largest gains over 126 sessions among stocks from $5 up that still move. Only confirmed closes are ranked."""
    ready = [r for r in rows if not clock["open"] and r["asOf"] >= clock["close"] and r["price"] >= 5 and r["adr"] >= 100*sprint.MOVES]
    return [dict(symbol=r["symbol"], close=r["price"], gain=round(r["half"]))
            for r in sorted(ready, key=lambda r: (-r["half"], r["symbol"]))[:count]]


def evaluate(rows, clock):
    """During regular hours only yesterday's signals are actionable.

    Outside regular hours show the next plan and the just-finished observation.
    Missing closes never count as confirmations, even if extended prices exist.
    """
    day = clock["day"]
    histories = {}
    incomplete = 0
    for row in rows:
        bars = row.pop("_recent")
        if not clock["open"] and row["asOf"] < clock["close"]:
            bars.pop(day, None)
            incomplete += 1
        histories[row["symbol"]] = bars
    prior = window(histories, previous(day), day, clock["open"])
    plan = prior if clock["open"] else window(histories, day, day, False)
    return dict(plan=plan, review=None if clock["open"] else prior, incomplete=incomplete)
