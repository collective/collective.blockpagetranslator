"""Translation on save, in a web server (where the sweep's chain is set, see
chain.py; a script's saves are left to the chain): once a save of a page in
the site's default language commits, the page is translated in the same
request (page_translation), in a thread of its own that the request waits
for, up to TIME_LIMIT seconds.

The save has committed before anything is translated, so a translator that
fails or is slow never fails it: what isn't done in time is left stale, and
a chain is started for it (chain.py), once the page is old enough for a batch
to take (sweep.GRACE_SECONDS).
"""

from collective.blockpagetranslator import chain
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator.translate import is_source
from collective.blockpagetranslator.page_translation import in_site
from collective.blockpagetranslator.page_translation import translate_page
from collective.blockpagetranslator.settings import translator
from plone.app.multilingual.interfaces import ITranslatable
from plone.restapi.behaviors import IBlocks
from plone.uuid.interfaces import IUUID
from ZODB.POSException import ConflictError
from zope.component.hooks import getSite
from zope.container.interfaces import IContainerModifiedEvent

import logging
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
    # Only in a web server, where the sweep's chain is set: a script (the
    # release, an import) saves many pages in one go, and the chain
    # translates them.
    if not chain.configured():
        return
    if translator() is None or not is_source(obj):
        return
    site_path = "/".join(getSite().getPhysicalPath())
    page_path = "/".join(obj.getPhysicalPath())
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
        if worker.is_alive() or _still_stale(site_path, page_path):
            chain.start(site_path, delay=sweep.GRACE_SECONDS)

    transaction.get().addAfterCommitHook(after_commit)


def _still_stale(site_path: str, page_path: str) -> bool:
    """Whether the page is stale in any machine language after its save's
    translation: a language that failed, or wasn't done in time."""
    return bool(
        in_site(site_path, lambda site: sweep.why_stale(site, page_path), commit=False)
    )


def _translate(site_path: str, uid: str, deadline: float) -> None:
    try:
        translate_page(site_path, uid, deadline, retry=True)
    except ConflictError:
        # Still conflicting at its time limit: other editors are busy. The
        # page stays stale, for the sweep.
        logger.warning(
            "translating %s after its save met conflicts; left for the sweep", uid
        )
        return
