"""Shared daily and completed-minute observations. No order routing."""
from statistics import mean

import today

FUNDS = ("SOXL", "SOXS")
# Overlapping research baskets. Leveraged instruments never enter the benchmark.
THEMES = {
    "AI 算力": "NVDA AMD AVGO ARM MRVL SMCI DELL VRT CLS ANET NBIS CRWV",
    "半导体": "NVDA AMD AVGO INTC QCOM MRVL MU ADI TSM ASML AMAT KLAC LRCX ON TXN MCHP NXPI",
    "存储": "MU SNDK WDC STX SIMO",
    "光通信": "COHR LITE AAOI CIEN FN GLW",
    "芯片设备": "AMAT LRCX ASML KLAC TER ACLS CAMT ONTO MKSI",
    "云与软件": "MSFT ORCL AMZN GOOG CRM NOW DDOG SNOW MDB NET PLTR",
    "网络安全": "CRWD PANW ZS FTNT S VRNS OKTA QLYS",
    "金融科技": "HOOD COIN SOFI AFRM PYPL XYZ",
}


def chip_context(funds):
    """Translate each fund's price pattern to the underlying sector exactly once."""
    signals = []
    for row in funds:
        if row["symbol"] not in FUNDS or row.get("side") not in ("long", "short"):
            continue
        rising = row["side"] == "long"
        up = rising if row["symbol"] == "SOXL" else not rising
        signals.append(dict(symbol=row["symbol"], side=row["side"], up=up,
                            confirmed=row.get("confirmed", False)))
    directions = {s["up"] for s in signals}
    state = "none" if not signals else "mixed" if len(directions) > 1 else "up" if signals[0]["up"] else "down"
    return dict(state=state, signals=signals, focus={"up":"SOXL", "down":"SOXS"}.get(state))


def weak_bounce(bars, closes, nine, twenty_one, fifty, i):
    """Bearish daily condition. Liquidity is checked separately by the caller."""
    if i < 130 or not nine[i] < twenty_one[i] < fifty[i]:
        return False
    _, o, h, _, c, _ = bars[i]
    if c >= o or min(c/closes[i-k] for k in (21, 63, 126)) > .7:
        return False
    bottom = min(range(i-20, i+1), key=lambda j: (closes[j], -j))
    return 3 <= i-bottom <= 7 and any(
        ema[i] < ema[i-1] and h >= .995*ema[i] and c < ema[i]
        for ema in (nine, twenty_one))


def daily(study, i, nine=None):
    """Return the direction of the instrument itself, including inverse ETFs."""
    if i < 130:
        return None
    bars, closes, _, twenty_one, fifty = study
    if nine is None:
        nine = today.line(closes, 9)
    match = today.fit(study, i)
    if match and match["k"] == "look":
        return "long"
    if weak_bounce(bars, closes, nine, twenty_one, fifty, i) and today.pullback(study, i)["liquid"]:
        return "short"
    return None


def metrics(study, i):
    bars, closes, _, twenty_one, fifty = study
    nine = today.line(closes, 9)
    bottom = min(range(i-20, i+1), key=lambda j: (closes[j], -j))
    amount = mean(b[4]*b[5] for b in bars[i-20:i])
    return dict(side=daily(study, i, nine), ema9=round(nine[i], 3),
                bearTrend=nine[i] < twenty_one[i] < fifty[i],
                troughAge=i-bottom, worst=round(100*min(closes[i]/closes[i-k]-1 for k in (21,63,126)), 2),
                five=round(100*(closes[i]/closes[i-5]-1), 3),
                turnoverRatio=round(closes[i]*bars[i][5]/amount, 3) if amount else None,
                high=bars[i][2], low=bars[i][3])


def ranking(rows):
    """Equal-weight returns relative to the whole eligible pool, not capital flows."""
    stocks = {r["symbol"]: r for r in rows if r["symbol"] not in FUNDS}
    if not stocks:
        return []
    benchmark = mean(r["change"] for r in stocks.values())
    week = mean(r["five"] for r in stocks.values())
    result = []
    for name, basket in THEMES.items():
        names = basket.split()
        group = [stocks[n] for n in names if n in stocks]
        if len(group) < 3 or len(group)*2 < len(names):
            continue
        group.sort(key=lambda r: (-r["change"], r["symbol"]))
        ratios = [r["turnoverRatio"] for r in group if r["turnoverRatio"] is not None]
        change = mean(r["change"] for r in group)
        result.append(dict(name=name, members=[r["symbol"] for r in group], total=len(names),
                           change=round(change, 2), relative=round(change-benchmark, 2),
                           weekly=round(mean(r["five"] for r in group)-week, 2),
                           up=sum(r["change"] > 0 for r in group),
                           turnover=round(mean(ratios), 2) if ratios else None))
    return sorted(result, key=lambda r: (-r["relative"], r["name"]))


def mend(bars):
    """The source now and then loses one minute, or only its volume, for many stocks at once. Estimate it from its neighbours.

    Three traded minutes are needed on either side, so a candle still being filled, the opening auction and a
    session without any volume stay as they are. For readings only, the archive keeps what was received.
    """
    rows = []
    for b in bars:
        if rows and b[0]-rows[-1][0] == 120:
            p, q = rows[-1][4], b[1]
            rows.append((b[0]-60, p, max(p, q), min(p, q), q, None))        # None: no such minute was received
        rows.append(b)
    out = []
    for i, b in enumerate(rows):
        if not b[5]:
            before, after = ([x[5] for x in part if x[5]] for part in (rows[max(0, i-5):i], rows[i+1:i+6]))
            if min(len(before), len(after)) >= 3:
                b = (*b[:5], round(mean(before+after)))
            elif b[5] is None:
                continue
        out.append(b)
    return out


def anchored(bars, column):
    """Anchor at the latest low (3) or high (2) within this closed window."""
    extreme = (min if column == 3 else max)(b[column] for b in bars)
    start = max(i for i, b in enumerate(bars) if b[column] == extreme)
    amount = volume = 0
    path = []
    for b in bars[start:]:
        amount += (b[2]+b[3]+b[4])/3*b[5]
        volume += b[5]
        path.append([b[0], round(amount/volume, 5) if volume else None])
    return dict(start=bars[start][0], value=amount/volume if volume else None, path=path)


def reversal(window, width, end, paths=False):
    """A fixed 30-minute lookback ending at the exclusive, aligned timestamp."""
    result = dict(end=end, width=width)
    if len(window) < 30:
        return dict(result, reason="warmup")
    if any(b[0] != end-(30-i)*60 for i, b in enumerate(window)):
        return dict(result, reason="gap")
    prev, cur = window[-2*width:-width], window[-width:]
    price, opening = cur[-1][4], cur[0][1]
    bull = prev[-1][4] < prev[0][1] and price > opening and price > max(b[2] for b in prev)
    bear = prev[-1][4] > prev[0][1] and price < opening and price < min(b[3] for b in prev)
    turn = "long" if bull else "short" if bear else None
    if any(b[5] <= 0 for b in window):
        return dict(result, turn=turn, reason="volume")
    base = sum(b[5] for b in window[-6*width:-width])/5
    ratio = sum(b[5] for b in cur)/base
    lo, hi = anchored(window, 3), anchored(window, 2)
    if not paths:
        lo.pop("path")
        hi.pop("path")
    side = None
    if ratio >= 1.5:
        if bull and price > lo["value"]:
            side = "long"
        elif bear and price < hi["value"]:
            side = "short"
    return dict(result, price=price, turn=turn, ratio=ratio, low=lo, high=hi, side=side,
                stop=min(b[3] for b in cur) if side == "long" else
                     max(b[2] for b in cur) if side else None)


def readings(minutes, through):
    out = {}
    for width in (1, 5):
        end = int(through)//(60*width)*(60*width)
        closed = [b for b in minutes if b[0] < end]
        out[str(width)] = reversal(mend(closed[-36:])[-30:], width, end, paths=True)
    return out


def events(bars, start, through):
    """Only newly closed bars. No data from later candles enter a setup."""
    for i in range(29, len(bars)):
        end = bars[i][0]+60
        if not start < end <= through:
            continue
        window = mend(bars[max(0, i-35):i+1])[-30:]
        for width in (1, 5):
            if end % (60*width) == 0:
                signal = reversal(window, width, end)
                if signal.get("side"):
                    yield signal
