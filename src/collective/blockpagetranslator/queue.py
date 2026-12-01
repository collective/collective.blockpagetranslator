"""Queueing translation work outside the editor's request (SPIKE).

After a save commits, the item is queued on collective.taskqueue2's Huey
queue; a worker thread in the instance (HUEY_CONSUMER=1) opens its own
database connection and writes in its own transaction. A periodic task is the
sweep that catches what an in-memory queue lost.

This spike only proves the mechanics on Plone 6.2: the task writes a marker
(time and thread) on the item, and the sweep counts its runs on the site.
"""

from collective.taskqueue2.huey_config import huey_taskqueue
from huey import crontab
from plone.app.uuid.utils import uuidToObject
from plone.uuid.interfaces import IUUID
from zope.component.hooks import getSite
from zope.component.hooks import setSite

import logging
import os
import threading
import time
import transaction
import Zope2


logger = logging.getLogger("collective.blockpagetranslator")
logger.setLevel(logging.INFO)  # SPIKE: show what the tasks do


def queue_translation(obj, event) -> None:
    """On save: queue the item once the transaction commits, never before,
    so a save that fails queues nothing and the worker sees what was saved."""
    uid = IUUID(obj, None)
    site = getSite()
    if uid is None or site is None:
        return
    site_path = "/".join(site.getPhysicalPath())

    def after_commit(success: bool) -> None:
        if success:
            translate_item(site_path, uid)

    transaction.get().addAfterCommitHook(after_commit)


def _in_site(site_path: str, work) -> None:
    """Run `work(site)` in its own connection and transaction."""
    app = Zope2.app()
    try:
        transaction.begin()
        site = app.unrestrictedTraverse(site_path)
        setSite(site)
        work(site)
        transaction.commit()
    except BaseException:
        transaction.abort()
        raise
    finally:
        setSite(None)
        app._p_jar.close()


@huey_taskqueue.task()
def translate_item(site_path: str, uid: str) -> None:
    # SPIKE: stands in for a slow translation service.
    time.sleep(float(os.environ.get("BLOCKPAGETRANSLATOR_SPIKE_DELAY", "0")))

    def work(site):
        obj = uuidToObject(uid, unrestricted=True)
        if obj is None:
            logger.warning("translate_item: no item %s", uid)
            return
        obj._blockpagetranslator_spike = (time.time(), threading.current_thread().name)
        logger.info("translate_item: %s on %s", obj.absolute_url_path(), threading.current_thread().name)

    _in_site(site_path, work)


@huey_taskqueue.periodic_task(crontab(minute="*"))
def sweep() -> None:
    app = Zope2.app()
    try:
        sites = [path for path in app.objectIds() if getattr(app[path], "portal_type", "") == "Plone Site"]
    finally:
        app._p_jar.close()
    for path in sites:
        def work(site):
            site._blockpagetranslator_sweeps = getattr(site, "_blockpagetranslator_sweeps", 0) + 1
            logger.info("sweep: /%s run %s", path, site._blockpagetranslator_sweeps)

        _in_site(f"/{path}", work)
