"""The account of the first card on made-up prices, against results worked out by hand."""
from datetime import date, timedelta
import unittest

import account_study as study
import bounce
import breakout
import today


def sessions(count):
    days, d = [], date(2025, 1, 2)
    while len(days) < count:
        if not today.shut(d):
            days.append(str(d))
        d += timedelta(1)
    return days


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.days = sessions(260)
        self.flat = {d: (100., 100.) for d in self.days}
        self.rising = {d: (100+i, 100+i) for i, d in enumerate(self.days)}
        self.still = dict(QQQ=(self.flat, self.flat), SMH=(self.flat, self.flat))
        self.bills = {d: study.COSTS for d in self.days}                    # so that cash earns exactly nothing

    def value(self, dips, found, idle, **options):
        return dict(study.account(dips, found, idle, idle, self.bills, fee=0., first=self.days[0], **options))

    def test_a_breakout_is_paid_out_at_the_next_opening(self):
        d, s = self.days, breakout.SHARE
        values = self.value(self.still, {d[5]: [.1], d[8]: [.2, -.1]}, self.flat)
        self.assertEqual((values[d[5]], round(values[d[6]], 9)), (1., round(1+.1*s, 9)))
        self.assertAlmostEqual(values[d[-1]], (1+.1*s)*(1+.1*s))

    def test_the_index_is_kept_and_the_night_is_borrowed(self):
        d, s = self.days, breakout.SHARE
        plain, more = (self.value(self.still, found, self.rising) for found in ({}, {d[-2]: [.1]}))
        self.assertAlmostEqual(plain[d[-1]]/plain[d[-3]], self.rising[d[-1]][1]/self.rising[d[-3]][1])
        gain = s*.1-s*(study.COSTS+study.LOAN)*3/365
        self.assertAlmostEqual(more[d[-1]]-plain[d[-1]], plain[d[-2]]*gain)
        bills = self.value(self.still, {d[-2]: [.1]}, self.rising, stocks=False)
        self.assertAlmostEqual(bills[d[-1]], 1+s*.1)                        # nothing had to be borrowed

    def test_dips_come_first(self):
        falling = {d: (100., 100.) if i < 40 else (100-3.*(i-39),)*2 for i, d in enumerate(self.days[:44])}
        steps = bounce.follow([falling[d][1] for d in sorted(falling)])
        bought = sorted(falling)[next(i for i, (act, _) in enumerate(steps) if act == "buy")+1]
        flat = {d: (50., 50.) for d in falling}
        both = dict(QQQ=(falling, flat), SMH=(falling, flat))
        values = self.value(both, {bought: [.5]}, flat, share=.5)
        self.assertAlmostEqual(values[max(falling)], 1.)                    # both halves are in dips, nothing is left for the breakout
        values = self.value(both, {bought: [.5]}, flat, share=.4)
        self.assertAlmostEqual(values[max(falling)], 1+.2*.5)               # a fifth is
        values = self.value(both, {bought: [.5]}, flat, share=.25)
        self.assertAlmostEqual(values[max(falling)], 1+breakout.SHARE*.5)


if __name__ == "__main__":
    unittest.main()
