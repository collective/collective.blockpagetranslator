"""A page translated into several languages at once: one language's trouble
(an error, a slow answer) costs that language only. The languages that came
back are written, and counted; the others are left for the sweep, and what
they were counted for, given back when nothing was translated."""

from collective.blockpagetranslator import budget
from collective.blockpagetranslator import page_translation
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator import translators
from collective.blockpagetranslator.settings import MACHINE_LANGUAGES
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import logging
import pytest
import threading
import time
import transaction


CAP = "collective.blockpagetranslator.monthly_characters"


class Languages:
    """A translator that costs: `<target>~` before each field's words. A
    language in `failing` raises; one in `held` answers once `release` is
    set."""

    def __init__(self):
        self.failing: set[str] = set()
        self.held: set[str] = set()
        self.release = threading.Event()
        self.sent: dict[str, int] = {}

    def __call__(self, htmls, source, target):
        if target in self.failing:
            raise translators.TranslatorError(f"no {target} today")
        if target in self.held:
            self.release.wait(30)
        self.sent[target] = self.sent.get(target, 0) + sum(len(h) for h in htmls)
        return translators.mark(htmls, f"{target}~")


@pytest.fixture
def languages(monkeypatch):
    fake = Languages()
    monkeypatch.setitem(translators.TRANSLATORS, "test", fake)
    yield fake
    fake.release.set()


@pytest.fixture
def site(multilingual_functional, monkeypatch, languages, caplog):
    caplog.set_level(logging.INFO, logger="collective.blockpagetranslator")
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    monkeypatch.setattr(budget, "month", lambda: "2026-12")
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    api.portal.set_registry_record(MACHINE_LANGUAGES, ["fr", "de"])
    api.content.create(portal["en"], "Document", id="page", title="A page")
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "test")
    api.portal.set_registry_record(CAP, 1_000_000)
    transaction.commit()
    return portal


def site_path(portal) -> str:
    return "/".join(portal.getPhysicalPath())


def translation(portal, language):
    transaction.begin()  # see what was committed
    return translate.translation_of(portal["en"]["page"], language)


def used(portal) -> int:
    transaction.begin()
    return budget.used(portal)


def translate_page(portal, seconds: float) -> dict:
    return page_translation.translate_page(
        site_path(portal),
        portal["en"]["page"].UID(),
        deadline=time.monotonic() + seconds,
        retry=False,
    )


def test_a_late_language_leaves_the_others_written(site, languages, caplog):
    languages.held.add("de")
    reports = translate_page(site, seconds=1)

    assert set(reports) == {"fr"}
    assert translation(site, "fr") is not None
    assert translation(site, "de") is None
    assert "de left for the sweep" in caplog.text
