"""Check the local harness's two running web servers (by `make dev-check`).

Through HTTP, as visitors and editors would, and from the servers' logs:
1. the sweep's timers, with no call from here, translate every English page;
2. nothing is made outside /fr, and /stray (outside /en) isn't translated;
3. three editors saving at once, on both servers, four pages each: every
   save succeeds, and every page ends up translated, on its save or by a
   timer;
4. no two sweep batches ever ran at the same time, on either server;
5. no traceback in either server's log.

Usage: check.py <var/dev> <port> <port>. Exits non-zero, naming what failed.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import base64
import json
import re
import sys
import time
import urllib.error
import urllib.request


DEV = Path(sys.argv[1])
PORTS = sys.argv[2:]
PAGES = 30
WAIT = 120
ADMIN = "Basic " + base64.b64encode(b"admin:admin").decode()


def base(port):
    return f"http://localhost:{port}/Plone"


def call(port, method, path, body=None):
    """`path` under the site, or an absolute URL the site answered with."""
    req = urllib.request.Request(
        path if path.startswith("http") else base(port) + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json", "Authorization": ADMIN},
    )
    with urllib.request.urlopen(req, timeout=120) as res:
        raw = res.read()
        return json.loads(raw) if raw else None


def french(n):
    for item in call(PORTS[0], "GET", f"/++api++/en/page-{n}/@translations").get("items", []):
        if item["language"] == "fr":
            return call(PORTS[0], "GET", item["@id"])
    return None


def card_title(page):
    return next(b for b in page["blocks"].values() if b.get("@type") == "teaser")["title"]


def fail(what):
    sys.exit(f"FAIL {what}")


def wait_until(what, pages, expected):
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        missing = [n for n in pages if (page := french(n)) is None or card_title(page) != expected(n)]
        if not missing:
            return
        time.sleep(2)
    fail(f"{what}: not done in {WAIT}s for pages {missing}")


started = time.monotonic()
wait_until("the timers translate every page", range(PAGES), lambda n: f"[fr] Card {n}")
print(f"OK   the timers translated every page ({time.monotonic() - started:.0f}s)")

everything = call(PORTS[0], "GET", "/++api++/@search?b_size=1000&Language=fr")["items"]
outside = [i["@id"] for i in everything if "/fr/" not in i["@id"] and not i["@id"].endswith("/fr")]
if outside:
    fail(f"French items outside /fr: {outside}")
if call(PORTS[0], "GET", "/++api++/stray/@translations").get("items"):
    fail("/stray, outside /en, was translated")
print("OK   nothing outside /fr; /stray untranslated")


EDITORS = 3
PAGES_EACH = 4


def save(n):
    port = PORTS[n % len(PORTS)]
    page = call(port, "GET", f"/++api++/en/page-{n}")
    blocks = page["blocks"]
    key = next(k for k, b in blocks.items() if b.get("@type") == "teaser")
    blocks[key] = {**blocks[key], "title": f"Edited {n}", "searchableText": f'<div data-field="title">Edited {n}</div>'}
    try:
        call(port, "PATCH", f"/++api++/en/page-{n}", {"blocks": blocks})
    except urllib.error.HTTPError as error:
        return (n, error.code)
    return None


def editor(first):
    # One editor saves their pages one after another.
    return [r for r in (save(n) for n in range(first, EDITORS * PAGES_EACH, EDITORS)) if r]


with ThreadPoolExecutor(max_workers=EDITORS) as pool:
    failed = [r for rs in pool.map(editor, range(EDITORS)) for r in rs]
if failed:
    fail(f"editors' saves failed: {failed}")
edited = range(EDITORS * PAGES_EACH)
on_save = [n for n in edited if card_title(french(n)) == f"[fr] Edited {n}"]
wait_until(f"{EDITORS} editors saving at once", edited, lambda n: f"[fr] Edited {n}")
print(f"OK   {EDITORS} editors saving at once, {len(edited)} saves: all saved; {len(on_save)} translated on their save, {len(edited) - len(on_save)} by a timer")

logs = {port: (DEV / f"{port}.log").read_text() for port in PORTS}
batches = sorted(
    (float(start), float(end), port)
    for port, log in logs.items()
    for start, end in re.findall(r"sweep batch on \S+: from ([\d.]+) to ([\d.]+)", log)
)
overlaps = [(a, b) for a, b in zip(batches, batches[1:], strict=False) if b[0] < a[1]]
if overlaps:
    fail(f"sweep batches overlapped: {overlaps}")
by_port = {port: sum(1 for *_, p in batches if p == port) for port in PORTS}
print(f"OK   {len(batches)} sweep batches, none at the same time (per server: {by_port})")

for port, log in logs.items():
    if "Traceback" in log:
        fail(f"a traceback in {DEV / f'{port}.log'}")
retried = sum(log.count("conflict in") for log in logs.values())
left = sum(log.count("left for the sweep") for log in logs.values())
print(f"OK   no traceback ({retried} conflict(s) retried, {left} left for the sweep)")
