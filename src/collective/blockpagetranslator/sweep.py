"""The sweep: what a save didn't translate in time, what was imported without
a save, and a new language.

A batch finds the stale pages, then translates them, one at a time, for
about BATCH_SECONDS, each page in short transactions of its own
(page_translation). The batch's time only decides whether to start another
page: a page has PAGE_SECONDS of its own (a long page into several languages,
its requests split and retried, can take longer than a batch). One batch at a time
per site: a claim on the site, in the database, so the web servers' batches
(chain.py) never translate side by side. Its holder renews it, from a thread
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
from collective.blockpagetranslator import links
from collective.blockpagetranslator import translate
from collective.blockpagetranslator import languages
from collective.blockpagetranslator.ids import keeps_ids
from collective.blockpagetranslator.page_translation import in_site
from collective.blockpagetranslator.page_translation import translate_page
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import translator
from collective.blockpagetranslator.settings import translator_id
from collective.blockpagetranslator.translators import TranslatorAccountError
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
PAGE_SECONDS = 60.0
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
    its own every third of CLAIM_SECONDS."""

    def __init__(self, site_path: str):
        self.site_path = site_path
        self.by = uuid.uuid4().hex
        self._stopping = threading.Event()
        self._renewing: threading.Thread | None = None
        self._lost: LostClaim | None = None

    def acquire(self) -> bool:
        if not in_site(
            self.site_path, lambda site: claim(site, time.time(), self.by), commit=True
        ):
            return False
        self._renewing = threading.Thread(
            target=self._renew, name="blockpagetranslator-claim", daemon=True
        )
        self._renewing.start()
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


# plone.app.multilingual's language folder type.
LANGUAGE_ROOT = "LRF"


def _sources(site, default: str):
    """The catalog's source items (translate.is_source): pages with blocks
    and files and images that can be translated, in the default language's
    folder, it included."""
    return translate.sources(site, default)


def _translations(site, groups: list[str], languages: list[str]) -> dict:
    """{translation group: {language: brain}} of `groups`' members in
    `languages`, from the catalog."""
    found: dict = {}
    if not groups or not languages:
        return found
    for brain in site.portal_catalog.unrestrictedSearchResults(
        TranslationGroup=groups, Language=languages
    ):
        found.setdefault(brain.TranslationGroup, {})[brain.Language] = brain
    return found


def _misplaced(member, parent_members: dict, language: str) -> bool:
    """Whether a translation is not in its source's folder's translation (its
    source moved since it was written: a move keeps a page's date). Read from
    the catalog: the translation's path, and the folder's translation's."""
    folder = parent_members.get(language)
    if folder is None:
        return False  # the folder has no translation here: placed by the write
    return member.getPath().rsplit("/", 1)[0] != folder.getPath()


def _stale_in(
    source,
    members: dict,
    languages: list[str],
    parent_members: dict | None = None,
    linked: dict | None = None,
) -> list[str]:
    """The machine languages `source` (a brain) is stale in: no member of its
    group in the language, or a machine translation older than its source
    (its source changed since it was written: saved, or brought in by an
    import, which dates what it writes). A person's translation is never
    stale: the catalog can't tell it from machine translation, so whether one
    is a person's is read only for those older than their source."""
    return [
        language
        for language in languages
        if _is_stale(
            source,
            members.get(language),
            parent_members or {},
            language,
            (linked or {}).get(language),
        )
    ]


def _is_stale(source, member, parent_members: dict, language: str, linked=None) -> bool:
    """`linked`: when an item the source links to was last translated into
    `language` (links.py): a translation older than that may link to the
    item, not its translation."""
    if member is None:
        return True
    gave_up = getattr(member, translate.GIVEN_UP_BY)
    if gave_up and set(gave_up) - {translator_id()}:
        return True  # given up by another translator: this one may manage it
    changed = (
        member.modified < source.modified
        or (linked is not None and member.modified < linked)
        or _misplaced(member, parent_members, language)
    )
    return changed and not translate.made_by_hand(member._unrestrictedGetObject())


def _home_is_stale(brain, languages: list[str]) -> bool:
    """The default language's folder is translated as the home page into
    each language's folder (home.py), which is no translation made on its
    own: it is checked as written. One page per site."""
    page = brain._unrestrictedGetObject()
    return any(
        translate.plan(page, language).texts or follow.out_of_date(page, language)
        for language in languages
    )


def stale_languages(site, page) -> list[str]:
    """The machine languages `page`, a source, is stale in (stale_pages)."""
    default = api.portal.get_registry_record("plone.default_language")
    languages = [language for language in machine_languages() if language != default]
    uid = IUUID(page)
    [brain] = site.portal_catalog.unrestrictedSearchResults(UID=uid)
    members = _translations(site, [brain.TranslationGroup], languages)
    linked = links.translated_since_for(site, page, default, languages)
    return _stale_in(
        brain, members.get(brain.TranslationGroup, {}), languages, linked=linked
    )


def why_stale(site, path: str) -> dict[str, str]:
    """Why the source page at `path` is stale, language by language: what
    stale_pages found, in words, for the log of pages the sweep can't
    finish."""
    default = api.portal.get_registry_record("plone.default_language")
    languages = [language for language in machine_languages() if language != default]
    catalog = site.portal_catalog
    [brain] = catalog.unrestrictedSearchResults(path={"query": path, "depth": 0})
    page = brain._unrestrictedGetObject()
    if brain.portal_type == LANGUAGE_ROOT:
        return {
            language: "the home page is out of date"
            for language in languages
            if _home_is_stale(brain, [language])
        }
    members = _translations(site, [brain.TranslationGroup], languages).get(
        brain.TranslationGroup, {}
    )
    parents = catalog.unrestrictedSearchResults(
        path={"query": path.rsplit("/", 1)[0], "depth": 0}
    )
    parent_group = parents[0].TranslationGroup if parents else None
    parent_members = (
        _translations(site, [parent_group], languages).get(parent_group, {})
        if parent_group
        else {}
    )
    linked = links.translated_since_for(site, page, default, languages)
    reasons = {}
    for language in languages:
        member = members.get(language)
        if not _is_stale(brain, member, parent_members, language, linked.get(language)):
            continue
        if member is None:
            reasons[language] = "no translation"
            continue
        why = []
        if member.modified < brain.modified:
            plan = translate.plan(page, language)
            nothing = not plan.texts and not follow.out_of_date(page, language)
            why.append(
                "older than its source" + (", with nothing to write" if nothing else "")
            )
        if language in linked and member.modified < linked[language]:
            why.append("older than an item it links to's translation")
        if _misplaced(member, parent_members, language):
            why.append(
                f"at {member.getPath()}, not in its folder's translation "
                f"{parent_members[language].getPath()}"
            )
        reasons[language] = "; ".join(why)
    return reasons


def stale_pages(site) -> list[tuple[str, str]]:
    """(path, uid) of each page _stale finds, in its order."""
    return [(position[2], uid) for position, uid in _stale(site)]


def _stale(site) -> list[tuple[tuple[bool, int, str], str]]:
    """(position, uid) of each source page with a machine language to make or
    update, found by search: by the catalog's translation groups and modified
    dates, no translation built. A source is stale in a machine language when
    its translation group has no member in it, or that machine translation is
    older than its source, or than the newest translation of an item its
    source links to (links.py: writing it now may switch the link).

    First the items a site finds by path (in a folder that keeps its
    translations' ids: its templates, which every page draws its layout from),
    then breadth first: shallower pages first, then in path order. A page's
    position is what it is sorted by, so a scan can go on after it. Not one
    changed in the last GRACE_SECONDS: its save is translating it."""
    if translator() is None:
        return []
    default = api.portal.get_registry_record("plone.default_language")
    languages = [language for language in machine_languages() if language != default]
    if not languages:
        return []
    sources = [
        brain
        for brain in _sources(site, default)
        if time.time() - brain.modified.timeTime() >= GRACE_SECONDS
    ]
    groups = sorted({
        brain.TranslationGroup for brain in sources if brain.TranslationGroup
    })
    members = _translations(site, groups, languages)
    groups_by_path = {brain.getPath(): brain.TranslationGroup for brain in sources}

    linked = links.translated_since(site, default, languages)

    def parent_members(brain) -> dict:
        group = groups_by_path.get(brain.getPath().rsplit("/", 1)[0])
        return members.get(group, {}) if group else {}

    stale = [
        brain
        for brain in sources
        if (
            _home_is_stale(brain, languages)
            if brain.portal_type == LANGUAGE_ROOT
            else _stale_in(
                brain,
                members.get(brain.TranslationGroup, {}),
                languages,
                parent_members(brain),
                linked.get(brain.UID),
            )
        )
    ]
    # Only the stale are opened, to see whether a site finds them by path.
    return sorted(
        (
            (
                not keeps_ids(brain._unrestrictedGetObject()),
                brain.getPath().count("/"),
                brain.getPath(),
            ),
            brain.UID,
        )
        for brain in stale
    )


def still_stale(site, uid: str) -> bool:
    """Whether the source page `uid` (on a list made earlier) is still stale
    in a machine language: not gone, not changed in the last GRACE_SECONDS
    (its save is translating it), and not translated since."""
    found = site.portal_catalog.unrestrictedSearchResults(UID=uid)
    if not found:
        return False
    [brain] = found
    if time.time() - brain.modified.timeTime() < GRACE_SECONDS:
        return False
    return bool(stale_languages(site, brain._unrestrictedGetObject()))


def _one_page(site_path: str, path: str, uid: str, check: bool) -> str:
    """Translate one stale page of a batch: "translated"; "passed" (nothing
    written: with `check`, a page on a list made earlier that isn't stale any
    more); "conflicted" (editors are saving: a later round); or "failed" (its
    translation raised: logged with its error, left stale, and found again by
    the next scan, so a bug in one page doesn't stop the site's)."""
    if check and not in_site(
        site_path, lambda site: still_stale(site, uid), commit=False
    ):
        return "passed"
    try:
        done = translate_page(
            site_path, uid, deadline=time.monotonic() + PAGE_SECONDS, retry=False
        )
    except ConflictError:
        return "conflicted"
    except TranslatorAccountError:
        # Not this page's: every page would fail the same (the batch stops).
        raise
    except Exception:
        logger.exception("translating %s failed; left stale", path)
        return "failed"
    if not done:
        return "passed"
    return "given up" if all("given_up" in r for r in done.values()) else "translated"


def batch(
    site_path: str,
    seconds: float = BATCH_SECONDS,
    pages: list[tuple[str, str]] | None = None,
    rescan: bool = True,
    after: tuple[bool, int, str] | None = None,
    passed_on: int | None = None,
) -> dict:
    """One batch: `{"translated": [paths], "remaining": [paths], "left":
    [(path, uid)]}`, with `"failed": [paths]` when a page's translation
    raised (logged, left stale), `"conflicted": [paths]` when pages' writes
    met editors' saves (left for a later round), `"deleted"` and `"kept"` when
    translations of sources that are gone were found (follow.remove_orphans),
    or `{"busy": True}` when another process holds the site's claim. Run in a
    thread with no transaction of its own (page_translation).

    Without `pages` it scans for the stale pages (stale_pages), and when done
    shows the languages that are ready; with them (path, uid), a list a scan
    made earlier, it takes them in order, each only if it is still stale
    (still_stale). It translates one page at least, however long finding
    them took. `left` is what the batch didn't reach. `remaining` is a scan
    made again after the batch, with `rescan`; otherwise, `left`'s paths.
    `"unchanged": [paths]` are pages a scan found for which nothing was
    written.

    A chain's scan (chain.py) goes on after a position in the order
    (`after`: _stale), and `"after"` in its outcome is the position of the
    last of the `passed_on` pages the next batches take, when `left` has more:
    where the scan after them goes on."""
    lease = Lease(site_path)
    if not lease.acquire():
        return {"busy": True}
    started = time.time()
    logger.info("sweep batch on %s: started at %.3f", site_path, started)
    try:
        scanned = pages is None
        orphans = (
            in_site(site_path, follow.remove_orphans, commit=True) if scanned else {}
        )
        # Finding them reads every source page, which can take longer than
        # a batch: its time is for translating, and starts after.
        positions: list[tuple[bool, int, str]] = []
        if scanned:
            found = [
                (position, uid)
                for position, uid in in_site(site_path, _stale, commit=False)
                if after is None or position > tuple(after)
            ]
            positions = [position for position, _ in found]
            stale = [(position[2], uid) for position, uid in found]
        else:
            stale = [tuple(page) for page in pages]
        deadline = time.monotonic() + seconds
        results: dict[str, list[str]] = {
            "translated": [],
            "given up": [],
            "conflicted": [],
            "failed": [],
            "passed": [],
        }
        reached = 0
        for path, uid in stale:
            if reached and time.monotonic() >= deadline:
                break
            reached += 1
            results[_one_page(site_path, path, uid, check=not scanned)].append(path)
        translated, conflicted, failed = (
            results["translated"],
            results["conflicted"],
            results["failed"],
        )
        left = stale[reached:]
        remaining = (
            [path for path, _ in in_site(site_path, stale_pages, commit=False)]
            if rescan
            else [path for path, _ in left]
        )
        # A language being translated is shown once every page is in it.
        shown = in_site(site_path, languages.show_ready, commit=True) if scanned else []
        outcome = {"translated": translated, "remaining": remaining, "left": left}
        # Each only when there are some.
        for key, paths in (
            ("shown", shown),
            ("conflicted", conflicted),
            ("failed", failed),
            ("given_up", results["given up"]),
        ):
            if paths:
                outcome[key] = paths
        if scanned and results["passed"]:
            outcome["unchanged"] = results["passed"]
        if scanned and passed_on is not None and len(left) > passed_on:
            outcome["after"] = positions[reached + passed_on - 1]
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
    given_up: list[str] = []
    while True:
        outcome = batch(site_path, batch_seconds)
        if outcome.get("busy"):
            return {"busy": True, "translated": translated}
        translated += outcome["translated"]
        given_up += outcome.get("given_up", [])
        if not outcome["remaining"]:
            return {"translated": translated, "given_up": given_up, "remaining": []}
        progress = outcome["translated"] or outcome.get("given_up")
        if not progress and outcome.get("conflicted"):
            logger.info(
                "%s: editors are saving; %d page(s) wait for the next round",
                site_path,
                len(outcome["remaining"]),
            )
            return {
                "translated": translated,
                "given_up": given_up,
                "remaining": outcome["remaining"],
            }
        if not progress:
            shown = outcome["remaining"][:20]
            reasons = in_site(
                site_path,
                lambda site, shown=shown: {
                    path: why_stale(site, path) for path in shown
                },
                commit=False,
            )
            logger.warning(
                "%s: %d page(s) could not be translated:\n%s",
                site_path,
                len(outcome["remaining"]),
                "\n".join(
                    f"  {path}: "
                    + "; ".join(
                        f"{language}: {why}" for language, why in why_by.items()
                    )
                    for path, why_by in reasons.items()
                ),
            )
            return {
                "translated": translated,
                "given_up": given_up,
                "remaining": outcome["remaining"],
            }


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
