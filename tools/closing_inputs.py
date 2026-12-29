"""Build local, deduplicated 15:30 snapshots for closing_all.py. No network or account access."""
import argparse
import csv
from datetime import date
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import market
import vwap_data
import vwap_study as vw

ROOT = vwap_data.ROOT.parent
OUTPUT = ROOT / "vwap" / "closing-inputs.csv"
FIELDS = ("group step symbol day bar_open bar_close volume open_price vwap entry later leave last "
          "at_1535 at_1555 source").split()


def calendar(root, until):
    with (root/"vwap/daily/QQQ.json").open(encoding="utf-8") as f:
        days = sorted(x[0] for x in json.load(f) if x[0] <= until)
    for previous, day in zip([None]+days, days):
        if day not in vw.HALF:
            yield day, previous, market.session(date.fromisoformat(day))[0]


def cached_rows(root, archive):
    """All timestamps refer to bar starts. SQLite alone labels completed bars by their end."""
    path = root/"watch-bars.sqlite3"
    if path.exists():
        con = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
        try:
            for k, frame, stamp, *bar in con.execute(
                "SELECT symbol,frame,stamp,o,h,l,c,v FROM bars WHERE phase='regular' "
                "AND frame IN ('1m','5m') AND kind='feed' AND v>0"
            ):
                step = int(frame[:-1])
                yield "watch-db", step, k, stamp-step*60, *bar
        finally:
            con.close()
    groups = [(root/"daytrade","*.json",5), (root/"watching","*-5m.json",5),
              (root/"watching","*-1h.json",60)]
    if archive:
        groups += [(archive/"live/hist",f"*.{step}m.json",step) for step in (1,5,60)]
        groups += [(archive/"watch/yahoo","*-5m.json",5),(archive/"watch/yahoo","*-1h.json",60)]
    for folder, pattern, width in groups:
        for path in sorted(folder.glob(pattern)):
            ticker = path.stem.split(".")[0].split("-")[0]
            with path.open(encoding="utf-8") as f:
                payload = json.load(f)
            for bar in payload["rows"] if isinstance(payload,dict) else payload:
                if len(bar)==6 and all(x is not None for x in bar):
                    yield folder.name, width, ticker, *bar


def time_query(raw):
    return f"""SELECT source, step, k, d, ((t-opening)//60)::INT m, o,h,l,c,v
        FROM ({raw}) x JOIN cal ON to_timestamp(t)::DATE=cal.d
        WHERE (t-opening) % (60*step)=0 AND t>=opening AND t<opening+23400"""


def csv_source(width, suffix=""):
    # Tickers are taken only from the basename. Support either path separator.
    return time_query(f"""SELECT 'csv' AS source, {width} step,
        replace(regexp_extract(replace(filename,chr(92),'/'),'/([^/]+)[.]csv$',1),'{suffix}','') k,
        t,o,h,l,c,v FROM read_csv(?, header=false,filename=true,
        columns={{'t':'BIGINT','o':'DOUBLE','h':'DOUBLE','l':'DOUBLE','c':'DOUBLE','v':'DOUBLE'}})""")


def sources(root, archive, cache):
    for folder, width in [(root/"vwap",1),(root/"vwap/1m",1),(root/"vwap/5m",5)]:
        paths = [str(p.resolve()) for p in sorted(folder.glob("*.csv"))
                 if p.stem in (*vwap_data.ETF,*vwap_data.CHIPS,"NQ")]
        if paths:
            yield "vwap", csv_source(width), [paths]
    yield "local", time_query("""SELECT * FROM read_csv(?, header=false,
        columns={'source':'VARCHAR','step':'INTEGER','k':'VARCHAR','t':'BIGINT','o':'DOUBLE',
                 'h':'DOUBLE','l':'DOUBLE','c':'DOUBLE','v':'DOUBLE'})"""), [str(cache)]
    files = [p.resolve().as_posix() for p in sorted((root/"watching").glob("*.csv"))]
    if files:
        yield "watching", """SELECT 'watching' AS source,1 step,
            regexp_extract(replace(filename,chr(92),'/'),'/([^/]+)[.]csv$',1) k,d,m,o,h,l,c,v
            FROM read_csv(?, filename=true,header=false,columns={'d':'DATE','m':'INTEGER',
            'o':'DOUBLE','h':'DOUBLE','l':'DOUBLE','c':'DOUBLE','v':'DOUBLE'}) JOIN cal USING(d)""",[files]
    if not archive:
        return
    for folder in ("watch/soxl","watch/other","v37/labu"):
        if any((archive/folder).glob("*.parquet")):
            yield folder, """SELECT 'archive' AS source,1 step,k,d,
                hour(q)*60+minute(q)-570 m,o,h,l,c,v FROM read_parquet(?)
                JOIN cal ON q::DATE=cal.d WHERE second(q)=0""", [(archive/folder/"*.parquet").as_posix()]
    if any((archive/"live/long").glob("*.parquet")):
        yield "long", time_query("""SELECT 'long' AS source,1 step,ticker k,t,o,h,l,c,v
            FROM read_parquet(?)"""),[(archive/"live/long/*.parquet").as_posix()]
    for folder,width,suffix in (("data/5m",5,""),("week",1,"_1m"),("week",5,"_5m"),
                                ("data/60m",60,""),("holding",60,"-60m"),
                                ("data/60m-out",60,"")):
        paths = [p.resolve().as_posix() for p in sorted((archive/folder).glob("*"+suffix+".csv"))]
        if paths:
            yield folder,csv_source(width,suffix),[paths]
    if any((archive/"hot").glob("*.min.parquet")):
        # The archived selection includes full-day movers. Re-qualify using only data through 15:29.
        yield "hot", """WITH bars AS (SELECT 'hot' AS source,1 step,b.k,b.d,m,b.o,b.h,b.l,b.c,b.v,
            p.c AS prev FROM read_parquet(?) b JOIN cal ON b.d=cal.d
            JOIN read_parquet(?) p ON p.k=b.k AND p.d=cal.prior WHERE p.c>=0.30)
            SELECT * EXCLUDE(prev) FROM bars
            WINDOW w AS (PARTITION BY k,d)
            QUALIFY max(h) FILTER (WHERE m<360) OVER w >= 1.15*prev
              AND sum(c*v) FILTER (WHERE m<360) OVER w >= 5000000""", [
                (archive/"hot/*.min.parquet").as_posix(),(archive/"hot/*.day.parquet").as_posix()]


def summarize(db, sql, params):
    """Do not use an incomplete signal, duplicate timestamp, or partial VWAP."""
    return db.execute(f"""WITH x AS ({sql}), raw AS (
        SELECT *,count(*) OVER (PARTITION BY source,k,d,step,m) n
        FROM x WHERE m>=0 AND m<390 AND m%step=0
    ), valid AS (
        SELECT * FROM raw WHERE n=1 AND v>0 AND l>0 AND l<=least(o,c)
        AND greatest(o,c)<=h AND isfinite(v+h+l+o+c)
    )
    SELECT step,k,d::VARCHAR,
        CASE WHEN count(*) FILTER (WHERE m>=IF(step=60,300,355) AND m<360)=IF(step=1,5,1)
             THEN max(o) FILTER (WHERE m=IF(step=60,300,355)) END,
        max(c) FILTER (WHERE m=360-step),
        sum(v) FILTER (WHERE m>=IF(step=60,300,355) AND m<360),
        max(o) FILTER (WHERE m=0),
        CASE WHEN count(*) FILTER (WHERE m<360)=360//step
             THEN sum((h+l+c)*v) FILTER (WHERE m<360)/(3*sum(v) FILTER (WHERE m<360)) END,
        max(o) FILTER (WHERE m=IF(step=60,360,360+step)),
        max(o) FILTER (WHERE m=360+2*step),
        max(IF(step=60,c,o)) FILTER (WHERE m=IF(step=60,360,390-step)),
        max(c) FILTER (WHERE m=IF(step=60,360,390-step)),
        max(o) FILTER (WHERE m=365),max(o) FILTER (WHERE m=385),source
    FROM valid GROUP BY source,step,k,d
    HAVING count(*) FILTER (WHERE m>=300)>0 ORDER BY source,step,k,d""", params).fetchall()


def build(root, archive, until, output):
    db = vwap_data.connection()
    db.execute("SET memory_limit='1400MB'")
    db.execute("CREATE TEMP TABLE cal (d DATE,prior DATE,opening BIGINT)")
    db.executemany("INSERT INTO cal VALUES (?,?,?)",list(calendar(root,until)))
    rows = {}
    with TemporaryDirectory() as tmp:
        cache = Path(tmp)/"bars.csv"
        with cache.open("w",encoding="utf-8",newline="") as f:
            csv.writer(f).writerows(cached_rows(root,archive))
        for name, sql, args in sources(root,archive,cache):
            if name=="local" and not cache.stat().st_size:
                continue
            for *row, src in summarize(db,sql,args):
                group = "hot" if name=="hot" else "main"
                key = (group,*row[:3])
                # Fixed input priority; never pick a source based on future returns.
                rows.setdefault(key, (group,*row,src if name=="local" else name))
            print(name,len(rows),flush=True)
    db.close()
    output.parent.mkdir(exist_ok=True,parents=True)
    with output.open("w",encoding="utf-8",newline="") as f:
        writer = csv.writer(f,lineterminator="\n")
        writer.writerow(FIELDS)
        writer.writerows(rows[key] for key in sorted(rows))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,help="Optional directory of previously saved US research bars")
    parser.add_argument("--until",default="2026-12-28",type=date.fromisoformat)
    parser.add_argument("--output",type=Path,default=OUTPUT)
    args=parser.parse_args()
    build(ROOT,args.archive,str(args.until),args.output)
