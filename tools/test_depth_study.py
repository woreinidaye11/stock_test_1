"""The study behind docs/rebound.md. Made-up prices, no network access."""
import random
import unittest
from datetime import date, timedelta

import bounce
import bounce_study
import depth_study as study

DAYS = [str(date(2015, 1, 1)+timedelta(n)) for n in range(900)]


def walk(seed, n=600, swing=.02):
    rng, close, rows = random.Random(seed), 100., []
    for day in DAYS[:n]:
        opening = close*(1+rng.gauss(0, swing/3))
        now = opening*(1+rng.gauss(0, swing))
        rows.append((day, opening, max(opening, now)*1.004, min(opening, now)*.996, now, 1.))
        close = now
    return rows


class DepthTests(unittest.TestCase):
    def test_the_level_is_the_rule_of_the_dashboard(self):
        for seed in range(4):
            closes = [r[4] for r in walk(seed, 120)]
            levels = study.levels(closes)
            for i in range(30, 119):
                shown = bounce.threshold(closes[:i+1])
                if shown is not None:
                    self.assertLess(abs(levels[i]-shown), .0101)
                self.assertEqual(bounce.decide([*closes[:i+1], levels[i]-.001], 0), "buy")
                self.assertEqual(bounce.decide([*closes[:i+1], levels[i]+.001], 0), "wait")

    def test_bought_at_the_next_opening_it_is_the_old_study(self):
        for seed in range(4):
            plain = walk(seed)
            fund = [(d, 3*o, 3*h, 3*l, 3*c, f) for d, o, h, l, c, f in walk(seed+50)]
            pair = {r[0]: (r[1], r[4]) for r in plain}, {r[0]: (r[1], r[4]) for r in fund}
            last = DAYS[580]
            old = [x for a, _, x in bounce_study.trades(*pair, DAYS[0], last, fee=0)]
            new = [x for _, x in study.entries(plain, fund, DAYS[0], last, cost=0)["next"]]
            self.assertGreater(len(new), 10)
            for a, b in zip(old, new):
                self.assertAlmostEqual(a, b)
            self.assertLessEqual(abs(len(old)-len(new)), 1)         # one may still be open at the end

    def test_every_touch_either_stays_or_turns(self):
        plain = walk(7)
        found = study.entries(plain, [(r[0], *(3*x for x in r[1:5]), 1.) for r in plain], DAYS[40], DAYS[590])
        self.assertEqual(sorted(found["touch"]), sorted(found["stays"]+found["turns"]))
        self.assertTrue(found["stays"] and found["turns"])

    def test_a_limit_pays_the_opening_after_a_gap_and_needs_more_than_a_touch(self):
        flat = [(d, 100., 101., 99., 100+i % 2, 1.) for i, d in enumerate(DAYS[:32])]
        def sold(*day):
            rows = [*flat, (DAYS[32], 100., 101., 99., 100., 1.), (DAYS[33], *day, 1.), (DAYS[34], 98., 99., 97., 98., 1.), (DAYS[35], 98., 99., 97., 98., 1.)]
            return [x for d, x, _ in study.limits(rows, .05, first="2015", cost=0) if d == DAYS[33]]
        self.assertAlmostEqual(sold(100, 101, 94, 96)[0], 98/95-1)
        self.assertAlmostEqual(sold(93, 97, 92, 96)[0], 98/93-1)
        self.assertEqual(sold(100, 101, 95, 96), [])

    def test_runs_and_the_sale_of_the_rule(self):
        self.assertEqual(study.falls([3, 2, 1, 1, 2, 1]), [0, 1, 2, 0, 0, 1])
        closes = [100.]*30+[97, 94, 91, 92, 93, 97, 98]
        steps = [a for a, _ in bounce.follow(closes)]
        self.assertEqual(study.recovered(closes, 31), steps.index("sell")+1)
        self.assertIsNone(study.recovered(closes[:34], 31))
        rows = [(DAYS[i], c, c, c, c, 1.) for i, c in enumerate([5, 4, 3, 4, 3, 2, 1, 1, 1, 1, 1, 1])]
        self.assertEqual([(d, round(a, 3)) for d, a, _ in study.after(rows, 2, "2015")], [(DAYS[2], .333), (DAYS[5], -.5)])


if __name__ == "__main__":
    unittest.main()
