"""Promote reports of an attack separately from the rolling topic headlines.

Only match explicit completed actions, with named actors and targets. A match
describes what publishers reported. It never determines a trade or a price.
"""
import re
from quiet_hours import adelaide

# Preserve direction. A counterstrike against the attacker is a separate story.
COUNTRIES = {
    "US": "美国", "Israel": "以色列", "Iran": "伊朗", "Cuba": "古巴", "Russia": "俄罗斯",
    "Ukraine": "乌克兰", "China": "中国", "Taiwan": "台湾", "North Korea": "朝鲜",
    "South Korea": "韩国", "Japan": "日本", "Yemen": "也门", "Syria": "叙利亚",
    "Lebanon": "黎巴嫩", "Gaza": "加沙", "Iraq": "伊拉克", "Pakistan": "巴基斯坦",
    "India": "印度", "Saudi Arabia": "沙特阿拉伯", "Qatar": "卡塔尔", "UAE": "阿联酋",
}
NAMES = {k.lower():k for k in COUNTRIES}
NAMES.update({"united states":"US", "tehran":"Iran", "kyiv":"Ukraine", "havana":"Cuba",
              "taipei":"Taiwan", "moscow":"Russia", "tel aviv":"Israel"})
PLACE = "(?:"+"|".join(re.escape(k) for k in NAMES)+")"
ACTION = re.compile(
    rf"\b(?P<actor>{PLACE})(?:(?:,?\s+and\s+|,\s*| & )(?P<ally>{PLACE}))?\s+"
    r"(?:(?:have|has)\s+)?(?:"
    r"(?:launch(?:es|ed)?|renew(?:s|ed)?|resume[sd]?|carry out|carries out|carried out|conduct(?:s|ed)?)\s+"
    r"(?:(?:joint|major|new|fresh|large-scale|multiple|massive|military|missile|drone|aerial|air|and)\s+){0,6}"
    r"(?:airstrikes?|strikes?|attacks?|air raids?|bombing campaign|campaign)\s+(?:on|in|against)\s+"
    r"|(?:fire[sd]?|launch(?:es|ed)?)\s+(?:missiles?|drones?|rockets?)\s+(?:at|against|toward|towards)\s+"
    r"|(?:strike[s]?|struck|attack(?:s|ed)?|bomb(?:s|ed)?|invade[sd]?)\s+)"
    rf"(?:(?:military )?targets? in |the )?(?P<target>{PLACE})\b", re.I)
VETO = re.compile(
    r"\b(?:may|might|could|would|will|if|should|not|never|no plans|fear\w*|weigh\w*|considers?|"
    r"considering|plans?|propos\w*|threaten\w*|warn\w*|rumou?rs?|denies|denied|false|fake|"
    r"simulat\w*|drill[s]?|anniversary|years? ago|explainer|opinion|recap|flashback|rewind|"
    r"training|scenario|hypothetical|reportedly|reporter says|according to|citing|in 20\d\d|last (?:month|year|week))\b|\?", re.I)
# Different labels in one media group do not count as two sources.
GROUP = {"NBC News":"NBC", "CNBC":"NBC"}
DISPLAY = 24*3600
PAIR_WINDOW = 6*3600
MAX_DELAY = 12*3600


def identify(title):
    title = re.sub(r"\bU\.S\.(?=\W|$)", "US", title, flags=re.I)
    if VETO.search(title):
        return None
    match = ACTION.search(title)
    if not match:
        return None
    actor = NAMES[match["actor"].lower()]
    ally = NAMES.get((match["ally"] or "").lower())
    target = NAMES[match["target"].lower()]
    if target in (actor, ally):
        return None
    if ally == "US":
        actor, ally = ally, actor
    return actor, ally, target


def collect(stories, now):
    """Work in order of receipt so an updated RSS title cannot replace the original.
    First observation and the second independent publisher are separate timestamps.
    """
    buckets = {}
    for article in sorted(stories, key=lambda x:(x["seen"],x["published"],x["source"])):
        if not article["published"] <= article["seen"] <= now:
            continue
        key = identify(article["title"])
        if not key:
            continue
        actor, ally, target = key
        if article["seen"]-article["published"] >= DISPLAY:
            continue
        bucket = buckets.setdefault((actor,target), [])
        # Silence between reports separates a later attack from continuing coverage.
        if bucket and article["seen"]-bucket[-1][0]["seen"]>=DISPLAY:
            bucket.clear()
        bucket.append((article, ally))
    result = []
    for (actor, target), bucket in buckets.items():
        first = bucket[0][0]
        if now-first["seen"]>=DISPLAY:
            continue
        sources, allies, titles = {}, {}, set()
        for item, ally in bucket:
            if abs(item["published"]-first["published"])>PAIR_WINDOW:
                continue
            group = GROUP.get(item["source"],item["source"])
            norm = " ".join(item["title"].casefold().split())
            if norm in titles:
                continue
            titles.add(norm)
            if ally:
                allies.setdefault(ally,set()).add(group)
            if group not in sources:
                sources[group] = {k:item[k] for k in ("source","title","link","published","seen")}
        articles = list(sources.values())
        joint = next((ally for ally, groups in allies.items() if len(groups)>=2), None)
        actors = [actor, joint] if joint else [actor]
        result.append(dict(key=actor+"-"+target,
            zh="、".join(COUNTRIES[k] for k in actors)+"对"+COUNTRIES[target]+"发动军事打击",
            en=" and ".join(actors)+" "+("strike" if joint else "strikes")+" "+target,
            seen=first["seen"], published=first["published"],
            corroborated=articles[1]["seen"] if len(articles)>1 else None, sources=articles))
    return sorted(result,key=lambda e:(bool(e["corroborated"]),e["seen"]),reverse=True)


def notification(event, now):
    """Forward only fixed wording, allowlisted names and timestamps, never RSS text."""
    confirmed = event["corroborated"]
    if (not confirmed or not event["published"]<=event["seen"]<=confirmed<=now
            or now-event["published"]>MAX_DELAY or now-confirmed>PAIR_WINDOW):
        return None
    when = lambda t: adelaide(t).strftime("%m/%d %H:%M")
    sources = "、".join(r["source"] for r in event["sources"][:4])
    label = "延迟通报" if now-event["published"]>1800 else "突发报道"
    text = f"{label} · {event['zh']}。{sources} 等媒体报道。阿德莱德 {when(event['published'])} 发布，本机 {when(event['seen'])} 收录。"
    detail = (f"**{label} · {event['zh']}**\n\n阿德莱德时间。以下为媒体发布时间，非袭击发生时间。\n"+
              "\n".join(f"- {r['source']}  {when(r['published'])}" for r in event["sources"])+
              f"\n本机首见 {when(event['seen'])}，收到第二个来源 {when(confirmed)}。\n"
              "详情见看板顶部的原文链接。消息仅供核实，不触发下单。")
    return dict(text=text,detail=detail,act=False)
