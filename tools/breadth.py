"""How many New York stocks rise, and the rare turn that Martin Zweig described.

The part of the moving stocks that rose is averaged over ten sessions. When that average goes from under 40% to over 61.5% within
ten sessions, almost everything was sold and then almost everything is bought. It happened 14 times from 1971 to 2025, and it was
the best time for the bold trade of double.py: tools/double_study.py replays it, docs/double.md tells the rest.

The counts come from a spreadsheet that McClellan Financial Publications renews some two hours after every close. It is an old
Excel file, so the reader below takes just the numbers of its first sheet.
"""
from datetime import date, timedelta
import http.client
import logging
import struct
import urllib.request

import market
import today

URL = "https://www.mcoscillator.com/data/osc_data/OSC-DATA.xls"
LOW, HIGH, WINDOW, SPAN = .40, .615, 10, 10
ENOUGH = 40                         # sessions after which the average no longer depends on where it began
ISSUES = 1500                       # fewer stocks that moved on a day mean a damaged row
FRESH = 5                           # sessions after the signal in which buying was about as good as at once
SOON, LIKELY = 3, .8                # worth waiting for: at most this many sessions, each with at most this part of the stocks rising
AGAIN = 1800
COUNTED = 9000                      # seconds after a close until the counts of the day are here
# Until 2019 from the daily counts at unicorn.us.com/advdec, the last three as listed at thetrading.tools/zweig-breadth-thrust
PAST = ("1971-12-03", "1974-10-10", "1975-01-03", "1982-08-20", "1984-08-03", "2004-05-25", "2009-03-18", "2011-10-14", "2013-10-18",
        "2015-10-08", "2019-01-07", "2023-03-31", "2023-11-03", "2025-04-24")


def numbers(data):
    """(row, column) -> number on the first sheet of an Excel 97 file"""
    if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("not an Excel 97 file")
    size = 1 << struct.unpack_from("<H", data, 30)[0]
    sector = lambda n: data[size*(n+1):size*(n+2)]
    following = [n for s in struct.unpack_from("<109i", data, 76) if s >= 0 for n in struct.unpack(f"<{size//4}i", sector(s))]

    def stream(n):
        parts = []
        while n >= 0:
            if len(parts) > len(following):
                raise ValueError("the file runs in circles")
            parts.append(sector(n))
            n = following[n]
        return b"".join(parts)

    folder = stream(struct.unpack_from("<i", data, 48)[0])
    book = next((stream(struct.unpack_from("<i", folder, i+116)[0]) for i in range(0, len(folder), 128) if folder[i:i+18] == "Workbook\0".encode("utf-16le")), None)
    if book is None:
        raise ValueError("no workbook in the file")

    def records(at):
        while True:
            kind, length = struct.unpack_from("<HH", book, at)
            if kind == 0x0A:
                return
            yield kind, book[at+4:at+4+length]
            at += 4+length

    def short(value):                                   # a number packed into four bytes
        number = value >> 2 if value & 2 else struct.unpack("<d", struct.pack("<II", 0, value & 0xFFFFFFFC))[0]
        return number/100 if value & 1 else number

    first = next((struct.unpack_from("<I", x)[0] for kind, x in records(0) if kind == 0x85), None)
    if first is None:
        raise ValueError("no sheet in the file")
    cells = {}
    for kind, x in records(first):
        if kind == 0x203:
            row, column = struct.unpack_from("<HH", x)
            cells[row, column] = struct.unpack_from("<d", x, 6)[0]
        elif kind == 0x27E:
            row, column, _, value = struct.unpack("<HHHi", x)
            cells[row, column] = short(value)
        elif kind == 0xBD:                              # several of them side by side
            row, column = struct.unpack_from("<HH", x)
            for i in range(4, len(x)-2, 6):
                cells[row, column+(i-4)//6] = short(struct.unpack_from("<i", x, i+2)[0])
    return cells


def shares(data):
    """[(day, part of the stocks that moved which rose)], every session once"""
    cells, rows = numbers(data), []
    for row in sorted({r for r, _ in cells}):
        serial, up, down = (cells.get((row, c)) for c in range(3))
        if None in (serial, up, down) or not 40000 < serial < 80000:        # headings, and days still to come
            continue
        if min(up, down) < 0 or up+down < ISSUES:
            raise ValueError("a day with too few stocks")
        rows.append((str(date(1899, 12, 30)+timedelta(int(serial))), up/(up+down)))
    last = [d for d, _ in rows[-ENOUGH-WINDOW:]]
    if len(rows) < ENOUGH+WINDOW or any(str(today.after(date.fromisoformat(a))) != b for a, b in zip(last, last[1:])):
        raise ValueError("sessions are missing")
    return rows


def reading(rows):
    """Where the average stands. left counts the sessions in which the signal can still come, need is the part of rising stocks each of them takes."""
    average, line = rows[0][1], []
    for _, share in rows:
        average += (share-average)*2/(SPAN+1)
        line.append(average)
    days, end = [d for d, _ in rows], len(rows)-1
    fired = None
    for i in range(ENOUGH, end+1):
        if line[i] >= HIGH > line[i-1] and min(line[i-WINDOW:i]) < LOW and (fired is None or i-fired > WINDOW):      # not when it only slips back and returns
            fired = i
    lows = [i for i in range(max(ENOUGH, end-WINDOW+1), end+1) if line[i] < LOW and (fired is None or i > fired)]
    result = dict(day=days[-1], average=round(average, 4), goal=HIGH, low=None, left=0, until=None, need=None, look=None, wait=False,
                  fired=None, age=None, fresh=False)
    if fired is not None:
        result.update(fired=days[fired], age=end-fired, fresh=end-fired < FRESH)
    if lows:
        left = WINDOW-(end-lows[-1])
        kept, until = (1-2/(SPAN+1))**left, date.fromisoformat(days[-1])
        for _ in range(left):
            until = today.after(until)
        need = (HIGH-average*kept)/(1-kept)
        result.update(low=days[lows[-1]], left=left, until=str(until), need=round(need, 3), look=market.session(until)[1]+COUNTED, wait=left <= SOON and need < LIKELY)
    return result


def read():
    with urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
        return r.read(5_000_000)


class Breadth:
    """The counts of the last session. They come late, so it asks every half hour until the day is there."""
    def __init__(self):
        self.now, self.again = None, 0

    def step(self, now, day):
        """Returns whether there is something new to show."""
        if self.now and self.now["day"] >= day or now < self.again:
            return False
        self.again = now+AGAIN
        try:
            fresh = reading([r for r in shares(read()) if r[0] <= day])
        except (OSError, http.client.HTTPException, ValueError, struct.error, IndexError) as exc:
            logging.warning("The counts of rising stocks were not read: %s", exc)
            return False
        changed, self.now = fresh != self.now, fresh
        return changed
