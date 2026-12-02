"""The sweep's timer: a thread in the web server that sweeps every Plone site
every BLOCKPAGETRANSLATOR_SWEEP_SECONDS (sweep.py). Each web server has one;
the site's claim makes sure only one sweeps a site at a time.

Only where the setting is given, which a site does on its web server's start
command and never for a script: the release, an import and every zconsole
script start Zope too, and must not sweep beside their own writes. A
suspended machine's timer waits with it: nothing is saved there meanwhile,
and what is stale is swept when the machine next wakes.
"""

from collective.blockpagetranslator.sweep import sweep
from dataclasses import dataclass
from ZODB.POSException import ConflictError

import logging
import os
import threading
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


def _sites() -> list[str]:
    app = Zope2.app()
    try:
        return [
            "/".join(obj.getPhysicalPath())
            for obj in app.objectValues()
            if getattr(obj, "portal_type", None) == "Plone Site"
        ]
    finally:
        app._p_jar.close()


def _run(every: float, stopping: threading.Event) -> None:
    while not stopping.wait(every):
        for site_path in _sites():
            try:
                sweep(site_path)
            except ConflictError:
                # Other writers busy with every attempt: the next round.
                logger.info("sweeping %s met conflicts; next round", site_path)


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
