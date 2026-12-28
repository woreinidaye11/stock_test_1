"""Hand-checked rounds on synthetic bars. No network access."""
import unittest

import sprint
import sprint_study as study


def book(bars, signals=(0,), count=3):
    """bars: (open, high, low, close, EMA10). Day 0 is the signal day."""
    days = list(range(len(bars)))
    prices = {"AAA": {d: (o, h, l, c, c, e, 1) for d, (o, h, l, c, e) in enumerate(bars)}}
    return (prices, {d: [(-30, "AAA")] for d in signals}, dict.fromkeys(days, count)), days


SIGNAL = (98, 100, 95, 99, 97)


class RoundTests(unittest.TestCase):
    def setUp(self):
        self.costs = study.FEE, study.TICKET, study.INTEREST, study.FUND_COST
        study.FEE = study.TICKET = study.INTEREST = study.FUND_COST = 0
        self.addCleanup(self.restore)

    def restore(self):
        study.FEE, study.TICKET, study.INTEREST, study.FUND_COST = self.costs

    def run_round(self, *bars, **options):
        data, days = book([SIGNAL, *bars], options.pop("signals", (0,)), options.pop("count", 3))
        return study.attempt(data, days, **options)

    def test_entry_stop_and_whole_shares(self):
        shares = int(study.MONEY//103)
        doubled, end, _ = self.run_round((99, 101, 98, 101, 98), (100, 100, 94, 96, 98))
        self.assertFalse(doubled)
        self.assertAlmostEqual(end, shares*(95-100)/study.MONEY)
        self.assertAlmostEqual(self.run_round((99, 101, 94, 101, 98))[1], shares*-5/study.MONEY)    # bought, then stopped
        self.assertAlmostEqual(self.run_round((99, 101, 98, 101, 98), (90, 92, 89, 91, 98))[1],     # gap through the stop
                               shares*-10/study.MONEY)

    def test_no_trade_without_a_touch_the_count_or_a_fair_price(self):
        up = (120, 130, 119, 130, 100)
        self.assertEqual(self.run_round((99, 99.9, 98, 99, 98), up)[1], 0)
        self.assertEqual(self.run_round((99, 101, 98, 101, 98), up, count=2)[1], 0)
        self.assertEqual(self.run_round((104, 110, 103.5, 110, 98), up)[1], 0)            # never back at the limit
        shares = int(study.MONEY//103)
        self.assertAlmostEqual(self.run_round((104, 110, 102, 110, 98))[1], shares*(110-103)/study.MONEY)

    def test_average_exit_uses_the_next_open(self):
        shares = int(study.MONEY//103)
        end = self.run_round((99, 101, 98, 101, 102), (108, 109, 90, 91, 102))[1]         # closed under EMA10, sold at 108
        self.assertAlmostEqual(end, shares*8/study.MONEY)

    def test_goal_sells_at_the_next_open(self):
        doubled, end, _ = self.run_round((99, 101, 98, 101, 98), (150, 220, 150, 215, 150), (190, 300, 100, 300, 160))
        self.assertTrue(doubled)
        self.assertAlmostEqual(end, int(study.MONEY//103)*(190-100)/study.MONEY)

    def test_double_fund_needs_half_the_money_and_resets_daily(self):
        exposure = int(study.MONEY//103)*100
        first, second = 1+2*(110/99-1), 1+2*(121/110-1)
        end = self.run_round((99, 110, 98, 110, 98), (110, 121, 109, 121, 100), funds=True)[1]
        paid = exposure/2
        self.assertAlmostEqual(end, (paid*first/(1+2*(100/99-1))*second-paid)/study.MONEY)

    def test_pause_blocks_the_next_order(self):
        crash = [(99, 101, 98, 101, 98), (85, 86, 84, 85, 98)]
        again = [(98, 100, 95, 99, 97), (99, 130, 99, 130, 98)]
        self.assertAlmostEqual(self.run_round(*crash, *again, signals=(0, 3))[1], int(study.MONEY//103)*-15/study.MONEY)
        calm = [(99, 101, 98, 101, 98), (96, 96, 95.5, 96, 98), (95.8, 96, 95.6, 96, 98)]
        self.assertGreater(self.run_round(*calm, *again, signals=(0, 4))[1], 0)

    def test_hand_calculated_costs(self):
        """Two stocks at 2x with every cost, worked out from literals."""
        self.restore()
        bars = [SIGNAL, (99, 101, 98, 101, 98), (101, 106, 100, 97, 99), (96, 97, 95.5, 96, 98)]
        data, days = book(bars)
        data[0]["BBB"] = data[0]["AAA"]
        data[1][0].append((-29, "BBB"))
        cash = 10000-2*(97*100*1.001+1)
        borrowed = 2*97*101-(cash+2*97*101)
        cash -= borrowed*.0764/252
        cash -= max(0, 2*97*97-(cash+2*97*97))*.0764/252
        cash += 2*(97*96*.999-1)
        self.assertGreater(borrowed, 9000)
        self.assertAlmostEqual(study.attempt(data, days, money=10000)[1], cash/10000-1, places=12)

    def test_hand_calculated_fund(self):
        self.restore()
        data, days = book([SIGNAL, (99, 101, 98, 101, 98), (101, 106, 100, 105, 99)])
        value = 97*100/2
        cash = 10000-value*1.002-1
        value *= (1+2*(101/99-1))/(1+2*(100/99-1))
        value *= 1+2*(105/101-1)-.0595/252
        self.assertAlmostEqual(study.attempt(data, days, money=10000, funds=True)[1], (cash+value)/10000-1, places=12)

    def test_the_count_comes_from_the_evening_before(self):
        data, days = book([SIGNAL, (99, 101, 98, 101, 98)])
        self.assertNotEqual(study.attempt((*data[:2], {0: 3, 1: 0}), days)[1], 0)
        self.assertEqual(study.attempt((*data[:2], {0: 0, 1: 3}), days)[1], 0)

    def test_leverage_and_fund_exposure_limit_the_size(self):
        full, half = (self.run_round((99, 101, 98, 101, 98), leverage=x)[1] for x in (2, 1))
        self.assertAlmostEqual(half/full, int(study.MONEY//2//103)/int(study.MONEY//103))
        data, days = book([SIGNAL, (99, 101, 98, 101, 98)], count=3)
        account = study.Account(data, funds=True)
        account.session(0, 1, account.value)
        self.assertLessEqual(2*sum(v for v, _ in account.held.values()), study.MONEY*1.01)
        # A fund holding counts twice, so a second one still fits but a third would not.
        self.assertEqual(sprint.tickets(study.MONEY, {"X": 2*study.MONEY*.95}, [("Y", 10., 9.)])[1], {"Y": "room"})

    def test_the_total_limit_is_measured_from_the_first_round(self):
        data, _ = book([SIGNAL, SIGNAL])
        account = study.Account(data)
        account.value = account.cash = study.MONEY*.69
        self.assertEqual(account.session(0, 1, account.value), "quit")

    def test_a_series_ends_after_four_traded_rounds_or_the_floor(self):
        size = 6*sprint.SESSIONS+2
        idle, days = book([SIGNAL]*size, (), 3)
        self.assertEqual(study.campaign(idle, days, 0)[0], "data")
        data, days = book([SIGNAL]*size, (), 3)
        prices, signals, counts = data
        for r in range(6):                     # one small loss early in every round
            d = r*sprint.SESSIONS+1
            signals[d] = [(-30, "AAA")]
            prices["AAA"][d+1] = (99, 101, 94, 96, 96, 97, 1)
        result, value, used = study.campaign(data, days, 0)
        self.assertEqual((result, used), ("quit", 4*sprint.SESSIONS))
        self.assertLess(value, study.MONEY)


if __name__ == "__main__":
    unittest.main()
