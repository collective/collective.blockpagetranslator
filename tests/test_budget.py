"""A site's monthly budget: at most `monthly_characters` characters a calendar
month sent to a translator that costs (any but the stub), counted in the
site. At the cap nothing more is sent, by a save, the sweep or
translate-pages: pages stay stale until the next month, or a higher cap, and
the log says why. Empty: no cap.
"""

from collective.blockpagetranslator import budget
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import chain
from collective.blockpagetranslator import translate_pages
from collective.blockpagetranslator import translators
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.event import notify
from zope.interface import alsoProvides
from zope.lifecycleevent import ObjectModifiedEvent

import logging
import pytest
import transaction


CAP = "collective.blockpagetranslator.monthly_characters"


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


class Recording:
    """A translator that costs: `<target>~` before each field's words."""

    def __init__(self):
        self.calls = []

    def __call__(self, htmls, source, target):
        self.calls.append(list(htmls))
        return translators.mark(htmls, f"{target}~")

    def sent(self):
        return sum(len(html) for htmls in self.calls for html in htmls)


@pytest.fixture
def recording(monkeypatch):
    fake = Recording()
    monkeypatch.setitem(translators.TRANSLATORS, "test", fake)
    monkeypatch.setitem(translators.MODELS, "test", "test")
    return fake


@pytest.fixture
def site(multilingual_functional, monkeypatch, recording, caplog):
    caplog.set_level(logging.INFO, logger="collective.blockpagetranslator")
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    monkeypatch.setattr(budget, "month", lambda: "2026-12")
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    for n in range(5):
        page = api.content.create(
            portal["en"], "Document", id=f"page-{n}", title=f"Page {n}"
        )
        page.blocks = {"a": card(f"Card {n}")}
        page.blocks_layout = {"items": ["a"]}
        page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "test")
    transaction.commit()
    return portal


def path(portal):
    return "/".join(portal.getPhysicalPath())


def page_size(portal):
    """The characters one page sends (every page here sends as many)."""
    outcome = translate_pages.translate_pages(
        path(portal), ["/en/page-0"], translator="test", dry_run=True
    )
    return outcome["characters"]


def cap(portal, characters):
    api.portal.set_registry_record(CAP, characters)
    transaction.commit()


def translated_count(portal):
    transaction.begin()
    return sum(
        1
        for n in range(5)
        if ITranslationManager(portal["en"][f"page-{n}"]).has_translation("fr")
    )


def used(portal):
    transaction.begin()
    return budget.used(portal)


def test_no_cap_by_default(site, recording):
    assert api.portal.get_registry_record(CAP) in (None, 0)
    assert sweep.sweep(path(site))["remaining"] == []
    assert translated_count(site) == 5


def test_what_is_sent_is_counted_for_the_month(site, recording):
    sweep.sweep(path(site))
    assert used(site) == recording.sent() == 5 * page_size(site)


def test_the_sweep_stops_at_the_cap(site, recording, caplog):
    cap(site, page_size(site) * 5 // 2)  # two and a half pages
    outcome = sweep.sweep(path(site))
    assert translated_count(site) == 2
    assert len(outcome["remaining"]) == 3
    assert used(site) <= page_size(site) * 5 // 2
    assert CAP in caplog.text


def test_a_new_month_starts_again(site, recording, monkeypatch):
    cap(site, page_size(site) * 2)
    sweep.sweep(path(site))
    assert translated_count(site) == 2
    monkeypatch.setattr(budget, "month", lambda: "2027-01")
    sweep.sweep(path(site))
    assert translated_count(site) == 4
    assert used(site) == page_size(site) * 2


def test_a_higher_cap_goes_on_at_once(site, recording):
    cap(site, page_size(site) * 2)
    sweep.sweep(path(site))
    cap(site, page_size(site) * 5)
    assert sweep.sweep(path(site))["remaining"] == []
    assert translated_count(site) == 5


def test_the_stub_costs_nothing(site, recording):
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    cap(site, 1)
    assert sweep.sweep(path(site))["remaining"] == []
    assert translated_count(site) == 5
    assert used(site) == 0


def test_a_save_stops_at_the_cap(site, recording, monkeypatch, caplog):
    monkeypatch.setenv(chain.URL, "http://localhost:8080")
    monkeypatch.setenv(chain.SECRET, "chain-secret")
    monkeypatch.setattr(chain, "start", lambda site_path, delay=0.0: None)
    cap(site, 1)
    page = site["en"]["page-0"]
    page.blocks = {"a": card("Saved")}
    notify(ObjectModifiedEvent(page))
    transaction.commit()
    transaction.begin()
    assert not ITranslationManager(site["en"]["page-0"]).has_translation("fr")
    assert recording.calls == []
    assert CAP in caplog.text


def test_named_pages_count_too(site, recording):
    translate_pages.translate_pages(path(site), ["/en/page-0"], translator="test")
    assert used(site) == page_size(site)


def test_named_pages_over_what_is_left_are_refused(site, recording):
    cap(site, page_size(site) * 3)
    with pytest.raises(translate_pages.Refused, match=CAP):
        translate_pages.translate_pages(
            path(site),
            [f"/en/page-{n}" for n in range(5)],
            translator="test",
        )


def test_a_dry_run_says_what_is_left(site, recording):
    sweep.sweep(path(site))
    dry = translate_pages.translate_pages(
        path(site), ["/en/page-0"], translator="test", dry_run=True
    )
    assert dry["left"] is None  # no cap
    cap(site, page_size(site) * 7)
    dry = translate_pages.translate_pages(
        path(site), ["/en/page-0"], translator="test", dry_run=True
    )
    assert dry["left"] == page_size(site) * 2


def test_the_upgrade_adds_the_cap_and_keeps_the_site_s_settings(site):
    # A site installed before the cap: re-importing the
    # registry would empty its translator and languages too.
    from collective.blockpagetranslator import setuphandlers
    from plone.registry.interfaces import IRegistry
    from zope.component import getUtility

    registry = getUtility(IRegistry)
    del registry.records[CAP]
    setuphandlers.add_budget_record(None)
    assert registry[CAP] is None
    assert registry["collective.blockpagetranslator.translator"] == "test"
    assert registry["collective.blockpagetranslator.machine_languages"] == ["fr"]
