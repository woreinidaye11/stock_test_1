"""How far a position can open under the close before: one night in a hundred, and the worst night. No downloads.

python tools/gap_study.py CSV_FOLDER        the folder of daily stock files that tools/pick_study.py reads
"""
import argparse
import csv
from collections import defaultdict
from pathlib import Path

import breakout_study
import rise_study
import scan_rules
import today

FIRST = "2018-01-01"
FUNDS = ("SOXL", "TQQQ", "SQQQ")


def tail(gaps):
    gaps = sorted(gaps)
    return dict(n=len(gaps), hundredth=round(gaps[len(gaps)//100], 4), worst=round(gaps[0], 4))


def funds():
    for name in FUNDS:
        rows = [r for r in breakout_study.load(rise_study.FOLDER, name) if r[0] >= FIRST]
        yield name, tail([b[1]*b[5]/(a[4]*a[5])-1 for a, b in zip(rows, rows[1:])])


def large(folder):
    """Every night of the stocks that were among the most traded of the evening."""
    amounts, gaps = defaultdict(list), {}
    for symbol in sorted(set(today.NAMES)-scan_rules.TWICE):
        with (folder/(symbol+".csv")).open(encoding="utf-8") as f:
            rows = [(d, float(o), float(c), float(a)/float(c), float(v)) for d, o, _, _, c, a, v in list(csv.reader(f))[1:]]
        for i in range(20, len(rows)-1):
            if rows[i][0] >= FIRST:
                amounts[rows[i][0]].append((sum(r[2]*r[4] for r in rows[i-19:i+1]), symbol))
                gaps[symbol, rows[i][0]] = rows[i+1][1]*rows[i+1][3]/(rows[i][2]*rows[i][3])-1
    return tail([gaps[s, d] for d, group in amounts.items() for _, s in sorted(group, reverse=True)[:scan_rules.LARGE]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("csv_folder", type=Path)
    args = parser.parse_args()
    for name, result in [*funds(), ("large", large(args.csv_folder))]:
        print(name, result)
