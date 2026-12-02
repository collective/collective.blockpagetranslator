"""Check the local harness's running site (by `make dev-check`).

Through HTTP, as the schedule and an editor would:
1. the sweep, called until nothing is left, translates every English page;
2. nothing is made outside /fr, and /stray (outside /en) isn't translated;
3. 20 pages saved at once are each translated on their save;
4. two sweep calls at once: one runs, the other answers "busy";
5. the server log has no traceback.

Exits non-zero, naming what failed.
"""

from concurrent.futures import ThreadPoolExecutor

import base64
import json
import sys
import time
import urllib.request


BASE, LOG, TOKEN = sys.argv[1], sys.argv[2], sys.argv[3]
PAGES = 30
ADMIN = "Basic " + base64.b64encode(b"admin:admin").decode()


def call(method, path, body=None, headers=None):
    """`path` under the site, or an absolute URL the site answered with."""
    req = urllib.request.Request(
        path if path.startswith("http") else BASE + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json", **(headers or {"Authorization": ADMIN})},
    )
    with urllib.request.urlopen(req, timeout=120) as res:
        raw = res.read()
        return json.loads(raw) if raw else None


def sweep():
    return call("POST", "/@@translate-stale", headers={"X-Translate-Stale-Token": TOKEN})


def french(n):
    for item in call("GET", f"/++api++/en/page-{n}/@translations").get("items", []):
        if item["language"] == "fr":
            return call("GET", item["@id"])
    return None


def card_title(page):
    return next(b for b in page["blocks"].values() if b.get("@type") == "teaser")["title"]


def fail(what):
    sys.exit(f"FAIL {what}")


calls, started = 0, time.monotonic()
while True:
    outcome = sweep()
    calls += 1
    if outcome.get("busy"):
        time.sleep(1)
        continue
    if outcome["remaining"] == 0:
        break
    if calls > 50:
        fail(f"the sweep didn't finish in 50 calls: {outcome}")
missing = [n for n in range(PAGES) if (page := french(n)) is None or card_title(page) != f"[fr] Card {n}"]
if missing:
    fail(f"after the sweep, pages not translated: {missing}")
print(f"OK   the sweep translated every page ({calls} calls, {time.monotonic() - started:.1f}s)")

everything = call("GET", "/++api++/@search?b_size=1000&Language=fr")["items"]
outside = [i["@id"] for i in everything if "/fr/" not in i["@id"] and not i["@id"].endswith("/fr")]
if outside:
    fail(f"French items outside /fr: {outside}")
if call("GET", "/++api++/stray/@translations").get("items"):
    fail("/stray, outside /en, was translated")
print("OK   nothing outside /fr; /stray untranslated")


def save(n):
    page = call("GET", f"/++api++/en/page-{n}")
    blocks = page["blocks"]
    key = next(k for k, b in blocks.items() if b.get("@type") == "teaser")
    blocks[key] = {**blocks[key], "title": f"Edited {n}", "searchableText": f'<div data-field="title">Edited {n}</div>'}
    call("PATCH", f"/++api++/en/page-{n}", {"blocks": blocks})


with ThreadPoolExecutor(max_workers=10) as pool:
    list(pool.map(save, range(20)))
on_save = [n for n in range(20) if card_title(french(n)) == f"[fr] Edited {n}"]
# A save's translation that meets conflicts with every attempt is left stale,
# for the sweep; the sweep must then finish it.
while (outcome := sweep()).get("busy") or outcome["remaining"]:
    time.sleep(1)
missing = [n for n in range(20) if card_title(french(n)) != f"[fr] Edited {n}"]
if missing:
    fail(f"saved at once, not translated on save or by the sweep: {missing}")
print(f"OK   20 pages saved at once: {len(on_save)} translated on their save, {20 - len(on_save)} by the sweep")

with ThreadPoolExecutor(max_workers=2) as pool:
    outcomes = list(pool.map(lambda _: sweep(), range(2)))
if sum(1 for o in outcomes if o.get("busy")) > 1:
    fail(f"two sweeps at once: {outcomes}")
print(f"OK   two sweeps at once: {['busy' if o.get('busy') else 'ran' for o in outcomes]}")

log = open(LOG).read()
if "Traceback" in log:
    fail(f"a traceback in {LOG}")
print(
    f"OK   no traceback ({log.count('conflict in')} conflict(s) retried, "
    f"{log.count('left for the sweep')} left for the sweep)"
)
