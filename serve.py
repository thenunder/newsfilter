#!/usr/bin/env python3
"""News Filter web server.

Serves the page in site/ and answers the "Check this" button.
  - Free: looks up existing fact-checks with the Google Fact Check API (needs GOOGLE_FACTCHECK_KEY).
  - Paid (a few cents per check): asks Claude to search the web and give a plain-language verdict
    (needs `ant auth login` or ANTHROPIC_API_KEY, and `pip install anthropic`).

Run:  python3 serve.py            then open http://localhost:8787
      On your phone (same Wi-Fi): http://<this PC's IP>:8787
"""
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "site")
CACHE_FILE = os.path.join(HERE, "cache", "checks.json")
sys.path.insert(0, HERE)
from build import google_factcheck, load_env  # noqa: E402

load_env(os.path.join(HERE, "config.env"))
PORT = int(os.environ.get("NEWSFILTER_PORT", "8787"))
DAILY_LIMIT = int(os.environ.get("AI_CHECKS_PER_DAY", "30"))
MODEL = os.environ.get("AI_MODEL", "claude-opus-5-5")
lock = threading.Lock()

SYSTEM = """You are a careful, neutral fact-checker inside a personal news reader.
The reader is smart but not a specialist, so use plain words and explain any jargon in a few words.
Use web search to check the story or claim against reliable, original sources (official records,
wire services, the people involved, scientific papers, established fact-checkers). Prefer primary sources.
Treat left- and right-leaning outlets the same way. Treat government-controlled media (RT, TASS, CGTN,
Global Times, Xinhua, Press TV) as statements of an official position, not as evidence.
Do not take a political side; judge only whether claims are supported.

Reply in exactly this format, with these headings and nothing before the first one:
VERDICT: one of Accurate | Mostly accurate | Mixed | Misleading | False | Unproven | Too early to tell
WHY: two or three sentences.
SOLID:
- facts that reliable sources agree on
DISPUTED:
- points where sources disagree or a claim lacks evidence, naming who says what (write "- None found" if none)
SPIN:
- loaded words or framing differences between outlets, including state media (write "- None noticed" if none)
WATCH FOR:
- what new information would change this verdict
Keep the whole reply under 300 words."""


def load_cache():
    try:
        return json.load(open(CACHE_FILE))
    except (OSError, ValueError):
        return {"checks": {}, "days": {}}


def save_cache(c):
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    tmp = CACHE_FILE + ".tmp"
    json.dump(c, open(tmp, "w"))
    os.replace(tmp, CACHE_FILE)


def find_story(story_id):
    try:
        data = json.load(open(os.path.join(SITE, "data.json")))
    except (OSError, ValueError):
        return None
    for s in data.get("stories", []):
        if s["id"] == story_id:
            return s
    for m in data.get("misleading", []):
        if m["id"] == story_id:
            return {"headline": m["title"], "summary": m.get("summary", ""), "key_terms": [],
                    "articles": [{"outlet": l["outlet"], "title": l["title"], "url": l["url"], "lean": "?", "state": False}
                                 for l in m["links"]], "factchecks": []}
    return None


def parse_sections(text):
    out = {"verdict": "", "why": "", "solid": [], "disputed": [], "spin": [], "watch": []}
    keymap = {"VERDICT": "verdict", "WHY": "why", "SOLID": "solid", "DISPUTED": "disputed",
              "SPIN": "spin", "WATCH FOR": "watch"}
    cur = None
    for line in text.splitlines():
        m = re.match(r"^\s*\**\s*(VERDICT|WHY|SOLID|DISPUTED|SPIN|WATCH FOR)\s*\**\s*:\s*(.*)$", line, re.I)
        if m:
            cur = keymap[m.group(1).upper()]
            rest = m.group(2).strip()
            if rest:
                if isinstance(out[cur], list):
                    out[cur].append(rest.lstrip("-• ").strip())
                else:
                    out[cur] = rest
            continue
        line = line.strip()
        if not line or cur is None:
            continue
        if isinstance(out[cur], list):
            out[cur].append(line.lstrip("-• ").strip())
        else:
            out[cur] = (out[cur] + " " + line).strip()
    out["verdict"] = out["verdict"].strip("*_ ")
    return out


def ask_claude(prompt):
    try:
        import anthropic
    except ImportError:
        return {"error": "The anthropic package isn't installed. Run install.sh again, or: .venv/bin/pip install anthropic"}
    client = anthropic.Anthropic()
    messages = [{"role": "user", "content": prompt}]
    sources, text_parts, resp = {}, [], None
    try:
        for _ in range(4):  # web search can pause a long turn; send it back to continue
            resp = client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=SYSTEM,
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 6}],
                messages=messages,
            )
            if resp.stop_reason == "pause_turn":
                messages = messages + [{"role": "assistant", "content": resp.content}]
                continue
            break
    except anthropic.AuthenticationError:
        return {"error": "Claude sign-in is missing. On the PC run: ant auth login   (or put ANTHROPIC_API_KEY in config.env)"}
    except anthropic.RateLimitError:
        return {"error": "Claude is busy (rate limit). Try again in a minute."}
    except anthropic.APIStatusError as e:
        return {"error": f"Claude API error {e.status_code}: {str(e)[:200]}"}
    except anthropic.APIConnectionError:
        return {"error": "Couldn't reach Claude. Is the PC online?"}
    except Exception as e:  # noqa: BLE001 - credentials missing etc.
        return {"error": f"{type(e).__name__}: {str(e)[:200]}"}

    if resp.stop_reason == "refusal":
        return {"error": "Claude declined to check this one."}
    for block in resp.content:
        if block.type == "text":
            text_parts.append(block.text)
            for c in getattr(block, "citations", None) or []:
                url = getattr(c, "url", None)
                if url:
                    sources[url] = getattr(c, "title", None) or url
    text = "".join(text_parts).strip()
    return {"result": parse_sections(text), "raw": text,
            "sources": [{"url": u, "title": t} for u, t in list(sources.items())[:10]],
            "model": resp.model}


def do_check(body):
    story_id = (body.get("story_id") or "").strip()
    claim = (body.get("text") or "").strip()[:1500]
    if not story_id and not claim:
        return 400, {"error": "Nothing to check."}

    story = find_story(story_id) if story_id else None
    if story_id and not story:
        return 404, {"error": "That story is no longer on the page. Refresh and try again."}

    with lock:
        cache = load_cache()
        key = story_id or ("claim:" + claim.lower())
        if key in cache["checks"] and time.time() - cache["checks"][key]["at"] < 6 * 3600:
            return 200, dict(cache["checks"][key]["data"], cached=True)

    # 1. free: existing fact-checks
    fc_key = os.environ.get("GOOGLE_FACTCHECK_KEY", "").strip()
    existing = []
    if fc_key:
        q = claim[:200] if claim else " ".join((story.get("key_terms") or [])[:4]) or story["headline"]
        try:
            existing = google_factcheck(q, fc_key, max_age_days=365)[:6]
        except Exception as e:  # noqa: BLE001
            existing = [{"error": str(e)[:120]}]

    # 2. paid: Claude with web search
    today = datetime.now().strftime("%Y-%m-%d")
    with lock:
        cache = load_cache()
        used = cache["days"].get(today, 0)
    if used >= DAILY_LIMIT:
        return 200, {"existing": existing, "error": f"Daily AI check limit reached ({DAILY_LIMIT}). Change AI_CHECKS_PER_DAY in config.env."}

    if story:
        lines = [f"Check this news story. Today is {today}.", f"Headline: {story['headline']}"]
        if story.get("summary"):
            lines.append(f"Summary: {story['summary']}")
        lines.append("How different outlets reported it:")
        for a in story["articles"][:15]:
            tag = " (government-controlled media)" if a.get("state") else ""
            lines.append(f"- {a['outlet']}{tag} [lean {a.get('lean', '?')}]: {a['title']}  {a['url']}")
        for n in story.get("numbers_differ", []):
            vals = "; ".join(f"{v['value']} ({', '.join(v['outlets'])})" for v in n["values"])
            lines.append(f"Outlets give different numbers for '{n['what']}': {vals}")
        for f in story.get("factchecks", [])[:5]:
            lines.append(f"Related fact-check by {f['source']}: {f['title']} -> {f.get('rating')}")
        prompt = "\n".join(lines)
    else:
        prompt = f"Check this claim. Today is {today}.\nClaim: {claim}"
    if existing and "error" not in existing[0]:
        prompt += "\nExisting fact-checks found:\n" + "\n".join(
            f"- {e['publisher']}: \"{e['claim']}\" rated {e['rating']} {e['url']}" for e in existing)

    data = ask_claude(prompt)
    data["existing"] = existing
    if "error" not in data:
        with lock:
            cache = load_cache()
            cache["days"] = {today: cache["days"].get(today, 0) + 1}
            cache["checks"][key] = {"at": time.time(), "data": data}
            # keep the cache small
            if len(cache["checks"]) > 300:
                for k in sorted(cache["checks"], key=lambda k: cache["checks"][k]["at"])[:100]:
                    del cache["checks"][k]
            save_cache(cache)
    return 200, data


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=SITE, **kw)

    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet

    def end_headers(self):
        if self.path.endswith("data.json"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/status":
            has_sdk = True
            try:
                import anthropic  # noqa: F401
            except ImportError:
                has_sdk = False
            return self._json(200, {"google_factcheck": bool(os.environ.get("GOOGLE_FACTCHECK_KEY")),
                                    "ai_ready": has_sdk, "model": MODEL, "daily_limit": DAILY_LIMIT})
        return super().do_GET()

    def do_POST(self):
        if self.path != "/api/check":
            return self._json(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
        except ValueError:
            return self._json(400, {"error": "bad request"})
        code, data = do_check(body)
        return self._json(code, data)


if __name__ == "__main__":
    host = os.environ.get("NEWSFILTER_HOST", "0.0.0.0")
    print(f"News Filter running: http://localhost:{PORT}  (phone on same Wi-Fi: http://<PC IP>:{PORT})")
    ThreadingHTTPServer((host, PORT), Handler).serve_forever()
