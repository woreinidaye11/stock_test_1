"""每个交易日收盘后跑一次：找出正在回踩 21 日线的科技股，写进 today.json，页面最上面那一段就会换成新图。
只用 Python 自带的库。日线来自公开的 GitHub 仓库 jiaren19/market-data，美东 18:00 左右更新。

用法：python3 tools/today.py            写 today.json
      python3 tools/today.py 2026-12-24 看过去某一天会写出什么（只打印，不写）"""
import json, os, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

SOURCE = os.environ.get("KANTU_DATA", "https://raw.githubusercontent.com/jiaren19/market-data/main/data/")
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "today.json")
NY, HOME = ZoneInfo("America/New_York"), ZoneInfo("Australia/Adelaide")  # 页面上的时间用 HOME 这个时区
# 美股休市和只开半天的日子，每年年底补一次
SHUT = "2026-12-25 2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 2027-09-06 2027-11-25 2027-12-24".split()
HALF = "2026-12-24 2027-11-26".split()
NAMES = """AAOI AAPL ABNB ACIW ACLS ACMR ADBE ADI ADSK AFRM AGYS AKAM ALAB ALGM ALRM AMAT AMD AMKR AMPL AMZN ANET APH APLD APP APPF APPN ARM ASML ASX AUR AVGO
AVPT BABA BB BHE BIDU BILI BILL BOX BRZE BSP BSY BZ CAMT CARG CBRS CCC CDNS CHKP CIEN CIFR CLBT CLS COHR COIN CORZ CPNG CRCL CRDO CRM CRUS CRWD CRWV
CSCO CSQR CVLT DASH DBX DDOG DELL DIOD DOCN DOCS DOCU DOX DSGX DT DUOL EBAY ENTG ERIC ESTC FFIV FIG FLEX FN FORM FROG FRSH FSLY FTNT GDDY GDS GEN GFS
GLBE GLW GOOG GRND GTLB GWRE HOOD HPE HPQ HUBS HUT IBM INFQ INTA INTC INTU IONQ IOT IPGP IREN JBL JD JOYY KEYS KLAC KLIC KVYO LASR LFTO LIF LITE LOGI
LRCX LSCC LUMN LYFT MANH MBLY MCHP MDB MELI META MGNI MKSI MNDY MPWR MRVL MSFT MSI MTCH MTSI MU MXL NAVN NBIS NET NFLX NICE NIQ NOK NOW NTAP NTCT NTES
NTNX NTSK NVDA NVMI NXPI OKTA OLED ON ONTO ORCL OTEX P PANW PATH PAYC PCOR PCTY PDD PEGA PENG PI PINS PL PLTR PLXS POWI PTC PYPL QBTS QCOM QLYS QNT
QTWO RBLX RBRK RDDT RGTI RKLB RMBS RNG S SAIL SANM SAP SE SHOP SIMO SITM SKHY SLAB SMCI SMTC SNAP SNDK SNOW SNPS SOFI SPCX SPOT SPSC STM STX SWKS SYNA
TDC TEAM TEM TENB TER TOST TSEM TSLA TSM TTAN TTD TTMI TTWO TWLO TXN TYL U UBER UMC VECO VEEV VERX VIAV VRNS VRSN VRT VSH WDAY WDC WIX WK WULF XYZ YOU
Z ZETA ZM ZS""".split()


def bars(name):
    """[(日期, 开, 高, 低, 收, 量)]，只取最近一年多"""
    text, url = "", SOURCE + name + ".csv"
    for wait in (1, 3, 8):
        try:
            if "://" not in SOURCE: text = open(url).read(); break
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=-32000"}), timeout=30) as r: text = r.read().decode(); break
        except urllib.error.HTTPError as e:
            if e.code == 404: return []
            if e.code == 416:
                try: text = urllib.request.urlopen(url, timeout=30).read().decode(); break
                except OSError: pass
        except OSError:
            if "://" not in SOURCE: return []
        time.sleep(wait)
    out = []
    for row in text.split("\n"):
        x = row.strip().split(",")
        try: r = (x[0], *map(float, x[1:5]), float(x[6] or 0))
        except (ValueError, IndexError): continue
        if len(r[0]) == 10 and r[0][4] == "-" and min(r[1:5]) > 0: out.append(r)
    return sorted(out)[-330:]


def line(c, n):
    """n 日均线，越近的日子越重（EMA）"""
    out = [c[0]]
    for v in c[1:]: out.append(out[-1] + (v - out[-1]) * 2 / (n + 1))
    return out


def study(b):
    c = [r[4] for r in b]; return b, c, line(c, 10), line(c, 21), line(c, 50)


def fit(s, i):
    """这一天算不算回踩：None 不算；"look" 三条都符合；"soon" 还没收上去"""
    b, c, e10, e21, e50 = s
    if i < 130: return None
    _, o, h, l, x, _ = b[i]; g = [c[i] / c[i - k] - 1 for k in (21, 63, 126)]
    if max(g) < .3 or x < 5 or not e10[i] > e21[i] > e50[i]: return None                       # 够强，三条线从上往下排好
    top = max(range(i - 20, i + 1), key=lambda k: (c[k], k)); w = b[i - 19:i + 1]; swing = sum(r[2] / r[3] - 1 for r in w) / 20
    if not 3 <= i - top <= 10 or l > e21[i] * 1.005: return None                                # 从高点下来 3 到 10 天，最低价碰到 21 日线
    if swing < .05 or sum(r[4] * r[5] for r in w) / 20 < 5e7: return None                       # 平均一天晃 5% 以上，每天成交 5000 万美元以上
    return dict(k="look" if x > e21[i] and x > o else "soon", t=round(h, 2), s=round(l, 2), g=[round(100 * z) for z in g], ago=i - top, adr=round(100 * swing, 1))


def shut(d): return d.weekday() > 4 or f"{d}" in SHUT


def after(d):
    d += timedelta(1)
    while shut(d): d += timedelta(1)
    return d


def main(want=None):
    with ThreadPoolExecutor(16) as pool: B = {n: b for n, b in zip(NAMES, pool.map(bars, NAMES)) if len(b) > 130}
    if want: B = {n: b for n, b in ((n, [r for r in b if r[0] <= want]) for n, b in B.items()) if len(b) > 130}
    days = [b[-1][0] for b in B.values()]
    if not days: sys.exit("日线没下载到，这次不换。")
    day = max(set(days), key=lambda d: (days.count(d), d)); S = {n: study(b) for n, b in B.items() if b[-1][0] == day}
    if len(S) < .8 * len(NAMES): return print(f"{day} 的日线只到了 {len(S)} 只，等下次再换。")
    found = {n: z for n, s in S.items() if (z := fit(s, len(s[0]) - 1))}
    # 连今天在内，三个交易日里一共有几次收上去的回踩
    group = sum(bool((z := fit(s, len(s[0]) - 1 - k)) and z["k"] == "look") for s in S.values() for k in range(3))
    order = sorted(found, key=lambda n: -max(found[n]["g"])); pick = lambda kind: [dict(n=n, **{k: v for k, v in found[n].items() if k != "k"}) for n in order if found[n]["k"] == kind]
    look, soon = pick("look")[:8], pick("soon")[:6]
    night = after(date.fromisoformat(day)); at = lambda h, m: datetime(night.year, night.month, night.day, h, m, tzinfo=NY).astimezone(HOME)
    charts = {}
    for z in look + soon:
        b, _, e10, e21, _ = S[z["n"]]; f = lambda x: [float(f"{v:.6g}") if v >= 1000 else round(v, 2) for v in x[-60:]]
        charts[z["n"]] = dict(d=[r[0] for r in b[-60:]], **{k: f([r[i] for r in b]) for i, k in enumerate("ohlc", 1)}, v=[round(r[5] / 1000) for r in b[-60:]], e10=f(e10), e21=f(e21))
    data = dict(day=day, open=f"{at(9, 30):%Y-%m-%d %H:%M}", end=f"{at(13 if f'{night}' in HALF else 16, 0):%H:%M}", group=group, buy=[], hold=[], look=look, soon=soon, note=[], k=charts)
    print(f"{day}：看了 {len(S)} 只，收上去的 {' '.join(z['n'] for z in look) or '没有'}，还没收上去的 {' '.join(z['n'] for z in soon) or '没有'}，三天里 {group} 次")
    if want: return data
    try: old = json.load(open(OUT, encoding="utf-8"))["day"]
    except (OSError, ValueError, KeyError): old = ""
    if day < old: return print(f"手上的 {old} 更新，不换。")
    with open(OUT, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    return data


if __name__ == "__main__": main(*sys.argv[1:2])
