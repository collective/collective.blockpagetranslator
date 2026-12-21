"""Translating one page into the site's machine languages, outside any
request's transaction.

The work runs in a thread of its own, with its own database connection and
transactions, as the system user: after a save commits, the request's thread
is still finishing its transaction, and Plone's indexing queue and
plone.app.multilingual work with the current thread's transaction. Per page:

1. read, in a transaction that is aborted: which blocks of each language
   changed (translate.plan), and which translations are out of date without
   new words (follow.out_of_date); a manual translation is left out;
2. translate, outside any transaction: every language at once, each in one
   call holding all the page's changed blocks;
3. write, in one short transaction: every language's results
   (translate.apply, which refuses a block whose source changed meanwhile).
   A save's write that meets a ConflictError (another editor's save) runs
   again until its deadline; the sweep's doesn't, and the page waits for a
   later round.

Nothing is written once the deadline has passed: the page stays stale, for
the sweep (sweep.py). A read that meets a ConflictError runs again, up to
ATTEMPTS times; a write, only on a save (3).
"""

from AccessControl.SecurityManagement import getSecurityManager
from AccessControl.SecurityManagement import newSecurityManager
from AccessControl.SecurityManagement import setSecurityManager
from AccessControl.SpecialUsers import system as system_user
from collective.blockpagetranslator import budget
from collective.blockpagetranslator import follow
from collective.blockpagetranslator import translate
from collective.blockpagetranslator import wire
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import simultaneous_calls
from collective.blockpagetranslator.settings import translator
from collective.blockpagetranslator.translators import TranslatorAccountError
from collective.blockpagetranslator.translators import TranslatorBusy
from collective.blockpagetranslator.translators import TranslatorError
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.uuid.utils import uuidToObject
from plone.base.interfaces import ILanguage
from Testing.makerequest import makerequest
from ZODB.POSException import ConflictError
from zope.component.hooks import getSite
from zope.component.hooks import setSite
from zope.globalrequest import getRequest
from zope.globalrequest import setRequest
from zope.interface import alsoProvides

import logging
import random
import threading
import time
import transaction
import Zope2


logger = logging.getLogger("collective.blockpagetranslator")

ATTEMPTS = 5

# The translator calls running in this process, every page and language
# together, limited by the site's setting (settings.simultaneous_calls): one
# semaphore for each limit a site has had, made once.
_CALLS: dict[int, threading.BoundedSemaphore] = {}
_CALLS_LOCK = threading.Lock()

# The languages left out because the translator doesn't know them, each said
# once in a process's log.
_UNKNOWN_SAID: set[str] = set()


class NotSent(Exception):
    """A call still waiting its turn at its page's deadline: never sent."""


def _calls(limit: int) -> threading.BoundedSemaphore:
    with _CALLS_LOCK:
        if limit not in _CALLS:
            _CALLS[limit] = threading.BoundedSemaphore(limit)
        return _CALLS[limit]


# Before running again after a conflict: a random wait, longer each time, so
# writers that met don't meet again at once.
BACKOFF_SECONDS = 0.1


def in_site(
    site_path: str,
    work,
    *,
    commit: bool,
    attempts: int = ATTEMPTS,
    deadline: float | None = None,
):
    """`work(site)` in this thread's own connection and transaction, as the
    system user; committed, or aborted when it only reads; run again on a
    ConflictError, up to `attempts` times and not after `deadline`
    (time.monotonic()). The thread's site, request and security manager are
    put back after."""
    for attempt in range(1, attempts + 1):
        try:
            return _attempt(site_path, work, commit)
        except ConflictError:
            backoff = random.uniform(0, BACKOFF_SECONDS * attempt)  # noqa: S311 (jitter, not security)
            if attempt == attempts or (
                deadline is not None and time.monotonic() + backoff > deadline
            ):
                raise
            logger.info(
                "conflict in %s, attempt %d of %d", site_path, attempt, attempts
            )
            time.sleep(backoff)
    raise AssertionError("unreachable")


def _attempt(site_path: str, work, commit: bool):
    previous_site, previous_request = getSite(), getRequest()
    previous_security = getSecurityManager()
    transaction.begin()
    app = makerequest(Zope2.app())
    try:
        site = app.unrestrictedTraverse(site_path)
        setSite(site)
        setRequest(app.REQUEST)
        alsoProvides(app.REQUEST, IPloneAppMultilingualInstalled)
        newSecurityManager(None, system_user)
        result = work(site)
        if commit:
            transaction.commit()
        else:
            transaction.abort()
        return result
    except BaseException:
        transaction.abort()
        raise
    finally:
        setSecurityManager(previous_security)
        setRequest(previous_request)
        setSite(previous_site)
        app._p_jar.close()


def _page(uid: str):
    page = uuidToObject(uid, unrestricted=True)
    if page is None:
        raise LookupError(f"no page {uid}")
    return page


def _read(
    site_path: str,
    uid: str,
    translate_text=None,
    languages: list[str] | None = None,
    again: bool = False,
):
    """The translator (the site's unless given), the page's language, what
    each machine language (or each of `languages`) needs, and the languages
    that need nothing; a person's blocks and fields are never planned. A
    language whose folder isn't translated yet is in neither: it waits.
    `again`: translate.plan. Then how many calls may run at once
    (settings.simultaneous_calls), the translator's id (what it gives a
    translation up as: settings.translator_id), and the page's path. Read in
    the site: the sweep's thread has none, and outside a site there are no
    settings."""

    def read(site):
        chosen = translate_text if translate_text is not None else translator()
        if chosen is None:
            return None, None, {}, [], None, None, None
        page = _page(uid)
        source = ILanguage(page).get_language()
        planned, unwritten = {}, []
        knows = getattr(chosen, "knows", None)
        for language in languages if languages is not None else machine_languages():
            if language == source:
                continue
            if knows is not None and not knows(language):
                # Sent, every call would fail, every pass, and be counted.
                if language not in _UNKNOWN_SAID:
                    _UNKNOWN_SAID.add(language)
                    logger.warning(
                        "%s is not one of the translator's languages: "
                        "left out of machine translation",
                        language,
                    )
                continue
            folder = translate.unwritten_folder(page, language)
            if folder is not None:
                # Left stale: its folder comes first (translate.py).
                logger.info(
                    "%s waits for %s to be translated into %s",
                    "/".join(page.getPhysicalPath()),
                    "/".join(folder.getPhysicalPath()),
                    language,
                )
                continue
            plan = translate.plan(page, language, again=again)
            if plan.texts or follow.out_of_date(page, language):
                planned[language] = plan
            else:
                unwritten.append(language)
        return (
            chosen,
            source,
            planned,
            unwritten,
            simultaneous_calls(),
            chosen.id,
            "/".join(page.getPhysicalPath()),
        )

    return in_site(site_path, read, commit=False)


class _Turns:
    """Which of a page's calls had their turn. Closed at the page's deadline:
    from then on no call starts, so a call not started by then was never sent,
    however far its thread got. Decided under one lock, so a call can't start
    in the moment between the deadline and the page reading who started."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._started: set[str] = set()

    def start(self, target: str) -> bool:
        with self._lock:
            if self._closed:
                return False
            self._started.add(target)
            return True

    def close(self) -> set[str]:
        with self._lock:
            self._closed = True
            return set(self._started)


def _limited(
    translate_text, limit: int | None, deadline: float
) -> tuple[object, _Turns | None]:
    """`translate_text`, each call waiting its turn among this process's
    `limit` calls at once, and the turns it gave; a call whose turn hasn't
    come by `deadline` raises NotSent, never sent. No limit: `translate_text`
    itself, and no turns (every call is sent)."""
    if limit is None:
        return translate_text, None
    calls = _calls(limit)
    turns = _Turns()

    def call(htmls, source, target):
        if not calls.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise NotSent(target)
        # Its turn can come a moment after the deadline, before the wait's own
        # timeout fires: the call ahead finished just as the deadline passed.
        # Sent then, it would be billed for a result the page no longer waits for.
        if time.monotonic() >= deadline or not turns.start(target):
            calls.release()
            raise NotSent(target)
        try:
            return translate_text(htmls, source, target)
        finally:
            calls.release()

    return call, turns


def _translate_all(
    translate_text,
    turns: _Turns | None,
    source: str,
    planned: dict,
    uid: str,
    deadline: float,
) -> tuple[dict, dict[str, BaseException]]:
    """Every language's texts at once, each language in one call: the results
    of those done by `deadline`, and each language whose call failed, with
    its error. A language in neither was late. A language with nothing to
    send (a page that is only made) has an empty result."""
    results = {language: [] for language, plan in planned.items() if not plan.texts}
    failed: dict[str, BaseException] = {}
    sending = {language: plan for language, plan in planned.items() if plan.texts}
    if not sending:
        return results, failed
    # Not a `with`: leaving one waits for every call, and a call still
    # running at the deadline is left to finish on its own, its result unused.
    pool = ThreadPoolExecutor(max_workers=len(sending))
    try:
        futures = {
            pool.submit(
                translate_text, [html for _, html in plan.texts], source, language
            ): language
            for language, plan in sending.items()
        }
        done, pending = wait(futures, timeout=max(0.0, deadline - time.monotonic()))
        started = turns.close() if turns is not None else set(sending)
        for future in pending:
            language = futures[future]
            if language not in started:
                # Still waiting its turn as the wait ended: its NotSent is on
                # its way, and it is never sent.
                failed[language] = NotSent(language)
                _log_not_sent(uid, language)
        for future in done:
            language = futures[future]
            if isinstance(future.exception(), NotSent):
                failed[language] = future.exception()
                _log_not_sent(uid, language)
            elif future.exception() is not None:
                failed[language] = future.exception()
                logger.warning(
                    "translating %s into %s failed: %r",
                    uid,
                    language,
                    future.exception(),
                )
            else:
                results[language] = future.result()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return results, failed


def _log_not_sent(uid: str, language: str) -> None:
    logger.info(
        "translating %s into %s: not sent by the deadline, its turn "
        "among the calls at once didn't come; left for the sweep",
        uid,
        language,
    )


def _characters(plan) -> int:
    """What `plan` sends, as the budget counts it."""
    return sum(wire.size(html) for _, html in plan.texts)


def _spend(site_path: str, uid: str, translate_text, planned: dict) -> bool:
    """Count what is about to be sent against the site's monthly budget
    (budget.py); False, and logged, when it would pass the cap."""
    characters = sum(_characters(plan) for plan in planned.values())
    if not characters or budget.is_free(translate_text):
        return True
    if in_site(site_path, lambda site: budget.spend(site, characters), commit=True):
        return True
    logger.warning(
        "not translating %s: its %d characters would pass the month's %s",
        uid,
        characters,
        budget.SETTING,
    )
    return False


def _give_back(
    site_path: str,
    uid: str,
    planned: dict,
    failed: dict[str, BaseException],
    counted_in: str,
) -> None:
    """Give back what the failed languages were counted for and never sent:
    a TranslatorError says what Google had taken before it failed (`sent`);
    any other error, nothing."""
    unsent = {
        language: _characters(planned[language])
        - (error.sent if isinstance(error, TranslatorError) else 0)
        for language, error in failed.items()
    }
    characters = sum(unsent.values())
    if not characters:
        return
    in_site(
        site_path,
        lambda site: budget.refund(site, characters, counted_in),
        commit=True,
    )
    logger.info(
        "translating %s: gave back %d characters never sent (%s)",
        uid,
        characters,
        ", ".join(f"{language} {n}" for language, n in sorted(unsent.items())),
    )


def _given_up(
    path: str, planned: dict, failed: dict[str, BaseException], results: dict, by: str
) -> dict[str, dict]:
    """The languages the translator couldn't translate the page into, given
    up: each failed with a TranslatorError that isn't for now (busy) or the
    account's. Their results are the source's own words (translate.apply's
    `failed`), added to `results`; their records, returned by language.
    Tried again when the page changes, or another translator is the site's."""
    records = {}
    for language, error in sorted(failed.items()):
        if not isinstance(error, TranslatorError) or isinstance(error, TranslatorBusy):
            continue
        results[language] = [html for _, html in planned[language].texts]
        records[language] = {"by": by, "error": str(error)}
        logger.warning(
            "translating %s into %s: giving up until the page changes or "
            "another translator is the site's (%s): %s",
            path,
            language,
            by,
            error,
        )
    return records


def translate_page(
    site_path: str,
    uid: str,
    deadline: float,
    *,
    retry: bool,
    translate_text=None,
    languages: list[str] | None = None,
    again: bool = False,
) -> dict[str, dict]:
    """Translate the page `uid` into each machine language whose translation
    isn't manual; nothing written after `deadline` (time.monotonic()). Run in
    a thread of its own. Returns each language's report; a language missing
    from it was left for the sweep. With `retry` (a save: its editor waits
    for it), a write that meets a conflict runs again until the deadline;
    without (the sweep: nobody waits), the ConflictError is raised at once.
    `translate_text`, `languages` and `again` are for named pages
    (translate_pages.py): another translator than the site's, into those
    languages, its machine blocks sent again."""
    translate_text, source, planned, unwritten, limit, by, path = _read(
        site_path, uid, translate_text, languages, again
    )
    # A machine language with nothing to write is current: dated so, or a
    # sweep would find it stale again (its source saved with no change).
    dated = {}
    if translate_text is not None and unwritten:
        dated = in_site(
            site_path,
            lambda site: {
                language: {"dated": True}
                for language in unwritten
                if translate.mark_current(_page(uid), language)
            },
            commit=True,
            attempts=ATTEMPTS if retry else 1,
            deadline=deadline,
        )
    if not planned:
        return dated
    counted_in = budget.month()
    if not _spend(site_path, uid, translate_text, planned):
        return {}
    limited, turns = _limited(translate_text, limit, deadline)
    results, failed = _translate_all(limited, turns, source, planned, uid, deadline)
    if failed and not budget.is_free(translate_text):
        _give_back(site_path, uid, planned, failed, counted_in)
    for error in failed.values():
        if isinstance(error, TranslatorAccountError):
            # Every page would fail the same: the caller stops (sweep.batch).
            raise error
    given_up = _given_up(path, planned, failed, results, by)
    late = set(planned) - set(results) - set(failed)
    if late:
        # What came back in time is written: a slow language costs only itself.
        logger.warning(
            "translating %s ran out of time: %s left for the sweep",
            uid,
            ", ".join(sorted(late)),
        )
    if not results:
        # Each failed call is logged where it failed (_translate_all).
        return dated

    def write(site):
        page = _page(uid)
        return {
            language: translate.apply(
                page, language, planned[language], texts, given_up.get(language)
            )
            for language, texts in results.items()
        }

    reports = in_site(
        site_path,
        write,
        commit=True,
        attempts=ATTEMPTS if retry else 1,
        deadline=deadline,
    )
    logger.info("translated %s: %s", uid, reports)
    return {**dated, **reports}
