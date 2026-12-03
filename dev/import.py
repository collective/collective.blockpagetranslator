"""A content import, as a site's script makes one (zconsole, by
`make dev-import`), against the running cluster.

In one long transaction it edits every page under /en, then turns machine
translation on, as a site's profile re-run does, and commits. Run with
machine translation off beforehand (`translator=off`, the safe order: the
web servers' timers have nothing to do while it runs) or left on
(`translator=on`: the timers may translate pages the import is changing).

Prints what it did and when it committed, for dev/check_import.py.
"""

from plone import api
from Testing.makerequest import makerequest
from zope.component.hooks import setSite
from zope.event import notify
from zope.globalrequest import setRequest
from zope.lifecycleevent import ObjectModifiedEvent

import sys
import time
import transaction


SITE = "Plone"
PAGES = 30
TRANSLATOR = "collective.blockpagetranslator.translator"
mode = sys.argv[-1]
if mode not in ("translator=off", "translator=on"):
    raise SystemExit(f"usage: zconsole run <zope.conf> dev/import.py translator=off|on (got {mode!r})")

app = makerequest(globals()["app"])
setRequest(app.REQUEST)
site = app[SITE]
setSite(site)
if mode == "translator=off":
    api.portal.set_registry_record(TRANSLATOR, "")
    transaction.commit()

started = time.time()
for n in range(PAGES):
    page = site["en"][f"page-{n}"]
    blocks = dict(page.blocks)
    key = next(k for k, b in blocks.items() if b.get("@type") == "teaser")
    blocks[key] = {**blocks[key], "title": f"Imported {n}", "searchableText": f'<div data-field="title">Imported {n}</div>'}
    page.blocks = blocks
    notify(ObjectModifiedEvent(page))
    page.reindexObject()
# A long import: the timers keep running meanwhile.
time.sleep(15)
api.portal.set_registry_record(TRANSLATOR, "stub")
transaction.commit()
print(f"IMPORTED {PAGES} pages ({mode}): from {started:.3f} to {time.time():.3f}")
