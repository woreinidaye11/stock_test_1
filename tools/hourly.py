"""Claude phone notifications. Only public ticker data and fixed labels enter the message."""
from datetime import date
import json
import logging
import math
import re
import subprocess
import time

import claude_runner
import luk
import market
from quiet_hours import quiet
import strength

INTERVALS = ("开盘", "盘中")
MARKET_TICKER = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")


def label(day, slot):
    start = market.session(date.fromisoformat(day))[0]
    hour, minute = divmod(570+(slot-start)//60, 60)
    return f"{day[5:]} {hour:02}:{minute:02} ET"


def digest(report, day, slot):
    """Never send free-form report text, holdings, private endpoints or stale prices."""
    stamp = label(day, slot)
    if (report.get("day") != day or report.get("slot") != slot or report.get("kind") not in INTERVALS
            or not slot <= report.get("updated", 0) <= slot+600):
        return f"看图五步 · {stamp} 本轮缺少准时快照，请检查本机看板。"
    rows = [r for r in report.get("rows", []) if MARKET_TICKER.fullmatch(r.get("symbol", ""))
            and type(r.get("change")) in (float, int) and math.isfinite(r["change"])
            and 0 < r.get("stamp", 0) <= report["updated"]+5]
    moves = strength.movers(rows)
    by_symbol = {r["symbol"]: r for r in rows if r.get("stock") and not r.get("lag")}
    lines = [f"看图五步 · {stamp}"]
    for side, name in (("up", "涨"), ("down", "跌")):
        symbols = moves[side]
        if symbols:
            lines.append(name + " " + " ".join(f"{s} {by_symbol[s]['change']:+.1f}%" for s in symbols))
    seen = set(moves["up"]+moves["down"])
    picks = [p["symbol"] for p in report.get("picks", []) if p.get("symbol") in by_symbol and p["symbol"] not in seen]
    if picks:
        lines.append("另看 " + " ".join(picks[:2]))
    # Only the first hourly recap covers the just-finished opening window.
    # Never repeat an earlier pattern as a fresh intraday opportunity.
    study = report.get("luk") or {}
    if (slot == market.session(date.fromisoformat(day))[0]+3600 and not study.get("replay")
            and study.get("finish")==slot and slot <= study.get("through", 0) <= slot+300):
        seen = [r["symbol"]+" "+luk.NAMES[r["pattern"]]+("·优先复核" if r.get("priority") else "")
                for r in study.get("rows", [])
                if r.get("symbol") in by_symbol and r.get("pattern") in luk.NAMES
                and r.get("status") not in ("missing","invalid","extended","cancelled")
                and r.get("state")=="matched" and slot-2400 <= r.get("at",0) <= slot]
        if seen:
            lines.append("首小时复盘 " + "、".join(seen[:2]))
    lines.append("仅观察，行情或延迟" if by_symbol else "暂无有效行情")
    return "｜".join(lines)


def delivery_status(log):
    if "Not sent because" in log:
        return "suppressed"
    if "PushNotification(" not in log:
        return "unverified"
    if "Mobile push requested" in log or "Terminal and mobile notification sent" in log:
        return "requested"
    if "KANTU_MOBILE_FAILED" in log.split("PushNotification(")[-1]:
        return "failed"
    return "unverified"


def send(folder, message):
    """A short-lived Remote Control session. Release only the worker created here."""
    folder.mkdir(parents=True, exist_ok=True)
    cli = claude_runner.executable()
    env = claude_runner.environment()

    def run(*args):
        return subprocess.run([cli, *args], cwd=folder, capture_output=True, env=env, timeout=35,
                              encoding="utf8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    # Claude suppresses phone notifications during an active terminal turn.
    prompt = ("Run only the exact command sleep 125 with a timeout of 140000ms and wait for it to finish. "
              "When it completes, use PushNotification once with this exact public scan result: " + message +
              " No other commands. Only after mobile submission succeeds, respond KANTU_MOBILE_OK. "
              "If the tool reports suppression or failure reply KANTU_MOBILE_FAILED.")
    proc = run("--bg", "--remote-control", "Kantu scan", "--name", "Kantu US hourly scan",
               "--permission-mode", "dontAsk", "--strict-mcp-config", "--tools", "Bash,PushNotification",
               "--allowedTools", "Bash(sleep 125)", "PushNotification", "--", prompt)
    worker = re.search(r"claude attach ([a-f0-9]{8,32})\b", proc.stdout)
    if proc.returncode or not worker:
        return "failed"
    ident = worker.group(1)
    try:
        time.sleep(125)
        for _ in range(18):
            logs = run("logs", ident)
            state = delivery_status(re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", logs.stdout))
            if state != "unverified":
                return state
            time.sleep(6)
        return "unverified"
    finally:
        run("stop", ident)


class Hourly:
    def __init__(self, local):
        self.config = local / "claude-reports.json"
        self.root = local / "notify"

    def status(self):
        settings = strength.read(self.config, {})
        return dict(enabled=bool(settings.get("enabled") and settings.get("hourly")),
                    overnight=bool(settings.get("overnight")), last=strength.read(self.root / "latest.json", {}))

    def step(self, scanner, now):
        settings = strength.read(self.config, {})
        if not settings.get("enabled") or not settings.get("hourly"):
            return
        day, slot, _ = strength.schedule(now)
        if (not slot or not settings.get("hourlySince", now+1) <= slot <= now < slot+600
                or strength.slots(day).get(slot) not in INTERVALS):
            return
        path = self.root / f"{slot}.json"
        if path.exists():
            return
        report = scanner.snapshot(now)
        if (report.get("slot") != slot or report.get("kind") not in INTERVALS) and now < slot+300:
            return
        if (report.get("started") and slot == market.session(date.fromisoformat(day))[0]+3600
                and not report.get("luk") and now < slot+150):
            return
        message = digest(report, day, slot)
        item = dict(slot=slot, label=label(day, slot), state="pending")
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf8") as f:
                json.dump(item, f)
        except FileExistsError:
            return
        last = self.root / "latest.json"
        strength.save(last, item)
        try:
            if not settings.get("overnight") and any(quiet(t) for t in (slot, now, now+300)):
                item["state"] = "muted"
            else:
                item["state"] = send(self.root, message)
        except Exception:
            item["state"] = "failed"
            logging.warning("Claude hourly push failed at %d", slot)
        item["finished"] = int(time.time())
        strength.save(path, item)
        strength.save(last, item)

    def run(self, scanner):
        while True:
            try:
                self.step(scanner, int(time.time()))
            except Exception:
                logging.exception("Hourly notification unavailable")
            time.sleep(15)
