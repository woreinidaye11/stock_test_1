"""Expanding annual fits for research only. No broker or strategy dependencies."""
from itertools import groupby
import math
from statistics import mean, stdev

SPECS = {"QQQday": ("QQQ", 0), "SOXLnext": ("SOXL", 1), "QQQ63": ("QQQ", 63), "QQQ252": ("QQQ", 252)}
# Model inputs are fractional changes. The last two columns are known at different times.
FEATURES = ("previousGap", "previousBody", "fiveOpens", "twentyOpens", "volatility", "trend200", "night", "opening")
MODELS = {"past": list(range(6)), "night": list(range(7)),
          "open": [0, 1, 2, 3, 4, 5, 7], "both": list(range(8)), "half": list(range(9))}
START = "2019-01-01"
MINIMUM = 500


def features(history, night=None, opening=None):
    """200 COMPLETED (open, close) rows, NQ endpoints and today's official opening if available."""
    if len(history) < 200:
        return None
    rows = history[-200:]
    o, c = rows[-1][:2]
    closes = [r[1] for r in rows]
    return [o/closes[-2]-1, c/o-1, o/rows[-6][0]-1, o/rows[-21][0]-1,
            stdev(b/a-1 for a, b in zip(closes[-21:], closes[-20:])), c/mean(closes)-1,
            night[1]/night[0]-1 if night else None, opening/c-1 if opening else None]


def solve(matrix, rhs):
    """Pivoted elimination on a small, positive definite regularized system."""
    rows = [list(r)+[v] for r, v in zip(matrix, rhs)]
    for i in range(len(rows)):
        j = max(range(i, len(rows)), key=lambda k: abs(rows[k][i]))
        rows[i], rows[j] = rows[j], rows[i]
        pivot = rows[i][i]
        if not pivot:
            raise ValueError("Singular matrix")
        rows[i] = [v/pivot for v in rows[i]]
        for j, row in enumerate(rows):
            if j != i:
                rows[j] = [a-row[i]*b for a, b in zip(row, rows[i])]
    return [r[-1] for r in rows]


def train(sample):
    """One training population for all four ablations. No future-dependent scaling or tuning."""
    n = len(sample)
    y = [row[3] for row in sample]
    center = sum(y)/n
    cols = list(zip(*(row[2] for row in sample)))
    means = [sum(col)/n for col in cols]
    scales = [math.sqrt(sum((x-m)**2 for x in col)/n) or 1. for col, m in zip(cols, means)]
    z = [[(x-m)/s for x in col] for col, m, s in zip(cols, means, scales)]
    gram = [[sum(a*b for a, b in zip(l, r))/n for r in z] for l in z]
    rhs = [sum(a*(b-center) for a, b in zip(col, y))/n for col in z]
    weights = {}
    for name, ix in MODELS.items():
        if max(ix) >= len(cols):
            continue
        # Ridge penalty 1 on standardized coefficients, no penalty on the intercept.
        matrix = [[gram[i][j]+int(i == j) for j in ix] for i in ix]
        weights[name] = solve(matrix, [rhs[i] for i in ix])
    return dict(through=max(r[1] for r in sample), n=n, mean=center, centers=means, scales=scales, weights=weights)


def predict(model, x):
    if not model or x is None:
        return {}
    z = [None if v is None else (v-m)/s for v, m, s in zip(x, model["centers"], model["scales"])]
    return {key: model["mean"]+sum(z[i]*w for i, w in zip(ix, model["weights"][key]))
            for key, ix in MODELS.items() if key in model["weights"] and max(ix) < len(z)
            and all(z[i] is not None for i in ix)}


def examples(signal, adjusted, nights, horizon):
    """All signal inputs use the unadjusted daily series. Labels include distributions."""
    days = sorted(signal)
    raw = [signal[d] for d in days]
    for i in range(200, len(days)):
        d = days[i]
        if d not in nights:
            continue
        x = features(raw[i-200:i], nights[d], raw[i][0])
        end = days[i+horizon] if i+horizon < len(days) else None
        value = adjusted[end][0 if horizon else 1]/adjusted[d][0]-1 if end else None
        yield d, end, x, value


def walk(rows, today):
    """All labels must END before the first day of each test year, including the longest horizon."""
    scores, folds = {}, {}
    for year, batch in groupby(rows, lambda r: r[0][:4]):
        if year < START[:4]:
            continue
        sample = [r for r in rows if r[1] and r[1] < year+"-01-01"]
        if len(sample) < MINIMUM:
            continue
        folds[year] = model = train(sample)
        for day, end, x, actual in batch:
            scores[day] = dict(predict(model, x), baseline=model["mean"], actual=actual, end=end)
    if today[:4] not in folds:
        sample = [r for r in rows if r[1] and r[1] < today[:4]+"-01-01"]
        if len(sample) >= MINIMUM:
            folds[today[:4]] = train(sample)
    return scores, folds


def metrics(scores, first=START, last="9999"):
    known = [(d, r) for d, r in scores.items() if first <= d < last and r["actual"] is not None]
    if not known:
        return None
    independent, end = 0, ""
    for day, r in known:
        if day > end:
            independent += 1
            end = r["end"]
    out = dict(n=len(known), first=known[0][0], last=known[-1][0], nonOverlapping=independent)
    for name in ("baseline", *MODELS):
        if name not in known[0][1]:
            continue
        errors = [(r[name]-r["actual"])**2 for _, r in known]
        hit = sum((r[name] > 0) == (r["actual"] > 0) for _, r in known)
        out[name] = dict(rmse=round(100*math.sqrt(mean(errors)), 5), hit=round(100*hit/len(known), 2))
    return out
