"""Made-up bars for the study of sharp rises. No network access."""
import unittest

import rise_study as study


def bars(*rows, factor=1.):
    return [(f"2026-01-{n+1:02}", *row, factor) for n, row in enumerate(rows)]


class RiseTests(unittest.TestCase):
    ROWS = bars((100, 100, 100, 100), (99, 100, 98, 99), (100, 105, 99, 104), (103, 104, 102, 103), (90, 91, 89, 90))

    def close(self, got, *want):
        self.assertAlmostEqual(got, want[0]-study.COST, places=9)

    def test_the_same_day_is_paid_at_the_level_or_at_a_higher_opening(self):
        (day, lower, result), = study.touched(self.ROWS, .05)
        self.assertEqual((day, lower), ("2026-01-02", True))
        self.close(result, 103/(99*1.05)-1)
        gap = [*self.ROWS[:2], ("2026-01-03", 110, 112, 108, 111, 1.), self.ROWS[3]]
        self.close(next(study.touched(gap, .05))[2], 103/110-1)
        self.assertEqual(list(study.touched(self.ROWS, .07)), [])

    def test_the_breakout_needs_a_lower_close_or_the_asked_rise(self):
        (day, result), = study.broken(self.ROWS)
        self.assertEqual(day, "2026-01-02")
        self.close(result, 103/101-1)
        self.assertEqual(list(study.broken(self.ROWS, .05)), [])        # after +5.05% the next day never reaches its level

    def test_a_day_later_starts_at_the_opening_after_the_close(self):
        other = bars((50, 50, 50, 50), (50, 50, 50, 50), (50, 50, 50, 50), (40, 40, 40, 40), (44, 44, 44, 44))
        (day, fund, inverse), = study.later(self.ROWS, other, .05)
        self.assertEqual(day, "2026-01-03")
        self.close(fund, 90/103-1)
        self.close(inverse, 44/40-1)
        self.assertEqual(list(study.later(self.ROWS, other[:3], .05)), [])

    def test_the_short_side_follows_the_rule_of_the_page(self):
        fall = [300-i*.5 for i in range(230)]
        closes = [*fall, 187, 188.5, 194, 195, 180, 179]
        rows = [(str(i), c, c, c, c, 1.) for i, c in enumerate(closes)]
        (bought, sold, result), = study.jumps(rows)
        self.assertEqual((bought, sold), ("233", "235"))            # the jump is day 232, the close under the average day 234
        self.assertAlmostEqual(result, (1-3*(180/195-1))*(1-3*(179/180-1))-1-study.COST, places=9)
        fund = [(str(i), 40+i/10, 0, 0, 0, 1.) for i in range(len(closes))]
        self.close(next(study.jumps(rows, fund))[2], (40+23.5)/(40+23.3)-1)

    def test_the_summary(self):
        self.assertEqual(study.line([.02, -.01]).split(), ["2", "won", "50%", "mean", "+0.50%", "worst", "-1%"])
        self.assertEqual(study.line([]).strip(), "0")


if __name__ == "__main__":
    unittest.main()
