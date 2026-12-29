"""The count of rising stocks with made-up files and days. No network."""
from datetime import date
import json
import struct
import unittest
from unittest.mock import patch

import breadth
import claude_alerts
import double_study
import market
import today


def excel(rows, sheet=b"A"):
    """An Excel 97 file with one sheet. A row is a list of cells, None leaves one out."""
    record = lambda kind, data: struct.pack("<HH", kind, len(data))+data
    whole, body = lambda n: struct.pack("<Hi", 0, n << 2 | 2), b""
    for r, cells in enumerate(rows):
        if all(isinstance(c, int) for c in cells):                          # packed side by side, as in the real file
            body += record(0xBD, struct.pack("<HH", r, 0)+b"".join(map(whole, cells))+struct.pack("<H", len(cells)-1))
            continue
        for c, value in enumerate(cells):
            if isinstance(value, int):
                body += record(0x27E, struct.pack("<HH", r, c)+whole(value))
            elif value is not None:
                body += record(0x203, struct.pack("<HHHd", r, c, 0, value))
    start, opening, end = 0, record(0x809, b"\0"*16), record(0x0A, b"")
    name = record(0x85, struct.pack("<IH", len(opening)+12+len(sheet)+len(end), 0)+bytes([len(sheet), 0])+sheet)
    book = opening+name+end+opening+body+end
    book += b"\0"*(-len(book) % 512)
    sectors = len(book)//512
    entry = lambda title, first, size: title.encode("utf-16le").ljust(64, b"\0")+struct.pack("<H", 2*len(title)+2)+b"\0"*50+struct.pack("<iI", first, size)+b"\0"*4
    folder = (entry("Root Entry", -2, 0)+entry("Workbook", 0, len(book))).ljust(512, b"\0")
    following = [*range(1, sectors), -2, -2, -3]                            # the book, the folder, this table
    head = bytearray(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1".ljust(512, b"\0"))
    struct.pack_into("<H", head, 30, 9)
    struct.pack_into("<i", head, 48, sectors)
    struct.pack_into("<109i", head, 76, sectors+1, *[-1]*108)
    return bytes(head)+book+folder+struct.pack("<128i", *following, *[-1]*(128-len(following)))


def sessions(n, first=date(2026, 9, 1)):
    days, d = [], first
    while len(days) < n:
        if not today.shut(d):
            days.append(d)
        d = today.after(d)
    return days


def table(parts, days=None):
    """Rows of the file for these parts of 2,000 stocks that rose."""
    days = days or sessions(len(parts))
    return [[None, 1., 2.], *([(d-date(1899, 12, 30)).days, round(2000*p), 2000-round(2000*p)] for d, p in zip(days, parts))]


CALM = [.5]*60
FALL = [.15, .15]                   # the ten-day average goes from .5 to .385
RISE = [.8]*8


class FileTests(unittest.TestCase):
    def test_the_numbers_of_an_old_excel_file(self):
        found = breadth.numbers(excel([[1, 2, 3], [None, 2.5, None], [46384., 7, -4]]))
        self.assertEqual(found, {(0, 0): 1, (0, 1): 2, (0, 2): 3, (1, 1): 2.5, (2, 0): 46384, (2, 1): 7, (2, 2): -4})
        for bad in (b"", b"<html>", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"+b"\0"*600):
            with self.assertRaises((ValueError, struct.error, IndexError)):
                breadth.numbers(bad)

    def test_the_part_that_rose(self):
        rows = table([*CALM, .8, .25])
        rows.append([rows[-1][0]+1, None, None])                            # a day still to come
        found = breadth.shares(excel(rows))
        self.assertEqual((len(found), found[0], [p for _, p in found[-2:]]), (62, ("2026-09-01", .5), [.8, .25]))

    def test_gaps_and_thin_days_are_refused(self):
        days = sessions(63)
        with self.assertRaises(ValueError):
            breadth.shares(excel(table([.5]*62, days[:30]+days[31:])))
        with self.assertRaises(ValueError):
            breadth.shares(excel(table(CALM)[:-1]+[[(days[59]-date(1899, 12, 30)).days, 300, 200]]))
        with self.assertRaises(ValueError):
            breadth.shares(excel(table([.5]*30)))


class SignalTests(unittest.TestCase):
    def read(self, parts):
        return breadth.reading([(str(d), p) for d, p in zip(sessions(len(parts)), parts)])

    def test_nothing_special(self):
        now = self.read(CALM)
        self.assertEqual((now["average"], now["left"], now["fired"], now["fresh"], now["wait"]), (.5, 0, None, False, False))
        json.dumps(now, allow_nan=False)

    def test_from_nearly_all_falling_to_nearly_all_rising(self):
        days = list(map(str, sessions(90)))
        now = self.read(CALM+FALL)
        self.assertEqual((now["low"], now["left"], now["until"]), (days[61], breadth.WINDOW, days[71]))
        self.assertEqual(now["look"], market.session(date.fromisoformat(days[71]))[1]+breadth.COUNTED)
        fired = next(n for n in range(1, 9) if self.read(CALM+FALL+RISE[:n])["fired"])
        now = self.read(CALM+FALL+RISE[:fired])
        self.assertEqual((now["fired"], now["age"], now["fresh"], now["left"], now["wait"]), (days[61+fired], 0, True, 0, False))
        later = CALM+FALL+RISE[:fired]+[.6]*breadth.FRESH
        self.assertEqual([self.read(later[:len(later)-k])["fresh"] for k in range(breadth.FRESH, -1, -1)], [True]*breadth.FRESH+[False])
        slips = CALM+FALL+RISE[:fired]+[.3, .9, .9]                         # under the mark for a day and back is no second signal
        self.assertEqual((self.read(slips)["fired"], self.read(slips)["age"]), (days[61+fired], 3))

    def test_too_slow_does_not_count(self):
        slow = CALM+FALL+[.58]*breadth.WINDOW
        self.assertEqual((self.read(slow[:-1])["left"], self.read(slow)["left"], self.read(slow)["until"]), (1, 0, None))
        self.assertIsNone(self.read(slow+[.99]*3)["fired"])

    def test_what_each_day_still_needs(self):
        so_far = CALM+FALL+[.65]*7
        now = self.read(so_far)
        self.assertEqual((now["left"], now["wait"]), (3, True))
        self.assertEqual(self.read(so_far+[now["need"]+.002]*3)["age"], 0)
        self.assertIsNone(self.read(so_far+[now["need"]-.002]*3)["fired"])
        self.assertFalse(self.read(CALM+FALL+[.5]*8)["wait"])               # out of reach

    def test_the_days_of_the_study_are_sessions_in_order(self):
        self.assertEqual(list(breadth.PAST), sorted(set(breadth.PAST)))
        self.assertTrue(all(date.fromisoformat(d).weekday() < 5 for d in breadth.PAST))


class ServiceTests(unittest.TestCase):
    def test_it_asks_until_the_day_is_there(self):
        days, service, calls = list(map(str, sessions(62))), breadth.Breadth(), []
        files = [excel(table([.5]*60)), OSError("busy"), excel(table([.5]*61)), excel(table([.5]*62))]

        def read():
            calls.append(1)
            if isinstance(files[0], Exception):
                raise files.pop(0)
            return files.pop(0)
        with patch.object(breadth, "read", read):
            self.assertTrue(service.step(1000, days[60]))                   # the day before is there, today is not
            self.assertEqual(service.now["day"], days[59])
            self.assertFalse(service.step(1000+breadth.AGAIN-1, days[60]))
            with self.assertLogs(level="WARNING"):
                self.assertFalse(service.step(1000+breadth.AGAIN, days[60]))
            self.assertEqual(service.now["day"], days[59])                  # what was known stays
            self.assertTrue(service.step(1000+2*breadth.AGAIN, days[60]))
            self.assertFalse(service.step(1000+9*breadth.AGAIN, days[60]))
            self.assertEqual(len(calls), 3)
            self.assertTrue(service.step(1000+9*breadth.AGAIN, days[61]))

    def test_the_phone_hears_of_it_once(self):
        now = market.session(date(2026, 12, 28))[1]+7200                    # two hours after a close
        board = dict(clock=market.market_clock(now), quotes=[], double=dict(signal=dict(fresh=True, age=0, fired="2026-12-28")))
        self.assertEqual(claude_alerts.events(board, now), [dict(symbol="NYSE", event="broad_rise", phase="close", et="2026-12-28")])
        for signal in (None, dict(fresh=False, age=None), dict(fresh=True, age=1, fired="2026-12-24")):
            self.assertEqual(claude_alerts.events(dict(board, double=dict(signal=signal)), now), [])


class StudyTests(unittest.TestCase):
    def test_the_signal_days_of_a_market(self):
        days = [str(d) for d in (date.fromordinal(n) for n in range(date(2007, 1, 1).toordinal(), date(2009, 6, 1).toordinal())) if d.weekday() < 5]
        fake = type("Fake", (), dict(days=days))()
        found = double_study.signals([fake], lambda m, i: True)
        self.assertEqual([days[i] for _, i in found], ["2009-03-18"])
        self.assertEqual(double_study.signals([fake], lambda m, i: True, 2)[0][1], found[0][1]+2)
        self.assertEqual(double_study.signals([fake], lambda m, i: False), [])


if __name__ == "__main__":
    unittest.main()
