"""Translation on save, in a web server (where the sweep's timer is set, see
timer.py; a script's saves are left to the timers): once a save of a page in
the site's default language commits, the page is translated in the same
request (page_translation), in a thread of its own that the request waits
for, up to TIME_LIMIT seconds.

The save has committed before anything is translated, so a translator that
fails or is slow never fails it: what isn't done in time is left stale, and
the sweep (sweep.py) does it.
"""

from collective.blockpagetranslator import timer
from collective.blockpagetranslator.page_translation import is_source
from collective.blockpagetranslator.page_translation import translate_page
from collective.blockpagetranslator.settings import translator
from plone.app.multilingual.interfaces import ITranslatable
from plone.restapi.behaviors import IBlocks
from plone.uuid.interfaces import IUUID
from ZODB.POSException import ConflictError
from zope.component.hooks import getSite
from zope.container.interfaces import IContainerModifiedEvent

import logging
import os
import threading
import time
import transaction

logger = logging.getLogger("collective.blockpagetranslator")

# The pages a transaction has hooked for translation (Transaction.data).
_HOOKED = object()

# Seconds the save's request waits for its translation.
TIME_LIMIT = 5.0


def translate_on_save(obj, event) -> None:
    # What the object is first: a Plone site being created is Dexterity too,
    # and has no settings yet.
    if not (IBlocks.providedBy(obj) and ITranslatable.providedBy(obj)):
        return
    # A child added to or removed from it: none of its own blocks changed
    # (the home page, /en, gets one for every page added to it).
    if IContainerModifiedEvent.providedBy(event):
        return
    # Only in a web server, where the sweep's timer is set: a script (the
    # release, an import) saves many pages in one go, and the timers
    # translate them.
    if not os.environ.get(timer.SETTING):
        return
    if translator() is None or not is_source(obj):
        return
    site_path = "/".join(getSite().getPhysicalPath())
    uid = IUUID(obj)
    # Once per page per transaction: making a page and saving it in one go
    # fires both its added and its modified events.
    current = transaction.get()
    try:
        hooked = current.data(_HOOKED)
    except KeyError:
        hooked = set()
        current.set_data(_HOOKED, hooked)
    if uid in hooked:
        return
    hooked.add(uid)

    def after_commit(success: bool) -> None:
        if not success:
            return
        deadline = time.monotonic() + TIME_LIMIT
        # An error in it is the thread's own, logged as such: the save has
        # committed, and the page stays stale, for the sweep.
        worker = threading.Thread(
            target=_translate,
            args=(site_path, uid, deadline),
            name="blockpagetranslator",
            daemon=True,
        )
        worker.start()
        worker.join(timeout=TIME_LIMIT)

    transaction.get().addAfterCommitHook(after_commit)


def _translate(site_path: str, uid: str, deadline: float) -> None:
    try:
        translate_page(site_path, uid, deadline, retry=True)
    except ConflictError:
        # Still conflicting at its time limit: other editors are busy. The
        # page stays stale, for the sweep.
        logger.warning(
            "translating %s after its save met conflicts; left for the sweep", uid
        )
