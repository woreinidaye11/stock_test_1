"""Optional delayed, read-only BOATS minute bars from Alpaca Market Data."""
import json
import math
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone


class Unavailable(Exception):
    pass


def enabled():
    return bool(os.getenv("APCA_API_KEY_ID") and os.getenv("APCA_API_SECRET_KEY"))


def bars(symbol, clock, now):
    # Only completed minutes at least 15 minutes old. No trading endpoints.
    start = clock["latestNight"]
    end = min(start+8*3600-1, int(now)-16*60)
    if not enabled() or end < start:
        return []
    def iso(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()
    ticker = symbol.replace("-", ".")
    args = urllib.parse.urlencode(dict(symbols=ticker, timeframe="1Min", start=iso(start),
                                      end=iso(end), feed="boats", limit=1000))
    req = urllib.request.Request("https://data.alpaca.markets/v2/stocks/bars?"+args, headers={
        "APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
        "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"]})
    try:
        # A credential-bearing request must not follow a cross-origin redirect.
        client = urllib.request.build_opener(NoRedirect())
        with client.open(req, timeout=6) as res:
            data = json.loads(res.read(1_000_000))
        out = []
        for record in data["bars"].get(ticker, []):
            t = int(datetime.fromisoformat(record["t"].replace("Z","+00:00")).timestamp())
            values = [float(record[k]) for k in ("o","h","l","c","v")]
            if start <= t <= end and all(math.isfinite(x) and x > 0 for x in values):
                out.append((t,*values))
        return out
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        raise Unavailable("Alpaca 隔夜行情不可用，请检查网络和行情权限") from exc


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None
