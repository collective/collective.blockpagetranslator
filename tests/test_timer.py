"""The sweep's timer: a thread in the web server that sweeps every Plone site
every BLOCKPAGETRANSLATOR_SWEEP_SECONDS. Only where that is set, which a site
sets on its web server's start command and never for a script: the release,
an import and every zconsole script start Zope too, and must not sweep
beside their own writes."""

from collective.blockpagetranslator import timer
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import threading
import time
import transaction
import translated


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


def test_without_the_setting_no_timer_starts(monkeypatch):
    monkeypatch.delenv(timer.SETTING, raising=False)
    before = {t.name for t in threading.enumerate()}
    assert timer.start(None) is None
    assert {t.name for t in threading.enumerate()} == before


def test_the_timer_sweeps_every_site(multilingual_functional, monkeypatch):
    from collective.blockpagetranslator import sweep

    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)  # the page is made just before
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    page = api.content.create(portal["en"], "Document", id="imported", title="Imported")
    page.blocks = {"a": card("Imported")}
    page.blocks_layout = {"items": ["a"]}
    page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()

    monkeypatch.setenv(timer.SETTING, "0.2")
    running = timer.start(None)
    try:
        assert running.thread.daemon  # a script's exit is never held up
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            transaction.begin()
            if ITranslationManager(portal["en"]["imported"]).has_translation("fr"):
                break
            time.sleep(0.2)
        transaction.begin()
        fr = ITranslationManager(portal["en"]["imported"]).get_translation("fr")
        assert translated.block(fr, "a")["title"] == "[fr] Imported"
    finally:
        running.stop()
