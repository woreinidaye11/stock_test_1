"""Fixed-history comparisons are separate from broker fills and account outcomes."""
from unittest import TestCase

import bounce
import single_pick


class PickTests(TestCase):
    def setUp(self):
        day = "2027-01-04"
        self.board = dict(breakout=dict(day=day, rows=[dict(fund="SOXL", step=1, state="before")]),
                          dips=dict(rows=[dict(next=day, fund="SOXL", action="wait")],
                                    inverses=[dict(next=day, fund=f, action="wait") for f in ("SOXS","SQQQ")]),
                          large=[dict(next=day, symbol="TSM", action="buy")])
        self.stats = {"breakout|SOXL":dict(n=30,wins=20,mean=.10), "large|TSM":dict(n=50,wins=30,mean=.07)}
        self.history = dict(first="2018-01-01", last="2026-12-24", stats=self.stats)

    def pick(self):
        return single_pick.choose(self.board,self.history)

    def test_only_one_or_none(self):
        self.assertEqual(self.pick()["key"], "breakout|SOXL")
        self.stats["large|TSM"]["mean"] = .15
        self.assertEqual(self.pick()["reason"], "split")
        self.stats["large|TSM"] = dict(self.stats["breakout|SOXL"])
        self.assertEqual(self.pick()["reason"], "tie")
        self.stats["large|TSM"] = dict(n=3,wins=3,mean=.50)
        self.assertEqual(self.pick()["key"], "breakout|SOXL")
        self.stats["breakout|SOXL"]["mean"] = -.01
        self.assertEqual(self.pick()["reason"], "negative")

    def test_no_second_order_after_hit_or_late_data(self):
        row = self.board["breakout"]["rows"][0]
        for changes in (dict(late=True),dict(state="hit"),dict(state="loading")):
            row.update(changes)
            self.assertIsNone(self.pick()["key"])
        self.board["breakout"]["rows"] = [dict(fund="SOXL",step=1,state="waiting")]
        self.board["breakout"]["busy"] = {"round":True}
        self.assertEqual(self.pick()["reason"],"busy")
        self.board["large"][0]["next"] = "2026-12-31"
        self.assertEqual(self.pick()["reason"],"pending")

    def test_inverse_competes_by_its_own_performance(self):
        self.stats["failure|SOXS"] = dict(n=40,wins=32,mean=.11)
        self.assertEqual(self.pick()["key"],"breakout|SOXL")
        self.board["dips"]["inverses"][0]["failed"] = True
        self.assertEqual(self.pick()["key"],"failure|SOXS")
        self.board["breakout"]["open"] = True
        self.assertEqual(self.pick()["reason"],"passed")

    def test_failed_rally_needs_downtrend_and_cross(self):
        history = list(range(150,60,-1))
        self.assertFalse(bounce.failed_rallies(history)[-1])
        self.assertTrue(bounce.failed_rallies(history+[67,61])[-1])
        self.assertFalse(bounce.failed_rallies(history+[67,61,60])[-1])
        self.assertFalse(bounce.failed_rallies(history[::-1]+[142])[-1])
