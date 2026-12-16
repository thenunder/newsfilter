#!/usr/bin/env python3
"""News Filter: builds site/data.json from news feeds.

What it does, in order:
  1. Downloads every feed in feeds.json (RSS = a site's list of newest articles).
  2. Groups articles about the same event into one "story".
  3. Gives each story a trust score (how many reliable outlets confirm it).
  4. Matches stories to fact-checks and flags conflicts between outlets.
  5. Writes site/data.json, which the web page reads.

Uses only the Python standard library, so it runs with no installs.
Run:  python3 build.py            (live feeds)
      python3 build.py --offline  (sample feeds in tests/fixtures, for testing)
"""
import argparse
import concurrent.futures as cf
import email.utils
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (X11; Linux x86_64) NewsFilter/1.0 (personal reader)"

RELIABILITY_WEIGHT = {"high": 1.0, "mostly": 0.75, "mixed": 0.35, "low": 0.0, "unknown": 0.3}
LEAN_GROUP = {"L": "left", "LC": "left", "C": "center", "RC": "right", "R": "right"}

STOPWORDS = set("""a an the and or but if of to in on at by for with from as is are was were be been being it its
this that these those he she they them his her their we you your our i me my not no yes do does did done has have had
will would can could should may might must about after before over under into out up down off than then so such just
also more most less least very new news says said say amid after while what when where who whom why how which all any
some each other into per via vs report reports update updates live latest watch video photos here there now today
week year years day days first last one two three report says""".split())

SENSATIONAL = set("""slams slammed blasts blasted destroys destroyed shocking shock stunning stunned outrage outraged
furious fury explodes exploded erupts meltdown chaos bombshell brutal epic insane terrifying horrifying devastating
humiliates humiliated rips ripped torches torched obliterates eviscerates savage scathing jaw-dropping unbelievable
must-see breaking urgent alarming panic""".split())

CONTEST_WORDS = ["denies", "denied", "disputes", "disputed", "false", "misleading", "contradict", "unverified",
                 "without evidence", "debunk", "fake", "conspiracy", "hoax", "rejects claim", "refutes", "fact check",
                 "fact-check"]

PROPAGANDA_NOTE = "Government-controlled outlet. Shown so you can see the official line, never counted as confirmation."


# ---------------------------------------------------------------- helpers
def log(*a):
    print(*a, file=sys.stderr, flush=True)


def clean_text(s, limit=None):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
        if d:
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def child_text(el, *names):
    for c in el:
        if local(c.tag) in names:
            if local(c.tag) == "link" and c.get("href"):
                return c.get("href")
            if c.text and c.text.strip():
                return c.text
    return ""


def stem(w):
    """Very small word-root trimmer so 'kills', 'killed' and 'killing' all match."""
    if w.endswith("ss"):
        return w
    if w.endswith("ies") and len(w) > 5:
        return w[:-3] + "y"
    for suf, min_base in (("ing", 3), ("ed", 3), ("es", 4), ("s", 3)):
        if w.endswith(suf) and len(w) - len(suf) >= min_base:
            return w[: -len(suf)]
    return w


def tokens(text):
    words = re.findall(r"[a-z0-9][a-z0-9'\-]+", text.lower())
    out = []
    for w in words:
        w = w.strip("'-")
        if w.endswith("'s"):
            w = w[:-2]
        if len(w) < 3 or w in STOPWORDS or w.isdigit():
            continue
        out.append(stem(w))
    return out


# ---------------------------------------------------------------- outlets
class Outlets:
    def __init__(self, path):
        data = json.load(open(path))["outlets"]
        self.info = data
        self.index = {}
        for name, d in data.items():
            for alias in [name] + d.get("aliases", []):
                self.index[self._key(alias)] = name

    @staticmethod
    def _key(s):
        s = s.lower().strip()
        s = re.sub(r"^the\s+", "", s)
        return re.sub(r"[^a-z0-9]", "", s)

    def resolve(self, name):
        n = self.index.get(self._key(name or ""))
        if n:
            return n, self.info[n]
        return (name or "Unknown").strip(), {"lean": "?", "reliability": "unknown"}


# ---------------------------------------------------------------- fetching
def fetch(url, offline_dir=None):
    if offline_dir:
        fn = os.path.join(offline_dir, hashlib.md5(url.encode()).hexdigest()[:12] + ".xml")
        if os.path.exists(fn):
            return open(fn, "rb").read()
        raise FileNotFoundError("no fixture")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


def parse_feed(raw, default_outlet, is_google):
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        # some feeds use undeclared prefixes like <media:content>; rename them so the parser accepts them
        fixed = re.sub(rb"<(/?)([A-Za-z][\w.-]*):", rb"<\1\2_", raw)
        fixed = re.sub(rb"\s[A-Za-z][\w.-]*:([A-Za-z][\w.-]*=)", rb" x_\1", fixed)
        root = ET.fromstring(fixed)
    items = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        title = clean_text(child_text(el, "title"))
        link = child_text(el, "link") or child_text(el, "guid", "id")
        summary = clean_text(child_text(el, "description", "summary", "encoded", "content"), 400)
        date = parse_date(child_text(el, "pubDate", "published", "updated", "date"))
        outlet = default_outlet
        if is_google:
            src = [c for c in el if local(c.tag) == "source"]
            if src and src[0].text:
                outlet = src[0].text.strip()
            # Google adds " - Outlet" to the end of titles
            if " - " in title:
                head, tail = title.rsplit(" - ", 1)
                if not src:
                    outlet = tail.strip()
                title = head.strip()
            summary = ""  # Google's summaries are just repeated headlines
        if title and link:
            items.append({"title": title, "url": link.strip(), "summary": summary,
                          "published": date.isoformat() if date else None, "outlet": outlet})
    return items


def google_news_url(query, max_age_hours):
    days = max(1, math.ceil(max_age_hours / 24))
    q = urllib.parse.quote(f"{query} when:{days}d")
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def collect(jobs, offline_dir):
    """jobs: list of (kind, topic_id, outlet, url, is_google). Returns items + health report."""
    results, health = [], []

    def one(job):
        kind, topic, outlet, url, is_google = job
        t0 = time.time()
        try:
            items = parse_feed(fetch(url, offline_dir), outlet, is_google)
            for it in items:
                it["kind"], it["topic"] = kind, topic
            return job, items, None, time.time() - t0
        except Exception as e:  # noqa: BLE001 - one bad feed must not stop the rest
            return job, [], f"{type(e).__name__}: {e}"[:160], time.time() - t0

    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        for job, items, err, secs in ex.map(one, jobs):
            results.extend(items)
            health.append({"outlet": job[2], "topic": job[1], "url": job[3], "ok": err is None,
                           "items": len(items), "error": err, "seconds": round(secs, 1)})
    return results, health


# ---------------------------------------------------------------- grouping
def build_idf(items):
    df = {}
    for it in items:
        for t in set(it["tok"]):
            df[t] = df.get(t, 0) + 1
    n = max(1, len(items))
    return {t: math.log(1 + n / c) for t, c in df.items()}


def similarity(a, b, idf):
    shared = a & b
    if len(shared) < 2:
        return 0.0
    w = lambda s: sum(idf.get(t, 1.0) for t in s)  # noqa: E731
    return w(shared) / max(1e-9, min(w(a), w(b)))


def group(items, idf, threshold=0.42):
    """Greedy grouping: each article joins the most similar existing story, or starts a new one."""
    items = sorted(items, key=lambda i: -RELIABILITY_WEIGHT.get(i["rel"], 0.3))
    clusters, unions = [], []
    inverted = {}  # token -> cluster ids, so we only compare against plausible matches
    for it in items:
        a = set(it["tok"])
        cand = set()
        for t in a:
            cand.update(inverted.get(t, ()))
        best, best_sim = None, 0.0
        for cid in cand:
            sim = max(similarity(a, set(m["tok"]), idf) for m in clusters[cid])
            union = unions[cid]
            if len(clusters[cid]) <= 3 and len(a & union) >= 3:  # small stories: compare against all their words too
                sim = max(sim, 0.9 * similarity(a, union, idf))
            if sim > best_sim:
                best, best_sim = cid, sim
        # stop "chaining": a new article must also resemble the story's first article
        if best is not None and similarity(a, set(clusters[best][0]["tok"]), idf) < threshold * 0.6:
            best = None
        shared = len(a & unions[best]) if best is not None else 0
        if best is not None and (best_sim >= threshold or (best_sim >= threshold * 0.8 and shared >= 4)):
            clusters[best].append(it)
            unions[best] |= a
            cid = best
        else:
            clusters.append([it])
            unions.append(set(a))
            cid = len(clusters) - 1
        for t in a:
            inverted.setdefault(t, set()).add(cid)
    return clusters


def attach_state_media(clusters, idf):
    """State media often spins a story so differently that it doesn't group.
    Attach it to the clearly closest real story (at least 2 shared key words, and a clear winner)."""
    real = [c for c in clusters if not all(m["state"] for m in c)]
    real_tok = [set().union(*(set(m["tok"]) for m in c)) for c in real]
    out = list(real)
    for c in clusters:
        if not all(m["state"] for m in c):
            continue
        a = set().union(*(set(m["tok"]) for m in c))
        scored = sorted(((similarity(a, t, idf), i) for i, t in enumerate(real_tok)), reverse=True)
        if scored and scored[0][0] >= 0.08 and len(a & real_tok[scored[0][1]]) >= 2 and (
                len(scored) == 1 or scored[1][0] < 0.7 * scored[0][0]):
            real[scored[0][1]].extend(c)
        else:
            out.append(c)
    return out


# ---------------------------------------------------------------- scoring
def sensational_score(title):
    words = re.findall(r"[A-Za-z'\-]+", title)
    s = sum(1 for w in words if w.lower() in SENSATIONAL)
    s += title.count("!")
    s += sum(1 for w in words if len(w) > 3 and w.isupper())
    if title.strip().endswith("?"):
        s += 1
    if re.match(r"^\W*(live|watch|breaking|video|listen)\b", title, re.I) or re.search(r"[\U0001F300-\U0001FAFF]", title):
        s += 1
    if re.search(r"\byou won't believe|here's why|what we know|everything you need", title, re.I):
        s += 1
    return s


NUM_RE = re.compile(r"(\$?\d[\d,]*(?:\.\d+)?)\s*(million|billion|trillion|percent|%)?\s+([a-z]{4,})", re.I)


def number_conflicts(members):
    """Find the same thing counted differently by different outlets, like '12 killed' vs '20 killed'."""
    by_noun = {}
    for m in members:
        if m["state"]:
            continue
        text = m["title"] + " " + m.get("summary", "")
        for num, scale, noun in NUM_RE.findall(text):
            noun = noun.lower()
            if noun in STOPWORDS or noun in ("years", "year", "times", "percent"):
                continue
            val = num.replace(",", "")
            try:
                f = float(val.strip("$"))
            except ValueError:
                continue
            if 1900 <= f <= 2100 and not scale and "$" not in val:
                continue  # probably a year
            key = (noun, (scale or "").lower())
            by_noun.setdefault(key, {}).setdefault(f"{num}{(' ' + scale) if scale else ''}", set()).add(m["outlet"])
    out = []
    for (noun, _), vals in by_noun.items():
        if len(vals) >= 2:
            outlets_all = set().union(*vals.values())
            if len(outlets_all) >= 2:
                out.append({"what": noun, "values": [{"value": v, "outlets": sorted(o)} for v, o in vals.items()]})
    return out[:3]


def score_cluster(members, topic_cfg):
    counted = {}
    for m in members:
        if m["state"] or m.get("factchecker") or m.get("watchdog"):
            continue
        w = RELIABILITY_WEIGHT.get(m["rel"], 0.3)
        counted[m["outlet"]] = max(counted.get(m["outlet"], 0), w)
    confirm = sum(counted.values())
    reliable = sum(1 for w in counted.values() if w >= 0.75)
    leans = {LEAN_GROUP[m["lean"]] for m in members if m["lean"] in LEAN_GROUP and not m["state"]}
    need = topic_cfg.get("confirm_min", 3)
    score = min(70.0, 70.0 * confirm / max(need + 1, 2))
    score += {0: 0, 1: 0, 2: 12, 3: 30}[len(leans)]
    if need <= 1 and reliable >= 1:
        score = max(score, 60)
    score = int(round(min(100, score)))
    if reliable >= need:
        status = "confirmed"
    elif len(counted) >= 2 or reliable >= 1:
        status = "developing"
    else:
        status = "single"
    return {"score": score, "status": status, "outlets": len(counted), "reliable": reliable,
            "leans": sorted(leans), "weight": confirm}


def pick_headline(members):
    """Calmest headline that best represents the whole group, from a reliable outlet."""
    pool = [m for m in members if not m["state"]] or members
    order = {"C": 0, "LC": 1, "RC": 1, "L": 2, "R": 2}
    counts = {}
    for m in pool:
        for t in set(m["tok"]):
            counts[t] = counts.get(t, 0) + 1
    def central(m):
        toks = set(m["tok"])
        return sum(counts[t] - 1 for t in toks) / (len(toks) or 1)
    pool = sorted(pool, key=lambda m: (min(sensational_score(m["title"]), 2), len(m["title"].split()) < 5,
                                       -round(central(m), 1),
                                       -RELIABILITY_WEIGHT.get(m["rel"], 0.3), order.get(m["lean"], 3)))
    return pool[0]


def story_id(members):
    key = "|".join(sorted(m["url"] for m in members))[:2000]
    return hashlib.sha1(key.encode()).hexdigest()[:10]


# ---------------------------------------------------------------- fact checks
RATING_RE = re.compile(r"\b(mostly false|false|pants on fire|misleading|half true|mostly true|"
                       r"lacks context|missing context|unproven|fake|altered|satire|incorrect|no evidence|"
                       r"miscaptioned|mixture|outdated|scam|correct attribution|misattributed)\b", re.I)


def guess_rating(text):
    m = RATING_RE.search(text or "")
    return m.group(1).lower() if m else None


def google_factcheck(query, key, max_age_days=30):
    params = urllib.parse.urlencode({"query": query, "languageCode": "en", "maxAgeDays": max_age_days,
                                     "pageSize": 5, "key": key})
    url = "https://factchecktools.googleapis.com/v1alpha1/claims:search?" + params
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    out = []
    for c in data.get("claims", []):
        for rv in c.get("claimReview", [])[:2]:
            out.append({"claim": clean_text(c.get("text", ""), 300), "claimant": c.get("claimant"),
                        "rating": rv.get("textualRating"), "publisher": (rv.get("publisher") or {}).get("name"),
                        "url": rv.get("url"), "title": clean_text(rv.get("title", ""), 200),
                        "date": rv.get("reviewDate")})
    return out


def key_terms(members, idf, n=5):
    counts = {}
    for m in members:
        for t in set(m["tok"]):
            counts[t] = counts.get(t, 0) + idf.get(t, 1.0)
    return [t for t, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:n]]


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="read tests/fixtures instead of the internet")
    ap.add_argument("--out", default=os.path.join(HERE, "site", "data.json"))
    args = ap.parse_args()

    load_env(os.path.join(HERE, "config.env"))
    cfg = json.load(open(os.path.join(HERE, "feeds.json")))
    outlets = Outlets(os.path.join(HERE, "outlets.json"))
    offline_dir = os.path.join(HERE, "tests", "fixtures") if args.offline else None
    now = datetime.now(timezone.utc)

    jobs = []
    for t in cfg["topics"]:
        for outlet, url in t["feeds"]:
            jobs.append(("news", t["id"], outlet, url, False))
        for q in t.get("google_news", []):
            jobs.append(("news", t["id"], f"Google News: {q}", google_news_url(q, t["max_age_hours"]), True))
    for outlet, url in cfg.get("factcheck_feeds", []):
        jobs.append(("factcheck", "factcheck", outlet, url, False))
    for outlet, url in cfg.get("watchdog_feeds", []):
        jobs.append(("watchdog", "watchdog", outlet, url, False))

    log(f"Fetching {len(jobs)} feeds…")
    raw_items, health = collect(jobs, offline_dir)
    ok = sum(1 for h in health if h["ok"])
    log(f"  {ok}/{len(health)} feeds worked, {len(raw_items)} articles")

    # Tag each article with outlet ratings, drop old ones and duplicates
    topics = {t["id"]: t for t in cfg["topics"]}
    seen = set()
    items = []
    for it in raw_items:
        name, info = outlets.resolve(it["outlet"])
        it["outlet"] = name
        it["lean"] = info.get("lean", "?")
        it["rel"] = info.get("reliability", "unknown")
        it["state"] = bool(info.get("state"))
        it["factchecker"] = bool(info.get("factchecker"))
        it["watchdog"] = bool(info.get("watchdog"))
        it["country"] = info.get("country")
        max_age = topics[it["topic"]]["max_age_hours"] if it["topic"] in topics else 24 * 10
        if it["published"]:
            age_h = (now - datetime.fromisoformat(it["published"])).total_seconds() / 3600
            if age_h > max_age or age_h < -6:
                continue
        dedupe = (it["topic"], it["outlet"], it["title"].lower())
        if dedupe in seen or it["url"] in seen:
            continue
        seen.add(dedupe)
        seen.add(it["url"])
        it["tok"] = tokens(it["title"] + " " + " ".join(it["summary"].split()[:25]))
        it["sensational"] = sensational_score(it["title"])
        items.append(it)

    news = [i for i in items if i["kind"] == "news"]
    checks = [i for i in items if i["kind"] == "factcheck"]
    watch = [i for i in items if i["kind"] == "watchdog"]
    idf = build_idf(items)
    fc_key = os.environ.get("GOOGLE_FACTCHECK_KEY", "").strip()

    # ---- group fact-checks among themselves: a claim checked by several fact-checkers is a "big" false story
    fc_clusters = group(checks, idf, threshold=0.45)
    misleading = []
    for members in fc_clusters:
        head = sorted(members, key=lambda m: m["published"] or "", reverse=True)[0]
        rating = next((r for r in (guess_rating(m["title"] + " " + m["summary"]) for m in members) if r), None)
        misleading.append({
            "id": story_id(members), "title": head["title"], "summary": head["summary"], "rating": rating,
            "checkers": sorted({m["outlet"] for m in members}),
            "links": [{"outlet": m["outlet"], "title": m["title"], "url": m["url"], "published": m["published"]} for m in members],
            "published": head["published"], "tok": set().union(*(set(m["tok"]) for m in members)),
            "matched_story": None,
        })

    # ---- group news into stories, per topic
    stories = []
    for tid, tcfg in topics.items():
        t_items = [i for i in news if i["topic"] == tid]
        t_idf = build_idf(t_items)  # words common in this topic (like "ski") count for less here
        for members in attach_state_media(group(t_items, t_idf), t_idf):
            sc = score_cluster(members, tcfg)
            head = pick_headline(members)
            times = [m["published"] for m in members if m["published"]]
            tokset = set().union(*(set(m["tok"]) for m in members))
            contested = sorted({w for w in CONTEST_WORDS for m in members if w in (m["title"] + " " + m["summary"]).lower()})
            framing = {}
            for m in members:
                if m["state"]:
                    continue
                g = LEAN_GROUP.get(m["lean"])
                if g and g not in framing:
                    framing[g] = {"outlet": m["outlet"], "title": m["title"], "url": m["url"]}
            state_versions = [{"outlet": m["outlet"], "country": m["country"], "title": m["title"], "url": m["url"]}
                              for m in members if m["state"]]
            loud = sum(1 for m in members if m["sensational"] >= 2)
            # importance: how widely and how reliably covered. Not clicks, not shock value.
            newest = max(times) if times else now.isoformat()
            age_h = max(0.0, (now - datetime.fromisoformat(newest)).total_seconds() / 3600)
            importance = sc["weight"] * (1 + 0.15 * len(sc["leans"])) / (1 + age_h / 48)
            stories.append({
                "id": story_id(members), "topic": tid, "headline": head["title"],
                "summary": head["summary"] or next((m["summary"] for m in members if m["summary"]), ""),
                "url": head["url"], "lead_outlet": head["outlet"], **sc,
                "importance": round(importance, 3), "newest": newest,
                "first_seen": min(times) if times else None,
                "articles": [{"outlet": m["outlet"], "lean": m["lean"], "rel": m["rel"], "state": m["state"],
                              "title": m["title"], "url": m["url"], "published": m["published"],
                              "loud": m["sensational"] >= 2}
                             for m in sorted(members, key=lambda m: (-RELIABILITY_WEIGHT.get(m["rel"], 0.3), m["outlet"]))],
                "framing": framing if len(framing) >= 2 else {},
                "state_media": state_versions,
                "numbers_differ": number_conflicts(members),
                "contested_words": contested,
                "loud_headlines": loud,
                "factchecks": [],
                "key_terms": key_terms(members, idf),
                "_tok": tokset,
            })

    # ---- match fact-checks to stories
    for fc in misleading:
        best, best_sim = None, 0.0
        for s in stories:
            sim = similarity(fc["tok"], s["_tok"], idf)
            if sim > best_sim:
                best, best_sim = s, sim
        if best is not None and best_sim >= 0.3:
            best["factchecks"].append({"source": ", ".join(fc["checkers"]), "title": fc["title"],
                                       "rating": fc["rating"], "url": fc["links"][0]["url"]})
            fc["matched_story"] = {"id": best["id"], "headline": best["headline"], "outlets": best["outlets"]}

    # ---- Google Fact Check API for the biggest stories (free, needs a key)
    if fc_key and not args.offline:
        top = sorted(stories, key=lambda s: -s["importance"])[:25]
        log(f"Asking Google Fact Check API about {len(top)} top stories…")
        for s in top:
            try:
                for r in google_factcheck(" ".join(s["key_terms"][:4]), fc_key):
                    s["factchecks"].append({"source": r["publisher"], "title": r["claim"] or r["title"],
                                            "rating": r["rating"], "url": r["url"], "claimant": r["claimant"]})
            except Exception as e:  # noqa: BLE001
                log("  fact check API error:", e)
                break

    for s in stories:
        bad = [f for f in s["factchecks"] if f.get("rating") and re.search(
            r"false|misleading|fake|pants|incorrect|no evidence|altered|lacks|missing|unproven|scam|mixture|miscaption",
            f["rating"], re.I)]
        s["disputed"] = bool(bad)
        s["conflict"] = bool(s["numbers_differ"] or s["contested_words"] or s["disputed"])
        del s["_tok"]
    for fc in misleading:
        del fc["tok"]

    # Rank misleading stories: more fact-checkers + tied to a big news story = bigger
    misleading.sort(key=lambda f: (len(f["checkers"]) + (2 if f["matched_story"] else 0), f["published"] or ""), reverse=True)

    stories.sort(key=lambda s: -s["importance"])
    propaganda = {
        "watchdogs": sorted([{"outlet": w["outlet"], "title": w["title"], "summary": w["summary"], "url": w["url"],
                              "published": w["published"]} for w in watch], key=lambda w: w["published"] or "", reverse=True)[:40],
        "state_media": [{"story_id": s["id"], "topic": s["topic"], "headline": s["headline"],
                         "versions": s["state_media"], "outlets": s["outlets"]}
                        for s in stories if s["state_media"]][:40],
        "note": PROPAGANDA_NOTE,
    }

    data = {
        "generated": now.isoformat(),
        "topics": [{"id": t["id"], "name": t["name"], "confirm_min": t.get("confirm_min", 3)} for t in cfg["topics"]],
        "stories": stories,
        "misleading": misleading[:60],
        "propaganda": propaganda,
        "health": sorted(health, key=lambda h: (h["ok"], h["topic"], h["outlet"])),
        "features": {"google_factcheck": bool(fc_key)},
        "outlets": {k: {"lean": v.get("lean"), "reliability": v.get("reliability"), "state": bool(v.get("state"))}
                    for k, v in outlets.info.items()},
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, args.out)
    n_conf = sum(1 for s in stories if s["status"] == "confirmed")
    log(f"Done: {len(stories)} stories ({n_conf} confirmed), {len(misleading)} fact-checks, "
        f"{sum(1 for s in stories if s['conflict'])} with conflicts -> {args.out}")


def load_env(path):
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if v:  # blank values are skipped so they don't hide a sign-in made with `ant auth login`
                os.environ.setdefault(k.strip(), v)


if __name__ == "__main__":
    main()
