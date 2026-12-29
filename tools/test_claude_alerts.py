"""Offline tests for the opt-in Claude Code event source."""
import io
import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import claude_alerts as alerts
import market
import quiet_hours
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

    def test_adelaide_windows_fallback_and_boundaries(self):
        with patch.object(quiet_hours, "ADELAIDE", None):
            for day, times in (("2026-12-28", ("16:29", "16:30", "20:29", "20:30")),
                               ("2026-06-24", ("17:29", "17:30", "21:29", "21:30"))):
                self.assertEqual([alerts.quiet(at(day, t)) for t in times], [False, True, True, False])
            for day, before, after in (("2026-10-03", "01:59", "03:00"), ("2026-04-04", "02:59", "02:00")):
                self.assertEqual([quiet_hours.adelaide(at(day, t)).strftime("%H:%M") for t in ("16:29", "16:30")],
                                 [before, after])

    def test_preflight_is_clock_only_even_if_dashboard_is_down(self):
        for utc, expected in (("16:30", "quiet"), ("20:30", "allowed")):
            out = io.StringIO()
            with patch("sys.argv", ["alerts", "--can-push"]), patch.object(alerts, "scan") as scan, \
                    patch("time.time", return_value=at("2026-12-28", utc)), redirect_stdout(out):
                self.assertEqual(alerts.main(), 0)
            scan.assert_not_called()
            self.assertEqual(json.loads(out.getvalue()), {"kind": expected})

    def test_no_sleeping_events_outages_or_catchup_on_renewal(self):
        asleep, awake = (at("2026-12-28", x) for x in ("20:29", "20:30"))
        first = alerts.events(snapshot(asleep), asleep)
        self.assertTrue(first)
        self.assertFalse(alerts.events(snapshot(asleep), awake))
        until = alerts.start(self.db, [], asleep)
        def monitor(now, results):
            out = io.StringIO()
            with redirect_stdout(out), patch("time.time", return_value=now), patch("time.sleep"), \
                    patch.object(alerts, "scan", side_effect=results), \
                    patch("time.monotonic", side_effect=[0]+[1, 1]*len(results)+[alerts.SLICE]):
                alerts.listen(self.db, until)
            return [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(monitor(asleep, [OSError()]*3+[({}, first)]), [{"kind":"renew"}])
        after = alerts.events(snapshot(awake), awake)+alerts.events(snapshot(awake, "AMD"), awake)
        emitted, renewal = monitor(awake, [({}, after)])
        self.assertEqual(emitted, dict(kind="signals", items=after[1:]))
        self.assertEqual(renewal, {"kind":"renew"})


if __name__ == "__main__":
    unittest.main()
