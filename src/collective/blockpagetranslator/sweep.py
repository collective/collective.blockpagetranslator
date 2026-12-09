"""The sweep: what a save didn't translate in time, what was imported without
a save, and a new language.

A batch finds the stale pages, then translates them, one at a time, for
about BATCH_SECONDS, each page in short transactions of its own
(page_translation). One batch at a time
per site: a claim on the site, in the database, so the web servers' timers
(timer.py) never translate side by side. Its holder renews it, from a thread
of its own, for as long as it runs, however long that is; a claim not renewed
for CLAIM_SECONDS was abandoned (a crash, a restart) and is taken over. A
script that changes the site (an import) holds it too (`held`), so no sweep
writes beside its transaction.

`sweep` runs batches until none are left, another process holds the claim, or
a batch makes no progress: pages that can't be translated (a translator that
refuses them) are logged, not retried forever. `translate-all` runs it from a
shell, for a new language.
"""

from collective.blockpagetranslator import follow
from collective.blockpagetranslator import keepalive
from collective.blockpagetranslator import translate
from collective.blockpagetranslator.ids import keeps_ids
from collective.blockpagetranslator.page_translation import in_site
from collective.blockpagetranslator.translate import is_source
from collective.blockpagetranslator.page_translation import translate_page
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import translator
from collections.abc import Callable
from contextlib import contextmanager
from contextlib import suppress
from persistent.mapping import PersistentMapping
from plone import api
from plone.uuid.interfaces import IUUID
from ZODB.POSException import ConflictError
from zope.annotation.interfaces import IAnnotations

import logging
import sys
import threading
import time
import uuid


logger = logging.getLogger("collective.blockpagetranslator")

CLAIM = "collective.blockpagetranslator.sweep"
BATCH_SECONDS = 10.0
CLAIM_SECONDS = 300.0
# A page changed this recently is being translated by its save (on_save.py):
# a sweep beside it would write the same page. The next round takes it if
# it is still stale.
GRACE_SECONDS = 30.0


# How often a holder waiting for the site looks again.
WAIT_STEP_SECONDS = 0.5
# A holder waiting marks the claim wanted, and refreshes the mark as it
# waits: while the mark is this fresh, nobody else takes the claim, so the
# sweep, which takes it again the moment a batch ends, yields to the waiter.
# A mark not refreshed (its holder gave up or died) is let go.
WANTED = CLAIM + ".wanted"
WANTED_SECONDS = 30.0


class SiteBusy(Exception):
    """Another process holds the site's claim."""


class LostClaim(Exception):
    """The claim was taken over while its holder ran: it wasn't renewed in
    time."""


def claim(site, now: float, by: str = "") -> bool:
    """Claim the site's sweep at `now` (time.time()) for `by`; False if
    another process holds a claim that isn't abandoned. Commits with the
    caller's transaction."""
    annotations = IAnnotations(site)
    held = annotations.get(CLAIM)
    if held is not None and now - held["at"] < CLAIM_SECONDS:
        return False
    wanted = annotations.get(WANTED)
    if wanted is not None and now - wanted["at"] < WANTED_SECONDS:
        if wanted["by"] != by:
            return False  # someone is waiting for it: theirs first
        annotations.pop(WANTED)
    annotations[CLAIM] = PersistentMapping(at=now, by=by)
    return True


def want(site, now: float, by: str) -> None:
    """Mark the site's claim wanted by `by`, waiting for it, at `now`: no one
    else takes it while the mark is fresh (WANTED_SECONDS). Another waiter's
    fresh mark is left: theirs came first. Commits with the caller's
    transaction."""
    annotations = IAnnotations(site)
    wanted = annotations.get(WANTED)
    if wanted is None:
        annotations[WANTED] = PersistentMapping(at=now, by=by)
    elif wanted["by"] == by or now - wanted["at"] >= WANTED_SECONDS:
        # Only the mark itself changes, never the site's annotations.
        wanted["at"] = now
        wanted["by"] = by


def renew(site, now: float, by: str) -> None:
    """Keep `by`'s claim at `now`. Changes only the claim itself, never the
    site's annotations, so it meets no other writer."""
    held = IAnnotations(site).get(CLAIM)
    if held is None or held.get("by") != by:
        raise LostClaim(
            f"{'/'.join(site.getPhysicalPath())}: the sweep's claim was taken over"
        )
    held["at"] = now


def release(site, by: str = "") -> None:
    held = IAnnotations(site).get(CLAIM)
    if held is not None and held.get("by") == by:
        IAnnotations(site).pop(CLAIM)


def unwant(site, by: str) -> None:
    """Take back `by`'s mark: it waits no more."""
    wanted = IAnnotations(site).get(WANTED)
    if wanted is not None and wanted["by"] == by:
        IAnnotations(site).pop(WANTED)


class Lease:
    """The site's claim for as long as it is held: renewed from a thread of
    its own every third of CLAIM_SECONDS. While it is held, the web server is
    kept up, if the site asks (keepalive.py)."""

    def __init__(self, site_path: str):
        self.site_path = site_path
        self.by = uuid.uuid4().hex
        self._stopping = threading.Event()
        self._renewing: threading.Thread | None = None
        self._lost: LostClaim | None = None
        self._keepalive: keepalive.KeepAlive | None = None

    def acquire(self) -> bool:
        # Read before the claim is taken: a setting that can't be used fails
        # with no claim left behind.
        alive = keepalive.from_environ()
        if not in_site(
            self.site_path, lambda site: claim(site, time.time(), self.by), commit=True
        ):
            return False
        self._renewing = threading.Thread(
            target=self._renew, name="blockpagetranslator-claim", daemon=True
        )
        self._renewing.start()
        if alive is not None:
            alive.start()
            self._keepalive = alive
        return True

    def _renew(self) -> None:
        while not self._stopping.wait(CLAIM_SECONDS / 3):
            try:
                in_site(
                    self.site_path,
                    lambda site: renew(site, time.time(), self.by),
                    commit=True,
                )
            except LostClaim as lost:
                logger.error("%s", lost)
                self._lost = lost
                return

    def release(self) -> None:
        if self._keepalive is not None:
            self._keepalive.stop()
        self._stopping.set()
        self._renewing.join()
        in_site(self.site_path, lambda site: release(site, self.by), commit=True)
        if self._lost is not None:
            raise self._lost


@contextmanager
def held(site_path: str, wait: float = 0.0, on_wait: Callable[[], None] | None = None):
    """Hold the site's claim, so no sweep writes, while the block runs:
    waiting up to `wait` seconds for a sweep's batch to end, ahead of the
    sweep's next batch (the claim is wanted meanwhile: want) (`on_wait` is
    called once, when it starts waiting), then SiteBusy. A claim lost meanwhile
    raises LostClaim when the block ends, unless the block raised: its error
    is the one its caller must see, and the loss is logged."""
    lease = Lease(site_path)
    deadline = time.monotonic() + wait
    waiting = False
    while not lease.acquire():
        if time.monotonic() >= deadline:
            if waiting:
                in_site(site_path, lambda site: unwant(site, lease.by), commit=True)
            raise SiteBusy(f"{site_path}: a sweep holds it")
        if not waiting and on_wait is not None:
            on_wait()
        waiting = True
        # Wanted: the sweep lets the claim go at its batch's end and doesn't
        # take it again while this waits.
        in_site(site_path, lambda site: want(site, time.time(), lease.by), commit=True)
        time.sleep(WAIT_STEP_SECONDS)
    try:
        yield
    except BaseException:
        # A lost claim was logged where it was found; the block's error goes on.
        with suppress(LostClaim):
            lease.release()
        raise
    lease.release()


def stale_pages(site) -> list[tuple[str, str]]:
    """(path, uid) of each source page with a machine language to make or
    update (its words, or anything else: follow.out_of_date). First the items
    a site finds by path (in a folder that keeps its translations' ids: its
    templates, which every page draws its layout from), then breadth first:
    shallower pages first, then in path order. A language's top pages, and
    the templates every page draws its layout from (two levels down), are
    made before anything deeper; in path order a new language's templates came
    near the end, and its pages failed until they were made. Not one changed
    in the last GRACE_SECONDS."""
    if translator() is None:
        return []
    default = api.portal.get_registry_record("plone.default_language")
    languages = [language for language in machine_languages() if language != default]
    found = []
    now = time.time()
    for brain in site.portal_catalog.unrestrictedSearchResults(
        Language=default, sort_on="path"
    ):
        page = brain._unrestrictedGetObject()
        if not is_source(page):
            continue
        if now - page.modified().timeTime() < GRACE_SECONDS:
            continue  # its save is translating it
        for language in languages:
            if translate.plan(page, language).texts:
                break
            if follow.out_of_date(page, language):
                break
        else:
            continue
        found.append((
            not keeps_ids(page),
            "/".join(page.getPhysicalPath()),
            IUUID(page),
        ))
    # What a site finds by path first (its templates), then breadth first.
    found.sort(key=lambda item: (item[0], item[1].count("/"), item[1]))
    return [(path, uid) for _, path, uid in found]


def batch(site_path: str, seconds: float = BATCH_SECONDS) -> dict:
    """One batch: `{"translated": [paths], "remaining": [paths]}`, with
    `"conflicted": [paths]` when pages' writes met editors' saves (left for a
    later round), `"deleted"` and `"kept"` when translations of sources that
    are gone were found (follow.remove_orphans), or `{"busy": True}` when
    another process holds the site's claim. Run in a thread with no
    transaction of its own (page_translation)."""
    lease = Lease(site_path)
    if not lease.acquire():
        return {"busy": True}
    started = time.time()
    logger.info("sweep batch on %s: started at %.3f", site_path, started)
    try:
        orphans = in_site(site_path, follow.remove_orphans, commit=True)
        # Finding them reads every source page, which can take longer than
        # a batch: its time is for translating, and starts after.
        stale = in_site(site_path, stale_pages, commit=False)
        deadline = time.monotonic() + seconds
        translated, conflicted = [], []
        for path, uid in stale:
            if time.monotonic() >= deadline:
                break
            try:
                done = translate_page(
                    site_path, uid, deadline=time.monotonic() + seconds, retry=False
                )
            except ConflictError:
                conflicted.append(path)  # editors are saving: a later round
                continue
            if done:
                translated.append(path)
        remaining = [path for path, _ in in_site(site_path, stale_pages, commit=False)]
        outcome = {"translated": translated, "remaining": remaining}
        if conflicted:
            outcome["conflicted"] = conflicted
        outcome.update({key: paths for key, paths in orphans.items() if paths})
        return outcome
    finally:
        lease.release()
        logger.info(
            "sweep batch on %s: from %.3f to %.3f", site_path, started, time.time()
        )


def sweep(site_path: str, batch_seconds: float = BATCH_SECONDS) -> dict:
    """Batches until none are left, the site is busy, or one makes no
    progress."""
    translated: list[str] = []
    while True:
        outcome = batch(site_path, batch_seconds)
        if outcome.get("busy"):
            return {"busy": True, "translated": translated}
        translated += outcome["translated"]
        if not outcome["remaining"]:
            return {"translated": translated, "remaining": []}
        if not outcome["translated"] and outcome.get("conflicted"):
            logger.info(
                "%s: editors are saving; %d page(s) wait for the next round",
                site_path,
                len(outcome["remaining"]),
            )
            return {"translated": translated, "remaining": outcome["remaining"]}
        if not outcome["translated"]:
            logger.warning(
                "%s: %d page(s) could not be translated: %s",
                site_path,
                len(outcome["remaining"]),
                ", ".join(outcome["remaining"][:20]),
            )
            return {"translated": translated, "remaining": outcome["remaining"]}


def main(argv: list[str] = sys.argv) -> int:
    """`translate-all <zope.conf> <site path>`: sweep the site until nothing
    is left, from a shell (a new language). Exits 1 if pages could not be
    translated, 2 if the site is busy."""
    import Zope2
    from Zope2.Startup.run import make_wsgi_app

    if len(argv) != 3:
        print("usage: translate-all <zope.conf> <site path>", file=sys.stderr)
        return 2
    make_wsgi_app({}, argv[1])
    Zope2.app()._p_jar.close()
    outcome = sweep(argv[2])
    print(f"translated {len(outcome['translated'])} page(s)")
    if outcome.get("busy"):
        print("busy: another process is sweeping this site", file=sys.stderr)
        return 2
    if outcome["remaining"]:
        print(
            f"{len(outcome['remaining'])} page(s) could not be translated",
            file=sys.stderr,
        )
        return 1
    return 0
