"""The sweep as a batch's request runs it: in a thread of its own, with
no site set (chain.py). Everything it reads of the site's settings it reads
in the site (page_translation.in_site); outside it there is no registry.

A source saved with nothing new to translate (an import that dates what it
writes, a save with no change) is found stale by its date; its translations
are dated current, so the next batch doesn't find it again. A page that stays
stale is logged with why, language by language.
"""

from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import logging
import pytest
import threading
import transaction


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


@pytest.fixture
def site(multilingual_functional, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    page = api.content.create(portal["en"], "Document", id="page", title="Page")
    page.blocks = {"a": card("Card")}
    page.blocks_layout = {"items": ["a"]}
    page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()
    sweep.sweep("/".join(portal.getPhysicalPath()))
    transaction.begin()
    # Saved with nothing new to translate.
    page = portal["en"]["page"]
    page.notifyModified()
    page.reindexObject()
    transaction.commit()
    return portal


def in_its_thread(work):
    """`work()` in a thread of its own, as a batch's request runs the sweep."""
    result = {}
    running = threading.Thread(target=lambda: result.update(value=work()))
    running.start()
    running.join()
    return result["value"]


def stale(site) -> list[str]:
    transaction.begin()
    return [path.rsplit("/", 1)[1] for path, _ in sweep.stale_pages(site)]


def test_a_source_with_nothing_new_is_dated_current(site):
    assert stale(site) == ["page"]
    site_path = "/".join(site.getPhysicalPath())
    outcome = in_its_thread(lambda: sweep.batch(site_path, seconds=10))
    assert outcome["translated"] == ["/plone/en/page"]
    assert stale(site) == []


def test_a_page_that_stays_stale_is_logged_with_why(site, monkeypatch, caplog):
    # A translation that can't be dated current stays stale.
    monkeypatch.setattr(translate, "mark_current", lambda source, language: False)
    site_path = "/".join(site.getPhysicalPath())
    with caplog.at_level(logging.WARNING, logger="collective.blockpagetranslator"):
        in_its_thread(lambda: sweep.sweep(site_path, batch_seconds=10))
    [message] = [
        record.getMessage()
        for record in caplog.records
        if "could not be translated" in record.getMessage()
    ]
    assert "/plone/en/page" in message
    assert "fr: older than its source, with nothing to write" in message
