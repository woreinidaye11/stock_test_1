"""No market caches or network required."""
from datetime import date
import unittest
from unittest.mock import patch

import luk_rejection as rule
import luk_rejection_study as study
import market


CTX = rule.Context(99, 100, 102, False)
TAPE = [(99, 99.4, 98.8, 99.2), (99.2, 100, 99, 99.7), (99.7, 99.8, 98.4, 98.6),
        (98.6, 99.2, 98, 98.8), (99, 99.2, 97.5, 98), (98, 98.1, 96, 97)]


def short(tape=TAPE, tomorrow=95):
    return rule.execution("a", "A", "reject", CTX, (2, "ema9"), tape, tomorrow, inverse=False)


class DecisionTests(unittest.TestCase):
    def test_earliest_signal_and_no_lookahead(self):
        first = rule.triggers(CTX, TAPE[:3])
        self.assertEqual(first, {"break": (2, ""), "reject": (2, "ema9")})
        self.assertEqual(rule.triggers(CTX, TAPE), first)
        self.assertFalse(rule.triggers(CTX, TAPE[:2]))

    def test_falling_from_above_is_not_a_bounce(self):
        bars = [(100.8, 101, 100, 100.5), (100.5, 100.7, 99, 99.7), *TAPE[2:]]
        self.assertEqual(rule.triggers(CTX, bars), {"break": (2, "")})

    def test_broad_market_must_be_down_and_stock_weaker(self):
        idx = {0: (100, 100, 100, 100), 2: (99.8, 100, 99.7, 99.8)}
        self.assertTrue(study.aligned(TAPE, idx, 2))
        idx[2] = (101, 102, 100, 101)
        self.assertFalse(study.aligned(TAPE, idx, 2))
        idx[2] = (98, 99, 97, 98)
        self.assertFalse(study.aligned(TAPE, idx, 2))

    def test_missing_or_split_history(self):
        self.assertIsNone(rule.context([100]*59))
        self.assertIsNone(rule.context([100]*59+[50]))
        self.assertTrue(rule.context([100]*59+[131]).leader)
        self.assertEqual(study.basis(220, 73.3), 3)
        self.assertEqual(study.basis(20, 400), .05)
        self.assertIsNone(study.basis(140, 100))

    def test_minute_aggregation_respects_holes(self):
        day = "2026-10-08"
        t = market.session(date.fromisoformat(day))[0]
        rows = [(t+i*60, 1., 2., .5, 1., 10.) for i in range(390)]
        self.assertEqual(len(study.five(day, rows[1:])), 78)
        self.assertFalse(study.five(day, rows[:5]+rows[10:]))

    def test_swing_orders_wait_until_following_open(self):
        reference = {"2010-03-30": (100, 100), "2010-03-31": (100, 95),
                     "2010-04-01": (95, 105), "2010-04-05": (105, 106)}
        inverse = {"2010-04-01": (10, 9), "2010-04-05": (8, 20)}
        with patch.object(study.monthly_study, "check_days"):
            out = study.swing(reference, inverse, .25)
        self.assertEqual(out["entries"], 1)
        self.assertAlmostEqual(out["months"]["2010-04"], .25*(.8*.999**2-1))


class FillTests(unittest.TestCase):
    def test_delay_and_adverse_gap(self):
        t = short()
        self.assertEqual((t.paid, t.stop), (99, 100))
        self.assertAlmostEqual(t.next_open, 1-95/99)
        stopped = short(TAPE[:5]+[(102, 103, 95, 96)])
        self.assertEqual(stopped.stop_bar, 5)
        self.assertAlmostEqual(stopped.next_open, 1-102/99)

    def test_waiting_bar_voids_order_and_there_is_no_substitute(self):
        self.assertIsNone(short(TAPE[:3]+[(99, 100, 97, 98)]+TAPE[4:]))
        out = study.report(["a"], {"reject": [("a", 3, "Y", short()), ("a", 2, "X", None)]})
        self.assertEqual(out["reject"]["next_open"]["n"], 0)
        self.assertIsNone(out["reject"]["next_open"]["mean"])

    def test_inverse_uses_its_own_open_and_low(self):
        bars = [(51, 52, 50, 51)]*3+[(51, 52, 50.5, 51), (51, 54, 51, 53)]
        t = rule.execution("d", "SOXS", "reject", CTX, (2, "ema9"), bars, 52., inverse=True)
        self.assertAlmostEqual(t.risk, 1/51)
        self.assertAlmostEqual(t.next_open, 1/51)

    def test_retry_requires_new_post_stop_rejection(self):
        tape = TAPE[:5]+[(98, 100.2, 98, 99.2)]
        first = short(tape)
        self.assertTrue(first.stopped)
        self.assertIsNone(rule.with_retry(first, CTX, TAPE, tape, 95, inverse=False, limit=.03).retry)
        long_tape = tape+TAPE
        t = rule.with_retry(first, CTX, long_tape, long_tape, 95, inverse=False, limit=.03)
        self.assertEqual(t.retry.signal, 8)
        self.assertEqual(t.retry.stop, 100.2)
        self.assertIsNone(t.retry.retry)

    def test_reserve_risk_before_we_know_whether_a_retry_occurs(self):
        t = short()
        a = rule.account(["a", "b"], {"a": t}, retry=True)
        b = rule.account(["a", "b"], {"a": t}, budget=.0015)
        self.assertEqual(a, b)

    def test_pending_gain_is_marked_in_the_correct_month(self):
        t = short()
        day, sale = "2026-10-30", "2026-11-02"
        a = rule.account([day, sale], {day: t})
        size = min(.25, .003/(t.risk+.002))
        self.assertAlmostEqual(a["months"]["2026-10"], size*(t.close-.002))
        self.assertAlmostEqual(a["total"], size*(t.next_open-.002))
        self.assertAlmostEqual(rule.account([day], {day: t})["settled"], a["total"])

    def test_unknown_open_cannot_remove_todays_loser(self):
        t = short(tomorrow=None)
        self.assertTrue(t.unknown_open)
        self.assertEqual(t.close, t.next_open)
        self.assertEqual(rule.results([t], "next_open")["unknown_open"], 1)


if __name__ == "__main__":
    unittest.main()
