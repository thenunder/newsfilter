#!/usr/bin/env python3
"""Makes fake feeds in tests/fixtures so build.py --offline can be tested without internet."""
import hashlib, json, os, sys
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from build import google_news_url  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "fixtures")
now = datetime.now(timezone.utc)

def rss(items, google=False, tag=""):
    parts = ['<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>']
    for i, (title, summary, hours, src) in enumerate(items):
        d = format_datetime(now - timedelta(hours=hours))
        s = f'<source url="https://x">{src}</source>' if google and src else ""
        parts.append(f"<item><title><![CDATA[{title}]]></title><link>https://example.com/{tag}/{abs(hash(title))}</link>"
                     f"<description><![CDATA[<p>{summary}</p>]]></description><pubDate>{d}</pubDate>{s}</item>")
    parts.append("</channel></rss>")
    return "".join(parts)

S = {  # story templates
 "shutdown": ("Senate passes stopgap bill to avert government shutdown", "The Senate voted 71-29 to fund the government through March."),
 "shutdown_r": ("Senate Democrats CAVE as stopgap bill passes, shutdown averted!", "Senate voted 72-28 on the funding bill."),
 "quake": ("Earthquake in Japan kills 12, damages coastal towns", "A magnitude 7.1 earthquake struck off northern Japan, killing 12 people."),
 "quake2": ("Japan earthquake death toll rises to 20 as rescuers search rubble", "At least 20 people killed in the magnitude 7.1 earthquake."),
 "quake_state": ("Western media ignore Japan's failed quake response", "Experts say Tokyo's response to the earthquake was slow."),
 "pfd": ("Alaska Legislature leaders propose $1,000 PFD for next year", "Lawmakers in Juneau unveiled a Permanent Fund dividend plan."),
 "alyeska": ("Alyeska Resort opens new lift ahead of holiday season", "Girdwood's Alyeska Resort opened its new high-speed quad."),
 "ai": ("OpenAI rival releases new open-weight AI model", "A new open-weight large language model was released Tuesday."),
 "mars": ("NASA confirms Mars sample return mission redesign", "NASA announced a cheaper plan for Mars sample return."),
 "fc": ("Fact-check: Viral video does not show Japan earthquake tsunami — it is from 2011", "The claim is false. The footage is from the 2011 Tohoku disaster."),
 "fc2": ("No, a viral clip does not show this week's Japan earthquake tsunami", "Misleading: old footage from 2011 earthquake recirculated."),
 "fc3": ("Fact check: Claim that PFD will be cancelled is misleading", "Alaska Permanent Fund dividend claim lacks context."),
 "dis": ("Pro-Kremlin outlets push claim that Ukraine staged attack", "EUvsDisinfo catalogued a new disinformation case."),
}
def feed_for(outlet, topic):
    T = lambda k, h=3: (S[k][0], S[k][1], h, None)
    m = {
     ("us", "NPR"): [T("shutdown")], ("us", "PBS NewsHour"): [T("shutdown")],
     ("us", "The New York Times"): [T("shutdown")], ("us", "Fox News"): [T("shutdown_r")],
     ("us", "Politico"): [T("shutdown"), ("Trump says he will sign the bill tonight", "", 2, None)],
     ("world", "BBC"): [T("quake")], ("world", "The Guardian"): [T("quake2")], ("world", "NPR"): [T("quake")],
     ("world", "The Japan Times"): [T("quake2")], ("world", "RT"): [T("quake_state")], ("world", "CGTN"): [T("quake_state")],
     ("world", "Fox News"): [T("quake2")],
     ("alaska", "Anchorage Daily News"): [T("pfd")], ("alaska", "Alaska Beacon"): [T("pfd")],
     ("alaska", "Must Read Alaska"): [T("pfd")], ("alaska", "Alaska Public Media"): [("Anchorage school board weighs budget cuts", "", 5, None)],
     ("ski", "Unofficial Networks"): [T("alyeska", 30)],
     ("tech", "Ars Technica"): [T("ai")], ("tech", "The Verge"): [T("ai")],
     ("science", "NASA"): [T("mars", 10)], ("science", "SpaceNews"): [T("mars", 8)], ("science", "Space.com"): [T("mars", 6)],
     ("factcheck", "PolitiFact"): [T("fc3", 20)], ("factcheck", "Snopes"): [T("fc", 10)], ("factcheck", "Lead Stories"): [T("fc2", 12)],
     ("watchdog", "EUvsDisinfo"): [T("dis", 20)],
    }
    return m.get((topic, outlet), [])

os.makedirs(OUT, exist_ok=True)
cfg = json.load(open(os.path.join(ROOT, "feeds.json")))
def write(url, body):
    open(os.path.join(OUT, hashlib.md5(url.encode()).hexdigest()[:12] + ".xml"), "w").write(body)
n = 0
for t in cfg["topics"]:
    for outlet, url in t["feeds"]:
        write(url, rss(feed_for(outlet, t["id"]), tag=outlet.replace(" ", ""))); n += 1
    for q in t.get("google_news", []):
        g = []
        if t["id"] == "alaska":
            g = [(S["pfd"][0] + " - Alaska's News Source", "", 4, "Alaska's News Source"),
                 ("Alyeska Resort unveils new chairlift - KTUU", "", 20, "KTUU")]
        if t["id"] == "us":
            g = [(S["shutdown"][0] + " - Associated Press", "", 2, "Associated Press"),
                 ("Senate passes stopgap bill, avoiding shutdown - Reuters", "", 2, "Reuters")]
        write(google_news_url(q, t["max_age_hours"]), rss(g, google=True)); n += 1
for outlet, url in cfg["factcheck_feeds"]:
    write(url, rss(feed_for(outlet, "factcheck"), tag=outlet)); n += 1
for outlet, url in cfg["watchdog_feeds"]:
    write(url, rss(feed_for(outlet, "watchdog"))); n += 1
print("wrote", n, "fixtures")
