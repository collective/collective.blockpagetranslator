"""The sweep's timer: a thread in the web server that sweeps every Plone site
every BLOCKPAGETRANSLATOR_SWEEP_SECONDS (sweep.py). Each web server has one;
the site's claim makes sure only one sweeps a site at a time.

Only where the setting is given, which a site does on its web server's start
command and never for a script: the release, an import and every zconsole
script start Zope too, and must not sweep beside their own writes. It sweeps
when the server starts, then whenever an interval has passed by the wall
clock, so also soon after a suspended machine resumes: nothing is saved there
while it's suspended, and what is stale is swept when it next wakes.
"""

from collective.blockpagetranslator.sweep import sweep
from dataclasses import dataclass
from ZODB.POSException import ConflictError

import logging
import os
import threading
import time
import Zope2


logger = logging.getLogger("collective.blockpagetranslator")

SETTING = "BLOCKPAGETRANSLATOR_SWEEP_SECONDS"


@dataclass
class Running:
    thread: threading.Thread
    stopping: threading.Event

    def stop(self) -> None:
        self.stopping.set()
        self.thread.join()


def _sites_in(container) -> list[str]:
    """The Plone sites in `container` and in its folders, at any depth: a
    hosting setup may keep its sites in folders (a database mounted at
    /<slot>/mnt) rather than at the Zope root. A site's own content is never
    looked into."""
    found = []
    for obj in container.objectValues():
        if getattr(obj, "portal_type", None) == "Plone Site":
            found.append("/".join(obj.getPhysicalPath()))
        elif obj.meta_type == "Folder":
            found += _sites_in(obj)
    return found


def _sites() -> list[str]:
    app = Zope2.app()
    try:
        return _sites_in(app)
    finally:
        app._p_jar.close()


# How often the timer looks at the clock. A suspended machine's process
# resumes where it was, mid-wait, and the wait's clock (monotonic) doesn't
# count the time it was suspended: the wall clock does.
TICK_SECONDS = 15.0


def _run(every: float, stopping: threading.Event) -> None:
    # A sweep as soon as the server starts, and whenever an interval has
    # passed by the wall clock, looked at every TICK_SECONDS: so a server that
    # suspends when idle sweeps soon after it starts or resumes, before it can
    # be suspended again. A sweep keeps its server up (keepalive.py) until
    # nothing is left, so whatever wakes the server finishes the work.
    last = None
    while not stopping.is_set():
        if last is None or time.time() - last >= every:
            last = time.time()
            for site_path in _sites():
                try:
                    sweep(site_path)
                except ConflictError:
                    # Other writers busy with every attempt: the next round.
                    logger.info("sweeping %s met conflicts; next round", site_path)
        stopping.wait(min(every, TICK_SECONDS))


def start(event) -> Running | None:
    """On the process starting (zope.processlifetime): the timer, if the
    setting is given."""
    every = os.environ.get(SETTING)
    if not every:
        return None
    stopping = threading.Event()
    thread = threading.Thread(
        target=_run,
        args=(float(every), stopping),
        name="blockpagetranslator-sweep",
        daemon=True,
    )
    thread.start()
    logger.info("sweeping every %s seconds", every)
    return Running(thread, stopping)
