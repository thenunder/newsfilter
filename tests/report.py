"""Prints feed health and the top stories so a refresh can be checked from the Actions log."""
import json
d = json.load(open("site/data.json"))
h = d["health"]
print(sum(x["ok"] for x in h), "of", len(h), "feeds OK;", len(d["stories"]), "stories")
for x in h:
    if not x["ok"]:
        print("FAIL", x["outlet"], x["topic"], x["error"])
for t in d["topics"]:
    print("\n==", t["name"])
    for s in [s for s in d["stories"] if s["topic"] == t["id"] and s["status"] != "single"][:6]:
        flags = ("NUM " if s["numbers_differ"] else "") + ("FC " if s["factchecks"] else "") + ("STATE " if s["state_media"] else "")
        print(f'  {s["score"]:3d} {s["status"][:4]} {s["outlets"]:2d}o {flags}| {s["headline"][:90]}')
        for a in s["articles"][:4]:
            print(f'        - {a["outlet"]}: {a["title"][:80]}')
print("\n== Misleading")
for m in d["misleading"][:8]:
    print(" ", m["checkers"], m["rating"], "|", m["title"][:90])
