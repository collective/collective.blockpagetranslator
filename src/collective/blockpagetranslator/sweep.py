"""The sweep: `POST @@translate-stale`, for what a save didn't translate in
time, what was imported without a save, and a new language.

Each call translates stale pages, one at a time, for about SWEEP_SECONDS,
each page in short transactions of its own (page_translation), and answers
`{"translated": [paths], "remaining": n}`. One call at a time per site: a
claim on the site, in the database. A second call answers `{"busy": true}`;
a claim older than CLAIM_SECONDS was abandoned (a crash, a restart) and is
taken over.

It takes the token in the process's BLOCKPAGETRANSLATOR_SWEEP_TOKEN, in the
`X-Translate-Stale-Token` header: what calls it is a schedule, not a person.
With no token set, it refuses every call.
"""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.page_translation import in_site
from collective.blockpagetranslator.page_translation import is_source
from collective.blockpagetranslator.page_translation import translate_page
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import translator
from persistent.mapping import PersistentMapping
from plone import api
from plone.uuid.interfaces import IUUID
from Products.Five.browser import BrowserView
from zope.annotation.interfaces import IAnnotations

import hmac
import json
import os
import threading
import time


TOKEN_SETTING = "BLOCKPAGETRANSLATOR_SWEEP_TOKEN"  # noqa: S105 (a variable's name)
# The header it comes in: not Authorization, which Zope takes for its own,
# and where plone.restapi reads a Bearer token as one of its logins.
TOKEN_HEADER = "X-Translate-Stale-Token"  # noqa: S105 (a header's name)
CLAIM = "collective.blockpagetranslator.sweep"
SWEEP_SECONDS = 10.0
CLAIM_SECONDS = 300.0


def claim(site, now: float) -> bool:
    """Claim the site's sweep at `now` (time.time()); False if another call
    holds a claim that isn't abandoned. Commits with the caller's
    transaction."""
    annotations = IAnnotations(site)
    held = annotations.get(CLAIM)
    if held is not None and now - held["at"] < CLAIM_SECONDS:
        return False
    annotations[CLAIM] = PersistentMapping(at=now)
    return True


def release(site) -> None:
    IAnnotations(site).pop(CLAIM, None)


def stale_pages(site) -> list[tuple[str, str]]:
    """(path, uid) of each source page with a machine language to make or
    update, in catalog order."""
    if translator() is None:
        return []
    default = api.portal.get_registry_record("plone.default_language")
    languages = [language for language in machine_languages() if language != default]
    found = []
    for brain in site.portal_catalog.unrestrictedSearchResults(
        Language=default, sort_on="path"
    ):
        page = brain._unrestrictedGetObject()
        if not is_source(page):
            continue
        for language in languages:
            if not translate.has_translation(page, language):
                break
            translation = translate.translation_of(page, language)
            if (
                translate.mode(translation) == translate.MACHINE
                and translate.plan(page, language).texts
            ):
                break
        else:
            continue
        found.append(("/".join(page.getPhysicalPath()), IUUID(page)))
    return found


def run(site_path: str, seconds: float) -> dict:
    """One sweep call's work, in a thread of its own (page_translation)."""
    if not in_site(site_path, lambda site: claim(site, time.time()), commit=True):
        return {"busy": True}
    try:
        deadline = time.monotonic() + seconds
        translated = []
        for path, uid in in_site(site_path, stale_pages, commit=False):
            if time.monotonic() >= deadline:
                break
            if translate_page(site_path, uid, deadline=time.monotonic() + seconds):
                translated.append(path)
        remaining = len(in_site(site_path, stale_pages, commit=False))
        return {"translated": translated, "remaining": remaining}
    finally:
        in_site(site_path, release, commit=True)


class TranslateStale(BrowserView):
    def __call__(self):
        response = self.request.response
        response.setHeader("Content-Type", "application/json")
        if self.request.method != "POST":
            response.setStatus(405)
            return json.dumps({"error": "POST"})
        token = os.environ.get(TOKEN_SETTING)
        sent = self.request.getHeader(TOKEN_HEADER) or ""
        if not token or not hmac.compare_digest(sent, token):
            response.setStatus(403)
            return json.dumps({"error": "the sweep's token"})
        site_path = "/".join(self.context.getPhysicalPath())
        outcome: dict = {}

        def work() -> None:
            # Its own connection and transactions: this request's thread is
            # in a transaction of its own (page_translation).
            try:
                outcome["result"] = run(site_path, SWEEP_SECONDS)
            except BaseException as error:  # raised again below, in the request
                outcome["error"] = error

        worker = threading.Thread(target=work, name="blockpagetranslator-sweep")
        worker.start()
        worker.join()
        if "error" in outcome:
            raise outcome["error"]
        return json.dumps(outcome["result"])
