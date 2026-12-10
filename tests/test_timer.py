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
from OFS.Folder import manage_addFolder
from Products.CMFPlone.factory import addPloneSite
from zope.interface import alsoProvides
from zope.interface import noLongerProvides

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


def test_the_timer_finds_sites_in_folders(multilingual_functional):
    """A hosting setup may keep its sites in folders (a database mounted at
    /<slot>/mnt), not at the Zope root: the timer sweeps those too."""
    app = multilingual_functional["app"]
    manage_addFolder(app, "slot")
    manage_addFolder(app["slot"], "mnt")
    # A plain site: the layer's request asks plone.app.multilingual to set up
    # every site whose languages change.
    noLongerProvides(app.REQUEST, IPloneAppMultilingualInstalled)
    addPloneSite(app["slot"]["mnt"], "nested")
    transaction.commit()

    found = timer._sites()

    assert "/slot/mnt/nested" in found
    assert "/" + multilingual_functional["portal"].getId() in found


def test_the_timer_sweeps_when_it_starts(multilingual_functional, monkeypatch):
    """A web server that suspends when idle (min. no machines running) may be
    stopped again before its first interval is up: the timer sweeps as soon
    as it starts, then every interval. One request that wakes the server is
    enough: the sweep keeps it up (keepalive.py) until nothing is left."""
    from collective.blockpagetranslator import sweep

    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    page = api.content.create(portal["en"], "Document", id="waiting", title="Waiting")
    page.blocks = {"a": card("Waiting")}
    page.blocks_layout = {"items": ["a"]}
    page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()

    monkeypatch.setenv(timer.SETTING, "3600")  # an hour: only the start sweeps
    running = timer.start(None)
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            transaction.begin()
            if ITranslationManager(portal["en"]["waiting"]).has_translation("fr"):
                break
            time.sleep(0.2)
        transaction.begin()
        assert ITranslationManager(portal["en"]["waiting"]).has_translation("fr")
    finally:
        running.stop()


def test_a_resumed_server_sweeps_when_its_interval_has_passed_by_the_wall_clock(
    monkeypatch,
):
    """A suspended machine's process resumes mid-wait, and its wait's clock
    doesn't count the time it was suspended: the wall clock does."""
    sweeps = []
    monkeypatch.setattr(timer, "_sites", lambda: ["/plone"])
    monkeypatch.setattr(timer, "sweep", sweeps.append)
    monkeypatch.setattr(timer, "TICK_SECONDS", 0.05)
    now = [1000.0]
    monkeypatch.setattr(timer.time, "time", lambda: now[0])
    monkeypatch.setenv(timer.SETTING, "300")
    running = timer.start(None)
    try:
        deadline = time.monotonic() + 5
        while not sweeps and time.monotonic() < deadline:
            time.sleep(0.01)
        assert sweeps == ["/plone"]  # at the start
        time.sleep(0.2)
        assert sweeps == ["/plone"]  # not again within the interval
        now[0] += 301  # the machine was suspended for longer than the interval
        deadline = time.monotonic() + 5
        while len(sweeps) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert sweeps == ["/plone", "/plone"]
    finally:
        running.stop()
