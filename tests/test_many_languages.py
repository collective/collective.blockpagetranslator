"""A page translated into several languages at once: one language's trouble
(an error, a slow answer) costs that language only. The languages that came
back are written, and counted; the others are left for the sweep, and what
they were counted for, given back when nothing was translated."""

from collective.blockpagetranslator import budget
from collective.blockpagetranslator import page_translation
from collective.blockpagetranslator import setuphandlers
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator import translators
from collective.blockpagetranslator.settings import MACHINE_LANGUAGES
from collective.blockpagetranslator.settings import SIMULTANEOUS_CALLS
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.registry.interfaces import IRegistry
from zope.component import getUtility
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
    monkeypatch.setitem(translators.MODELS, "test", "test")
    yield fake
    fake.release.set()


@pytest.fixture
def site(multilingual_functional, monkeypatch, languages, caplog):
    caplog.set_level(logging.INFO, logger="collective.blockpagetranslator")
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    monkeypatch.setattr(budget, "month", lambda: "2026-12")
    monkeypatch.setattr(page_translation, "_UNKNOWN_SAID", set())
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


def test_a_failed_language_s_characters_are_given_back(site, languages, caplog):
    """Counted before sending, so the cap is never passed; given back when
    the call fails, as Google bills nothing for it."""
    languages.failing.add("de")
    reports = translate_page(site, seconds=10)

    # Given up (in the source's words), and nothing counted for it.
    assert "given_up" in reports["de"]
    assert "given_up" not in reports["fr"]
    assert used(site) == languages.sent["fr"]
    assert "gave back" in caplog.text


def test_a_late_language_s_characters_are_kept(site, languages):
    """A call still running at the deadline may yet finish, and be billed."""
    languages.held.add("de")
    translate_page(site, seconds=1)
    languages.release.set()

    fr = languages.sent["fr"]
    assert used(site) == 2 * fr  # de sends as much as fr


def test_a_call_that_failed_part_way_gives_back_only_what_it_never_sent(
    site, languages, monkeypatch
):
    """A call made of several requests can fail after Google took (and
    billed) the first: its error says how much was sent."""

    def partly(htmls, source, target):
        if target == "de":
            raise translators.TranslatorError("second request refused", sent=2)
        return languages(htmls, source, target)

    monkeypatch.setitem(translators.TRANSLATORS, "test", partly)

    monkeypatch.setitem(translators.MODELS, "test", "test")
    translate_page(site, seconds=10)

    assert used(site) == languages.sent["fr"] + 2


def test_what_is_given_back_after_the_month_turned_leaves_the_new_month_alone(
    site, monkeypatch
):
    transaction.begin()
    assert budget.spend(site, 100)
    transaction.commit()
    monkeypatch.setattr(budget, "month", lambda: "2027-01")
    budget.refund(site, 100, "2026-12")
    transaction.commit()

    assert used(site) == 0
    monkeypatch.setattr(budget, "month", lambda: "2026-12")
    assert used(site) == 100


class Concurrent:
    """A translator that counts how many of its calls run at once."""

    def __init__(self):
        self.lock = threading.Lock()
        self.running = 0
        self.most = 0

    def __call__(self, htmls, source, target):
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
        time.sleep(0.3)
        with self.lock:
            self.running -= 1
        return translators.mark(htmls, f"{target}~")


def test_calls_at_once_are_limited_by_the_site_s_setting(site, monkeypatch):
    """Every language at once met Google's per-minute limit (403 User Rate
    Limit Exceeded): the site says how many calls may run together."""
    fake = Concurrent()
    monkeypatch.setitem(translators.TRANSLATORS, "test", fake)
    monkeypatch.setitem(translators.MODELS, "test", "test")
    api.portal.set_registry_record(SIMULTANEOUS_CALLS, 1)
    transaction.commit()

    reports = translate_page(site, seconds=10)

    assert set(reports) == {"fr", "de"}
    assert fake.most == 1


def test_with_no_limit_every_language_is_sent_at_once(site, monkeypatch):
    fake = Concurrent()
    monkeypatch.setitem(translators.TRANSLATORS, "test", fake)
    monkeypatch.setitem(translators.MODELS, "test", "test")
    getUtility(IRegistry)[SIMULTANEOUS_CALLS] = None  # empty: no limit
    transaction.commit()

    translate_page(site, seconds=10)

    assert fake.most == 2


def test_a_call_still_waiting_its_turn_at_the_deadline_is_never_sent(
    site, languages, caplog
):
    """Sent after the deadline it would be billed for a result nobody uses:
    it is left for the sweep, and what it was counted for given back."""
    api.portal.set_registry_record(SIMULTANEOUS_CALLS, 1)
    transaction.commit()
    languages.held.update({"fr", "de"})

    translate_page(site, seconds=1)
    languages.release.set()
    time.sleep(0.5)

    assert len(languages.sent) == 1  # the one that had its turn
    (sent,) = languages.sent.values()
    assert used(site) == sent
    assert "not sent by the deadline" in caplog.text


def test_the_upgrade_limits_calls_to_three_and_keeps_the_site_s_settings(site):
    registry = getUtility(IRegistry)
    del registry.records[SIMULTANEOUS_CALLS]
    setuphandlers.add_simultaneous_calls_record(None)
    assert registry[SIMULTANEOUS_CALLS] == 3
    assert registry["collective.blockpagetranslator.translator"] == "test"
    assert registry[MACHINE_LANGUAGES] == ["fr", "de"]


def test_a_language_the_translator_does_not_know_is_left_out_logged_once(
    site, languages, caplog
):
    """Tongan is in neither of Google's models: sent, every call for it
    failed, every pass, each counted. Left out instead, and said once."""
    languages.knows = lambda language: language != "de"

    first = translate_page(site, seconds=10)
    transaction.begin()
    page_translation.translate_page(
        site_path(site),
        site["en"]["page"].UID(),
        deadline=time.monotonic() + 10,
        retry=False,
    )

    assert set(first) == {"fr"}
    assert "de" not in languages.sent
    assert used(site) == languages.sent["fr"]
    assert caplog.text.count("de is not one of the translator's languages") == 1


def test_google_knows_its_standard_model_s_languages_as_the_site_names_them():
    assert translators.google.knows("sm")  # Samoan
    assert translators.google.knows("zh-hk")  # as zh-TW
    assert translators.google.knows("he")  # Google's iw, or he
    assert not translators.google.knows("to")  # Tongan
    assert translators.google_llm.knows("sm")  # by the standard model
