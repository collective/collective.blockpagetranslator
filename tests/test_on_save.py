"""Translation on save: once a save of a page in the site's default language
commits, the page is translated into each machine language in the same
request, every language at once, its results written in one short
transaction of their own. A translator that fails or is slow never fails the
save: what isn't done in time is left stale, for the sweep (test_sweep.py).
"""

from collective.blockpagetranslator import chain
from collective.blockpagetranslator import on_save
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translators
from plone import api
from plone.uuid.interfaces import IUUID
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.base.interfaces import ILanguage
from zope.event import notify
from zope.interface import alsoProvides
from zope.lifecycleevent import ObjectModifiedEvent

import pytest
import translated
import threading
import time
import transaction


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


class Recorder:
    """The stub, recording when each language's call starts and ends."""

    def __init__(self, delay=0.0, fail=False):
        self.delay, self.fail, self.calls = delay, fail, []
        self.lock = threading.Lock()

    def __call__(self, htmls, source, target):
        start = time.monotonic()
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("the translation service is down")
        with self.lock:
            self.calls.append((target, start, time.monotonic(), len(htmls)))
        return translators.stub(htmls, source, target)


@pytest.fixture
def chains(monkeypatch) -> list[tuple[str, float]]:
    """The chains saves start (chain.start), as (site path, delay)."""
    started = []
    monkeypatch.setattr(
        chain, "start", lambda site_path, delay=0.0: started.append((site_path, delay))
    )
    return started


@pytest.fixture
def site(multilingual_functional, monkeypatch, chains):
    # A web server: where the sweep's chain is set, saves are translated.
    monkeypatch.setenv(chain.URL, "http://localhost:8080")
    monkeypatch.setenv(chain.SECRET, "chain-secret")
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "test")
    transaction.commit()
    return portal


def use(monkeypatch, translator):
    monkeypatch.setitem(translators.TRANSLATORS, "test", translator)
    monkeypatch.setitem(translators.MODELS, "test", "test")
    return translator


def save_english(portal, title="First"):
    page = portal["en"].get("report") or api.content.create(
        portal["en"], "Document", id="report", title="Report"
    )
    page.blocks = {"a": card(title), "b": card(f"{title} again")}
    page.blocks_layout = {"items": ["a", "b"]}
    notify(ObjectModifiedEvent(page))
    transaction.commit()
    return page


def translation(portal, language):
    transaction.begin()  # see what the save's translation committed
    manager = ITranslationManager(portal["en"]["report"])
    return (
        manager.get_translation(language) if manager.has_translation(language) else None
    )


def test_a_save_is_translated_once_it_commits(site, monkeypatch, chains):
    use(monkeypatch, Recorder())
    save_english(site)
    fr = translation(site, "fr")
    assert translated.block(fr, "a")["title"] == "[fr] First"
    assert fr.title == "[fr] Report"
    assert chains == []  # nothing left for the sweep


def test_all_of_a_page_s_blocks_go_in_one_call_per_language(site, monkeypatch):
    recorder = use(monkeypatch, Recorder())
    save_english(site)
    assert [(target, count) for target, _, _, count in recorder.calls] == [
        ("fr", 3)
    ]  # title page + 2 blocks


def test_every_language_is_translated_at_once(site, monkeypatch):
    api.portal.set_registry_record("plone.available_languages", ["en", "fr", "de"])
    api.portal.set_registry_record(
        "collective.blockpagetranslator.machine_languages", ["fr", "de"]
    )
    transaction.commit()
    recorder = use(monkeypatch, Recorder(delay=0.5))
    save_english(site)
    assert sorted(target for target, *_ in recorder.calls) == ["de", "fr"]
    # Overlapping, not one after the other.
    (_, s1, e1, _), (_, s2, e2, _) = recorder.calls
    assert s1 < e2 and s2 < e1
    assert translated.block(translation(site, "de"), "a")["title"] == "[de] First"


def test_a_failing_translator_never_fails_the_save(site, monkeypatch, chains):
    use(monkeypatch, Recorder(fail=True))
    save_english(site)
    transaction.begin()
    assert site["en"]["report"].blocks["a"]["title"] == "First"  # the save committed
    assert translation(site, "fr") is None  # stale, for the sweep
    # ... which a chain takes once the page is old enough for a batch.
    assert chains == [("/" + site.getId(), sweep.GRACE_SECONDS)]


def deadlines(monkeypatch) -> list[float]:
    """The deadline each save's translation is given (time.monotonic()):
    measured from it, not from before the save, a slow commit on a busy
    machine doesn't count against the time limit."""
    given = []
    real = on_save.translate_page

    def recording(site_path, uid, deadline, *, retry):
        given.append(deadline)
        return real(site_path, uid, deadline, retry=retry)

    monkeypatch.setattr(on_save, "translate_page", recording)
    return given


def test_what_isn_t_done_in_time_is_left_for_the_sweep(site, monkeypatch, chains):
    monkeypatch.setattr(on_save, "TIME_LIMIT", 0.2)
    use(monkeypatch, Recorder(delay=2.0))
    given = deadlines(monkeypatch)
    save_english(site)
    # The save didn't wait for the translator's 2 seconds.
    assert time.monotonic() - given[0] < 1.0
    assert translation(site, "fr") is None
    assert chains == [("/" + site.getId(), sweep.GRACE_SECONDS)]


def test_saving_a_translation_translates_nothing(site, monkeypatch):
    recorder = use(monkeypatch, Recorder())
    save_english(site)
    fr = translation(site, "fr")
    recorder.calls.clear()
    fr.title = "Rapport"
    notify(ObjectModifiedEvent(fr))
    transaction.commit()
    assert recorder.calls == []


def test_a_page_outside_its_language_s_folder_is_not_translated(site, monkeypatch):
    recorder = use(monkeypatch, Recorder())
    page = api.content.create(site, "Document", id="outside", title="Outside")
    ILanguage(page).set_language("en")
    page.blocks = {"a": card("Outside")}
    page.blocks_layout = {"items": ["a"]}
    notify(ObjectModifiedEvent(page))
    transaction.commit()
    assert recorder.calls == []


def test_with_no_translator_nothing_is_translated(site, monkeypatch):
    recorder = use(monkeypatch, Recorder())
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    transaction.commit()
    save_english(site)
    assert recorder.calls == []


def test_with_no_site_registry_translation_is_off(site):
    # A Plone site being created is Dexterity too: its own added event comes
    # before its registry.
    from collective.blockpagetranslator import settings
    from zope.component.hooks import getSite
    from zope.component.hooks import setSite

    current = getSite()
    setSite(None)
    try:
        assert settings.translator() is None
    finally:
        setSite(current)


def conflicting_writes(monkeypatch, times):
    """The first `times` attempts to write a translation meet a ConflictError
    (another editor's save); returns the list of write attempts."""
    from collective.blockpagetranslator import page_translation
    from ZODB.POSException import ConflictError

    writes = []
    real = page_translation._attempt

    def attempt(site_path, work, commit):
        if commit and work.__name__ == "write":
            writes.append(time.monotonic())
            if len(writes) <= times:
                raise ConflictError("an editor's save")
        return real(site_path, work, commit)

    monkeypatch.setattr(page_translation, "_attempt", attempt)
    monkeypatch.setattr(page_translation, "BACKOFF_SECONDS", 0.05)
    return writes


def test_a_write_that_meets_a_conflict_on_save_is_retried(site, monkeypatch):
    # The editor waits for it: one conflict doesn't leave their page stale.
    use(monkeypatch, Recorder())
    writes = conflicting_writes(monkeypatch, times=1)
    save_english(site)
    assert len(writes) == 2
    assert translation(site, "fr") is not None


def test_a_write_that_keeps_conflicting_on_save_gives_up_by_its_time_limit(
    site, monkeypatch, caplog
):
    # Never past the time limit, no error in the thread, and the page stays
    # stale for the sweep.
    from collective.blockpagetranslator import on_save

    use(monkeypatch, Recorder())
    monkeypatch.setattr(on_save, "TIME_LIMIT", 1.0)
    writes = conflicting_writes(monkeypatch, times=1000)
    given = deadlines(monkeypatch)
    errors = []
    monkeypatch.setattr(
        threading, "excepthook", lambda args: errors.append(args.exc_type)
    )
    save_english(site)
    assert len(writes) > 1
    assert writes[-1] <= given[0]
    assert errors == []
    assert "left for the sweep" in caplog.text
    assert translation(site, "fr") is None


def test_adding_a_page_doesn_t_translate_the_folder_it_is_added_to(site, monkeypatch):
    # The home page (/en) is a source, but a page added to it changes none of
    # its blocks: only the new page is translated.
    from collective.blockpagetranslator import on_save

    use(monkeypatch, Recorder())
    translated = []
    monkeypatch.setattr(
        on_save,
        "translate_page",
        lambda site_path, uid, deadline, *, retry: translated.append(uid),
    )
    page = save_english(site)
    assert translated == [IUUID(page)]
