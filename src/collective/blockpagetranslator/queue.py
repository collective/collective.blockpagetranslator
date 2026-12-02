"""Translation in the background, never in the editor's save.

Once a save of a page in the site's default language commits, the page is
queued on collective.taskqueue2's Huey queue. A worker thread translates it
into each other language: it plans in one transaction (what changed), calls
the translator outside any (it may take seconds), and applies in another,
which refuses a result whose source changed meanwhile (translate.apply). A
periodic task queues every page whose translation is stale, so a queue lost
on a restart only delays the work.

A site turns translation on in its settings (settings.py): its translator
and its machine-translated languages; with no translator, nothing is queued.
The queue is the process's: taskqueue2's HUEY_TASKQUEUE_URL (`memory://`, or
Redis or SQLite to outlive a restart), and HUEY_CONSUMER=1 on the web
instances only (a script would never exit).
"""

from AccessControl.SecurityManagement import getSecurityManager
from AccessControl.SecurityManagement import newSecurityManager
from AccessControl.SecurityManagement import setSecurityManager
from AccessControl.SpecialUsers import system as system_user
from collective.blockpagetranslator import translate
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import translator
from collective.taskqueue2.huey_config import huey_taskqueue
from huey import crontab
from plone import api
from plone.app.multilingual.interfaces import ILanguageRootFolder
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.uuid.utils import uuidToObject
from plone.base.interfaces import ILanguage
from plone.restapi.behaviors import IBlocks
from plone.uuid.interfaces import IUUID
from Testing.makerequest import makerequest
from ZODB.POSException import ConflictError
from zope.component.hooks import getSite
from zope.component.hooks import setSite
from zope.globalrequest import getRequest
from zope.globalrequest import setRequest
from zope.interface import alsoProvides

import logging
import transaction
import Zope2


logger = logging.getLogger("collective.blockpagetranslator")


def _is_source(obj) -> bool:
    """A page translation starts from: one in the site's default language.
    Not a language folder: its title is its language's name, and its blocks
    are the home page's, translated with the templates (not yet)."""
    if not (IBlocks.providedBy(obj) and ITranslatable.providedBy(obj)):
        return False
    if ILanguageRootFolder.providedBy(obj):
        return False
    default = api.portal.get_registry_record("plone.default_language")
    return ILanguage(obj).get_language() == default


def queue_translation(obj, event) -> None:
    """On save: queue the page once the save commits, never before, so a save
    that fails queues nothing and the worker reads what was saved."""
    if translator() is None or not _is_source(obj):
        return
    site_path = "/".join(getSite().getPhysicalPath())
    uid = IUUID(obj)

    def after_commit(success: bool) -> None:
        if success:
            translate_page(site_path, uid)

    transaction.get().addAfterCommitHook(after_commit)


# A conflict dooms only the transaction it is in: the task runs again in a
# fresh one, up to this many times in all.
ATTEMPTS = 3


def _in_site(site_path: str, work, *, commit: bool):
    """`work(site)` in its own connection and transaction, as the system user;
    committed, or aborted when it only reads. The thread's site, request and
    security manager are put back after.

    Workers run side by side, and with editors: a task can read something
    another transaction then changes, the catalog's shared indexes most of
    all. ZODB dooms the task's transaction with a ConflictError (RelStorage's
    CacheHasNewerTidError is one), and `work` runs again, in a fresh
    transaction and connection."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return _attempt(site_path, work, commit)
        except ConflictError:
            if attempt == ATTEMPTS:
                raise
            logger.info(
                "conflict in %s, attempt %d of %d", site_path, attempt, ATTEMPTS
            )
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


def run_translation(site_path: str, uid: str) -> dict[str, dict]:
    """Translate the page `uid` into each of the site's machine-translated
    languages whose translation is not manual."""

    def languages(site):
        # The site's settings are read in the site.
        if translator() is None:
            return None, None, []
        page = _page(uid)
        source = ILanguage(page).get_language()
        targets = [
            lang
            for lang in machine_languages()
            if lang != source
            and (
                not translate.has_translation(page, lang)
                or translate.mode(translate.translation_of(page, lang))
                == translate.MACHINE
            )
        ]
        return translator(), source, targets

    translate_text, source, targets = _in_site(site_path, languages, commit=False)
    reports = {}
    for target in targets:
        planned = _in_site(
            site_path,
            lambda site, t=target: translate.plan(_page(uid), t),
            commit=False,
        )
        texts = [html for _, html in planned.texts]
        if not texts and _in_site(
            site_path,
            lambda site, t=target: translate.has_translation(_page(uid), t),
            commit=False,
        ):
            continue
        results = translate_text(texts, source, target) if texts else []
        reports[target] = _in_site(
            site_path,
            lambda site, t=target, p=planned, r=results: translate.apply(
                _page(uid), t, p, r
            ),
            commit=True,
        )
        logger.info("translated %s into %s: %s", uid, target, reports[target])
    return reports


@huey_taskqueue.task(retries=2, retry_delay=30)
def translate_page(site_path: str, uid: str) -> None:
    run_translation(site_path, uid)


def sweep_site(site_path: str) -> list[str]:
    """Queue every page of the site whose machine translation is stale or
    missing; their paths."""

    def stale(site):
        if translator() is None:
            return []
        default = api.portal.get_registry_record("plone.default_language")
        languages = [lang for lang in machine_languages() if lang != default]
        found = []
        catalog = api.portal.get_tool("portal_catalog")
        for brain in catalog.unrestrictedSearchResults(Language=default):
            page = brain._unrestrictedGetObject()
            if not _is_source(page):
                continue
            if any(
                translate.plan(page, lang).texts
                or not translate.has_translation(page, lang)
                for lang in languages
            ):
                found.append(("/".join(page.getPhysicalPath()), IUUID(page)))
        return found

    found = _in_site(site_path, stale, commit=False)
    for _, uid in found:
        translate_page(site_path, uid)
    return [path for path, _ in found]


@huey_taskqueue.periodic_task(crontab(minute="*/10"))
def sweep() -> None:
    """Every ten minutes, every Plone site: what a lost queue left stale. A
    site that doesn't translate queues nothing (sweep_site)."""
    app = Zope2.app()
    try:
        sites = [
            "/".join(obj.getPhysicalPath())
            for obj in app.objectValues()
            if getattr(obj, "portal_type", "") == "Plone Site"
        ]
    finally:
        app._p_jar.close()
    for site_path in sites:
        sweep_site(site_path)
