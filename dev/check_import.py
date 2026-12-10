"""Check what an import (dev/import.py) did on the running cluster (by
`make dev-import`).

1. The import's own process translated nothing: right after it committed,
   the French pages still have their old text (the pages it changed are in
   their grace period, so a batch leaves them for now too).
2. While the import ran, the web servers wrote no translation.
3. Then the chain started after it translates every page it changed.
4. No traceback in either server's log.

Usage: check_import.py <var/cluster> <IMPORTED line> <port> <port>.
"""

from datetime import datetime
from pathlib import Path

import base64
import json
import re
import sys
import time
import urllib.request


DEV = Path(sys.argv[1])
started, ended = (float(t) for t in re.search(r"from ([\d.]+) to ([\d.]+)", sys.argv[2]).groups())
PORTS = sys.argv[3:]
PAGES = 30
WAIT = 180
ADMIN = "Basic " + base64.b64encode(b"admin:admin").decode()


def call(path):
    url = path if path.startswith("http") else f"http://localhost:{PORTS[0]}/Plone{path}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "Authorization": ADMIN})
    with urllib.request.urlopen(req, timeout=120) as res:
        return json.loads(res.read())


def card(n):
    for item in call(f"/++api++/en/page-{n}/@translations").get("items", []):
        if item["language"] == "fr":
            page = call(item["@id"])
            return next(b for b in page["blocks"].values() if b.get("@type") == "teaser")["title"]
    return None


def fail(what):
    sys.exit(f"FAIL {what}")


early = [n for n in range(PAGES) if card(n) == f"[fr] Imported {n}"]
if early:
    fail(f"translated straight after the import, by the import or a batch in its grace: {early}")
print("OK   the import translated nothing itself")

during = []
for port in PORTS:
    for line in (DEV / f"{port}.log").read_text().splitlines():
        if "translated " in line and "[collective.blockpagetranslator" in line:
            at = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").timestamp()
            if started <= at <= ended:
                during.append((port, line[:23]))
if during:
    fail(f"the web servers wrote translations while the import ran: {during}")
print(f"OK   no translation written while the import ran ({ended - started:.0f}s)")

deadline = time.monotonic() + WAIT
while time.monotonic() < deadline:
    missing = [n for n in range(PAGES) if card(n) != f"[fr] Imported {n}"]
    if not missing:
        break
    time.sleep(3)
else:
    fail(f"not translated {WAIT}s after the import: {missing}")
print(f"OK   the chain translated every imported page ({time.time() - ended:.0f}s after it committed)")

for port in PORTS:
    if "Traceback" in (DEV / f"{port}.log").read_text():
        fail(f"a traceback in {DEV / f'{port}.log'}")
print("OK   no traceback")
