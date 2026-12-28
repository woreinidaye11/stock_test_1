"""Offline tests for the opt-in Claude Code event source."""
import io
import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import claude_alerts as alerts
import market
import today
from test_live import at


def snapshot(now, symbol="SOXL"):
    clock = market.market_clock(now)
    quote = dict(symbol=symbol, stale=False, price=57, asOf=now, day=clock["day"])
    detail = dict(quote, m5=1, m30=2, minutes=[[now-60*i] for i in reversed(range(31))], vwap=56)
    return dict(clock=clock, selected=symbol, quotes=[quote], detail=detail,
                mobile="PRIVATE", observation=dict(target=clock["day"], state="hit"))


momentum_on = patch.object(alerts, "MOMENTUM_ALERTS", True)


class AlertsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        alerts.initialize(self.db)
        self.now = at("2026-12-28", "16:00")

    def test_momentum_alerts_are_off_by_default(self):
        self.assertFalse(alerts.MOMENTUM_ALERTS)
        board = snapshot(self.now)
        self.assertEqual([m["event"] for m in alerts.events(board, self.now)], ["hit"])
        board["observation"] = None
        self.assertEqual(alerts.events(board, self.now), [])

    def test_a_list_enlarged_by_the_plan_is_watched_as_a_whole(self):
        names = [n for n in today.NAMES if n != "SOXL"][:27]
        board = snapshot(self.now)
        board["quotes"] += [dict(board["quotes"][0], symbol=n) for n in names]
        with patch.object(alerts, "get_board", side_effect=lambda name="": dict(board, selected=name or "SOXL")), patch("time.time", return_value=self.now):
            info, _ = alerts.scan()
        self.assertEqual(info["symbols"], 28)

    @momentum_on
    def test_regular_events_are_filtered_and_minimal(self):
        board = snapshot(self.now)
        messages = alerts.events(board, self.now)
        self.assertEqual([m["event"] for m in messages], ["hit", "momentum_up"])
        self.assertEqual(messages[0], dict(symbol="SOXL", event="hit", phase="regular",
                                           price=57, et="2026-12-28 11:00"))
        self.assertNotIn("PRIVATE", json.dumps(messages))
        board["detail"].update(m5=-1, m30=-1, vwap=59)
        board["observation"]["state"] = "both"
        self.assertEqual([m["event"] for m in alerts.events(board, self.now)], ["both","momentum_down"])
        self.assertEqual(alerts.events(board, self.now+121), [])
        board["quotes"][0]["error"] = "cached"
        self.assertEqual(alerts.events(board, self.now), [])

    @momentum_on
    def test_minute_continuity_and_missing_volume(self):
        board = snapshot(self.now)
        board["observation"] = None
        board["detail"]["minutes"][3][0] += 60
        self.assertEqual(alerts.events(board, self.now), [])
        board["detail"]["minutes"][3][0] -= 60
        board["detail"]["vwap"] = None
        self.assertEqual(alerts.events(board, self.now), [])

    def test_extended_hours_are_fresh_and_separate(self):
        for utc, phase, et in [("2026-12-28T01:03", "night", "2026-12-27 20:03"),
                               ("2026-12-28T09:10", "pre", "2026-12-28 04:10"),
                               ("2026-12-29T00:30", "post", "2026-12-28 19:30"),
                               ("2027-03-15T00:30", "night", "2027-03-14 20:30")]:
            t = at(*utc.split("T"))
            board = snapshot(t, "NVDA")
            outer = dict(phase=phase, price=52, change=-2, asOf=t, late=False)
            board["quotes"][0]["outer"] = outer
            self.assertEqual(alerts.events(board, t), [
                dict(symbol="NVDA", event="extended_down", phase=phase, price=52, et=et)])
            outer["late"] = True
            self.assertEqual(alerts.events(board, t), [])
            outer.update(late=False, change=1.99)
            self.assertEqual(alerts.events(board, t), [])
            outer.update(change=5, asOf=t-900)
            self.assertEqual(alerts.events(board, t), [])

    def test_chip_etfs_need_six_percent_outside_regular_hours(self):
        t = at("2026-12-28", "09:10")
        for name in ("SOXL", "SOXS"):
            board = snapshot(t, name)
            outer = dict(phase="pre", price=52, change=-5.99, asOf=t, late=False)
            board["quotes"][0]["outer"] = outer
            self.assertEqual(alerts.events(board, t), [])
            outer["change"] = 6
            self.assertEqual([m["event"] for m in alerts.events(board, t)], ["extended_up"])
            outer["change"] = -6.5
            self.assertEqual([m["event"] for m in alerts.events(board, t)], ["extended_down"])
        board = snapshot(t, "TQQQ")
        board["quotes"][0]["outer"] = dict(phase="pre", price=52, change=2, asOf=t, late=False)
        self.assertEqual([m["event"] for m in alerts.events(board, t)], ["extended_up"])

    @momentum_on
    def test_no_catchup_or_duplicate_after_renewal(self):
        items = alerts.events(snapshot(self.now), self.now)
        until = alerts.start(self.db, items[:1], self.now)
        self.assertEqual(until, self.now + alerts.NIGHT)
        with self.db:
            self.assertEqual(alerts.record(self.db, items), items[1:])
        with self.db:
            self.assertEqual(alerts.record(self.db, items), [])
        out = io.StringIO()
        with redirect_stdout(out), patch.object(alerts.time, "time", return_value=until):
            alerts.listen(self.db, until)
        self.assertEqual(json.loads(out.getvalue()), {"kind":"ended"})

    def test_monitor_outage_recovery_and_cancellation(self):
        t = self.now
        until = alerts.start(self.db, [], t)
        out = io.StringIO()
        def stop_after_four(_):
            if scan.call_count == 4:
                with self.db:
                    self.db.execute("DELETE FROM watch")
        with redirect_stdout(out), patch.object(alerts.time, "time", return_value=t), \
                patch.object(alerts.time, "sleep", side_effect=stop_after_four), \
                patch.object(alerts, "scan", side_effect=[OSError(), OSError(), OSError(),
                                                          ({}, alerts.events(snapshot(t), t))]) as scan:
            alerts.listen(self.db, until)
        self.assertEqual([json.loads(s)["kind"] for s in out.getvalue().splitlines()],
                         ["offline", "online", "signals", "ended"])


if __name__ == "__main__":
    unittest.main()
