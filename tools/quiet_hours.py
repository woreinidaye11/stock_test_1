"""Kantu owner's local clock, independent of the PC, browser and New York time zones."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    ADELAIDE = ZoneInfo("Australia/Adelaide")
except ZoneInfoNotFoundError:  # Windows without the optional tzdata package
    ADELAIDE = None

STANDARD = timezone(timedelta(hours=9, minutes=30))
SUMMER = timezone(timedelta(hours=10, minutes=30))


def adelaide(stamp):
    if ADELAIDE is not None:
        return datetime.fromtimestamp(stamp, ADELAIDE)
    # South Australia since 2008. Both switches occur at 02:00 standard time
    # on the first Sunday. In April that is 03:00 on the daylight clock.
    local = datetime.fromtimestamp(stamp, STANDARD)

    def change(month):
        first = datetime(local.year, month, 1, 2, tzinfo=STANDARD)
        return first + timedelta(days=6-first.weekday())

    return local if change(4) <= local < change(10) else local.astimezone(SUMMER)


def quiet(stamp):
    """No notification from 03:00 inclusive until 07:00 Adelaide time."""
    return 3 <= adelaide(stamp).hour < 7
