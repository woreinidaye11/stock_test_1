"""Made-up closes for the filters of the scan. No network access."""
import unittest

import bounce
import scan_rules as rules

UP = [100+i*.5+(i % 3)*.4 for i in range(210)]          # strong: +40% in half a year, over both averages
DOWN = [300-i*.9-(i % 3)*.4 for i in range(210)]
MUCH = 80_000_000
WIDE = [.05]*5


class ScanRulesTests(unittest.TestCase):
    def test_the_level_is_the_highest_close_that_counts(self):
        for closes in (UP, [*UP, 200, 195], [*UP, 190, 180, 176]):
            level = rules.needed(closes)
            for price, counts in ((level-.01, True), (level+.01, False)):
                after = [*closes, price]
                self.assertEqual(bounce.rsi(after)[-1] < rules.LOW and price <= sum(after[-5:])/5, counts, (closes[-1], price))

    def test_a_strong_stock_waits_and_then_counts(self):
        waiting = rules.reading(UP, MUCH, WIDE)
        self.assertEqual((waiting["pick"], waiting["fall"] < 0), ("near", True))
        fallen = rules.reading([*UP, waiting["buyAt"]-.01], MUCH, WIDE)
        self.assertEqual(fallen["pick"], "dip")
        self.assertLessEqual(fallen["rsi"], 10)
        # The same price while the session runs is held against the level of the evening before.
        self.assertEqual(rules.reading([*UP, waiting["buyAt"]-.01], MUCH, WIDE, True)["buyAt"], waiting["buyAt"])
        self.assertEqual(rules.reading([*UP, UP[-1]], MUCH, WIDE, True)["pick"], "near")

    def test_a_large_stock_follows_the_rule_of_the_funds(self):
        days = [str(i) for i in range(400)]
        read = lambda closes: rules.large(days[:len(closes)], closes)
        waiting = read(UP)
        self.assertEqual((waiting["action"], waiting["day"]), ("wait", "209"))
        self.assertEqual(waiting["buyAt"], bounce.threshold(UP))            # the same level as for the funds
        bought = read([*UP, waiting["buyAt"]])
        self.assertEqual((bought["action"], bought["held"], "buyAt" in bought), ("buy", 0, False))
        self.assertEqual(read([*UP, waiting["buyAt"]+.02])["action"], "wait")
        self.assertEqual(read([*UP, waiting["buyAt"], bought["sellAbove"]+1])["action"], "sell")
        self.assertEqual(read([*UP, waiting["buyAt"], waiting["buyAt"]-1])["action"], "hold")

    def test_who_is_left_out(self):
        self.assertIsNone(rules.reading(UP, 40_000_000, WIDE)["pick"])      # traded too little
        self.assertIsNone(rules.reading(UP, MUCH, [.2, .2, .01, .01, .01])["pick"])      # one wild day and then pinned to an offer
        self.assertIsNone(rules.reading([x/50 for x in UP], MUCH, WIDE)["pick"])  # under five dollars
        self.assertIsNone(rules.reading([*UP, 120], MUCH, WIDE)["pick"])          # fell through its averages
        flat = [100+(i % 2) for i in range(210)]
        self.assertIsNone(rules.reading(flat, MUCH, WIDE)["pick"])
        steep = [100]*150+[100+i*2 for i in range(60)]          # so far over the averages that nothing is in the way
        self.assertEqual(rules.reading(steep, MUCH, WIDE)["pick"], "near")
        tight = [100]*84+[140]*120+[141, 142, 143, 144, 150, 158]           # the level lies under the 50-day average
        self.assertLess(rules.needed(tight), sum(tight[-50:])/50)
        self.assertIsNone(rules.reading(tight, MUCH, WIDE)["pick"])

    def test_a_weak_stock_that_jumped_is_only_named(self):
        self.assertIsNone(rules.reading(DOWN, MUCH, WIDE)["pick"])
        jumped = rules.reading([*DOWN, DOWN[-1]+3, DOWN[-1]+7], MUCH, WIDE)
        self.assertEqual(jumped["pick"], "pop")
        self.assertNotIn("buyAt", jumped)


if __name__ == "__main__":
    unittest.main()
