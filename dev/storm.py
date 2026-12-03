"""A stress measurement, by hand (`make dev-storm`), not a check: once the
timers have translated a fresh site, 20 pages saved at once on both servers,
with machine translation on or off. Prints how many editors' saves failed,
to compare the two.

Usage: storm.py <on|off> <port> <port>.
"""

from concurrent.futures import ThreadPoolExecutor

import base64
import json
import sys
import time
import urllib.error
import urllib.request


MODE = sys.argv[1]
if MODE not in ("on", "off"):
    raise SystemExit(f"usage: storm.py on|off <port> <port> (got {MODE!r})")
PORTS = sys.argv[2:]
PAGES = 30
SAVES = 20
WAIT = 120
ADMIN = "Basic " + base64.b64encode(b"admin:admin").decode()


def call(port, method, path, body=None):
    req = urllib.request.Request(
        f"http://localhost:{port}/Plone{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json", "Authorization": ADMIN},
    )
    with urllib.request.urlopen(req, timeout=120) as res:
        raw = res.read()
        return json.loads(raw) if raw else None


def has_french(n):
    items = call(PORTS[0], "GET", f"/++api++/en/page-{n}/@translations").get("items", [])
    return any(item["language"] == "fr" for item in items)


deadline = time.monotonic() + WAIT
while not all(has_french(n) for n in range(PAGES)):
    if time.monotonic() > deadline:
        raise SystemExit(f"the timers had not translated the site after {WAIT}s")
    time.sleep(2)
if MODE == "off":
    call(PORTS[0], "PATCH", "/++api++/@registry", {"collective.blockpagetranslator.translator": ""})


def save(n):
    port = PORTS[n % len(PORTS)]
    page = call(port, "GET", f"/++api++/en/page-{n}")
    blocks = page["blocks"]
    key = next(k for k, b in blocks.items() if b.get("@type") == "teaser")
    blocks[key] = {**blocks[key], "title": f"Storm {n}", "searchableText": f'<div data-field="title">Storm {n}</div>'}
    try:
        call(port, "PATCH", f"/++api++/en/page-{n}", {"blocks": blocks})
    except urllib.error.HTTPError as error:
        return (n, error.code)
    return None


with ThreadPoolExecutor(max_workers=10) as pool:
    failed = [r for r in pool.map(save, range(SAVES)) if r]
print(f"STORM translation {MODE}: {len(failed)} of {SAVES} saves failed {failed}")
