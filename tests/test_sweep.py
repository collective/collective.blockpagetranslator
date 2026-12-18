"""The sweep: what a save didn't translate in time, what was imported without
a save, a new language. A batch translates stale pages one at a time for
about BATCH_SECONDS; `sweep` runs batches until none are left, another
process holds the site's claim, or a batch makes no progress (pages that
can't be translated: logged, not retried forever).
"""

from collective.blockpagetranslator import settings
from collective.blockpagetranslator import setuphandlers
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator import translators
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

from zope.annotation.interfaces import IAnnotations

import pytest
import threading
import translated
import time
import transaction


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


@pytest.fixture
def site(multilingual_functional, monkeypatch):
    # The pages are made just before each test sweeps them.
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    # Made as an import makes them: with machine translation off, so no save
    # translates them; the sweep is what finds them.
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    for n in range(5):
        page = api.content.create(
            portal["en"], "Document", id=f"page-{n}", title=f"Page {n}"
        )
        page.blocks = {"a": card(f"Card {n}")}
        page.blocks_layout = {"items": ["a"]}
        page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()
    return portal


def path(portal):
    return "/".join(portal.getPhysicalPath())


def translated_count(portal):
    transaction.begin()  # see what the sweep committed
    return sum(
        1
        for n in range(5)
        if ITranslationManager(portal["en"][f"page-{n}"]).has_translation("fr")
    )


def test_a_batch_translates_what_is_stale_and_says_what_is_left(site):
    outcome = sweep.batch(path(site), seconds=10)
    assert len(outcome["translated"]) == 5
    assert outcome["remaining"] == []
    assert translated_count(site) == 5
    transaction.begin()
    fr = ITranslationManager(site["en"]["page-0"]).get_translation("fr")
    assert translated.block(fr, "a")["title"] == "[fr] Card 0"


def test_a_second_batch_has_nothing_to_do(site):
    sweep.batch(path(site), seconds=10)
    assert sweep.batch(path(site), seconds=10) == {
        "translated": [],
        "remaining": [],
        "left": [],
    }


def test_a_batch_stops_at_its_time_and_the_sweep_goes_on(site, monkeypatch):
    def slow(htmls, source, target):
        time.sleep(0.4)
        return translators.stub(htmls, source, target)

    monkeypatch.setitem(translators.TRANSLATORS, "stub", slow)
    first = sweep.batch(path(site), seconds=0.5)
    assert 0 < len(first["translated"]) < 5
    assert len(first["remaining"]) == 5 - len(first["translated"])
    outcome = sweep.sweep(path(site), batch_seconds=0.5)
    assert outcome["remaining"] == []
    assert translated_count(site) == 5


def test_a_batch_has_its_time_for_translating_however_long_finding_takes(
    site, monkeypatch
):
    # Finding what is stale reads every source page: on a big site it can
    # take longer than a batch. Its time starts after, or no batch ever
    # translates anything, and the sweep stops with pages left.
    real = sweep.stale_pages

    def slow(site):
        time.sleep(0.6)
        return real(site)

    monkeypatch.setattr(sweep, "stale_pages", slow)
    outcome = sweep.sweep(path(site), batch_seconds=0.5)
    assert outcome["remaining"] == []
    assert translated_count(site) == 5


def test_a_change_with_no_new_words_is_found_and_written(site):
    sweep.sweep(path(site))
    transaction.begin()
    page = site["en"]["page-0"]
    page.blocks = {**page.blocks, "img": {"@type": "image", "url": "/pic"}}
    page.blocks_layout = {"items": ["img", "a"]}
    # Saved, as an editor's save and an import save: its date is the change.
    page.notifyModified()
    page.reindexObject()
    transaction.commit()
    outcome = sweep.batch(path(site), seconds=10)
    assert outcome["translated"] == ["/plone/en/page-0"]
    transaction.begin()
    fr = ITranslationManager(site["en"]["page-0"]).get_translation("fr")
    assert translated.layout(fr) == ["img", "a"]


def test_a_machine_translation_whose_source_is_gone_is_deleted(site):
    sweep.sweep(path(site))
    transaction.begin()
    api.content.delete(site["en"]["page-4"])
    transaction.commit()
    outcome = sweep.batch(path(site), seconds=10)
    assert outcome["deleted"] == ["fr/page-4"]
    transaction.begin()
    assert "page-4" not in site["fr"]


def test_one_sweep_at_a_time(site):
    sweep.claim(site, now=time.time())
    transaction.commit()
    assert sweep.batch(path(site), seconds=10) == {"busy": True}
    assert sweep.sweep(path(site)) == {"busy": True, "translated": []}
    assert translated_count(site) == 0


def test_an_abandoned_claim_is_taken_over(site):
    sweep.claim(site, now=time.time() - sweep.CLAIM_SECONDS - 1)
    transaction.commit()
    assert sweep.batch(path(site), seconds=10)["remaining"] == []
    assert translated_count(site) == 5


def test_pages_that_cannot_be_translated_stop_the_sweep_and_are_logged(
    site, monkeypatch, caplog
):
    def refusing(htmls, source, target):
        raise ValueError("the service refuses this text")

    monkeypatch.setitem(translators.TRANSLATORS, "stub", refusing)
    outcome = sweep.sweep(path(site), batch_seconds=10)
    assert outcome["translated"] == []
    assert len(outcome["remaining"]) == 5
    assert "could not be translated" in caplog.text
    assert translated_count(site) == 0


def test_a_page_just_saved_is_left_to_its_save(site, monkeypatch):
    # Its save is translating it: a sweep beside it would write the same page.
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 60)
    # Not translated, and not counted as left: the sweep ends, and a later
    # round takes them if their save didn't.
    assert sweep.batch(path(site), seconds=10) == {
        "translated": [],
        "remaining": [],
        "left": [],
    }
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    assert sweep.batch(path(site), seconds=10)["remaining"] == []


def test_a_page_whose_write_meets_a_conflict_waits_for_the_next_round(
    site, monkeypatch, caplog
):
    # Nobody waits for the sweep: no retry, so it never competes with
    # editors' saves; it says so, and a later round translates the page. Not
    # reported as a page that can't be translated.
    from collective.blockpagetranslator import page_translation
    from ZODB.POSException import ConflictError

    import logging

    caplog.set_level(logging.INFO, logger="collective.blockpagetranslator")
    writes = []
    real = page_translation._attempt

    def attempt(site_path, work, commit):
        if commit and work.__name__ == "write":
            writes.append(site_path)
            if len(writes) <= 5:
                raise ConflictError("an editor's save")
        return real(site_path, work, commit)

    monkeypatch.setattr(page_translation, "_attempt", attempt)
    first = sweep.sweep(path(site), batch_seconds=10)
    assert len(writes) == 5  # one attempt for each of the 5 pages
    assert first["translated"] == []
    assert len(first["remaining"]) == 5
    assert "could not be translated" not in caplog.text
    assert "next round" in caplog.text
    assert sweep.sweep(path(site), batch_seconds=10)["remaining"] == []
    assert translated_count(site) == 5


def test_a_page_slower_than_a_batch_is_still_translated(site, monkeypatch):
    # A long page into several languages (split requests, retries) can take
    # longer than a batch: given only the batch's time, it would be dropped
    # every round. A page has a time of its own; the batch only decides
    # whether to start another.
    def slow(htmls, source, target):
        time.sleep(0.8)
        return translators.stub(htmls, source, target)

    monkeypatch.setitem(translators.TRANSLATORS, "stub", slow)
    outcome = sweep.batch(path(site), seconds=0.5)
    assert len(outcome["translated"]) == 1
    assert translated_count(site) == 1


def test_a_page_slower_than_its_own_time_is_left_stale(site, monkeypatch):
    monkeypatch.setattr(sweep, "PAGE_SECONDS", 0.3)

    def slow(htmls, source, target):
        time.sleep(0.6)
        return translators.stub(htmls, source, target)

    monkeypatch.setitem(translators.TRANSLATORS, "stub", slow)
    outcome = sweep.batch(path(site), seconds=0.1)
    assert outcome["translated"] == []
    assert translated_count(site) == 0


def _ten_pages(site) -> None:
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    for n in range(5, 10):
        page = api.content.create(
            site["en"], "Document", id=f"page-{n}", title=f"Page {n}"
        )
        page.blocks = {"a": card(f"Card {n}")}
        page.blocks_layout = {"items": ["a"]}
        page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()


def _failing_on_3(monkeypatch, error: Exception) -> list[str]:
    sent: list[str] = []

    def translate(htmls, source, target):
        sent.extend(htmls)
        if any("Card 3" in html for html in htmls):
            raise error
        return translators.stub(htmls, source, target)

    monkeypatch.setitem(translators.TRANSLATORS, "stub", translate)
    return sent


def test_a_page_the_translator_fails_on_is_given_up_until_it_changes(
    site, monkeypatch, caplog
):
    # Ten pages, the translator fails on one (Google's LLM failing on a page's
    # words, every time): nine are translated, the one is given up, said once
    # with the translator's error, and not sent again on every pass after.
    _ten_pages(site)
    sent = _failing_on_3(
        monkeypatch, translators.TranslatorError("500 LLM translation failed.")
    )
    outcome = sweep.sweep(path(site), batch_seconds=10)
    assert len(outcome["translated"]) == 9
    assert outcome["given_up"] == ["/plone/en/page-3"]
    assert outcome["remaining"] == []
    assert "giving up" in caplog.text
    assert "/plone/en/page-3" in caplog.text or "page-3" in caplog.text
    assert "500 LLM translation failed." in caplog.text
    # Written, in the source's words, and marked so: its language's folder has
    # the page, and nothing is sent for it again until something changes.
    french = ITranslationManager(site["en"]["page-3"]).get_translation("fr")
    [block] = french.blocks.values()
    assert block["@translation"]["failed"]["error"].endswith(
        "500 LLM translation failed."
    )
    assert block["@translation"]["failed"]["by"] == settings.translator_id()
    assert "Card 3" in block["searchableText"]

    sent.clear()
    caplog.clear()
    outcome = sweep.sweep(path(site), batch_seconds=10)
    assert outcome["translated"] == []
    assert sent == []
    assert "giving up" not in caplog.text

    # Edited, it is a new page to the translator: tried again.
    page = site["en"]["page-3"]
    page.blocks = {"a": card("Card 3, reworded")}
    page.reindexObject()
    transaction.commit()
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    monkeypatch.setitem(translators.TRANSLATORS, "stub", translators.stub)
    assert sweep.sweep(path(site), batch_seconds=10)["translated"] == [
        "/plone/en/page-3"
    ]


def test_a_page_given_up_is_tried_again_by_another_translator(site, monkeypatch):
    # Another translator, model or release of this package may well translate
    # what this one couldn't: it is tried once more, by the new one.
    _ten_pages(site)
    _failing_on_3(
        monkeypatch, translators.TranslatorError("500 LLM translation failed.")
    )
    sweep.sweep(path(site), batch_seconds=10)

    monkeypatch.setattr(settings, "VERSION", "a later release")
    sent = []
    monkeypatch.setitem(
        translators.TRANSLATORS,
        "stub",
        lambda htmls, source, target: (
            sent.extend(htmls) or translators.stub(htmls, source, target)
        ),
    )
    assert sweep.sweep(path(site), batch_seconds=10)["translated"] == [
        "/plone/en/page-3"
    ]
    assert sent and all("3" in html for html in sent)
    french = ITranslationManager(site["en"]["page-3"]).get_translation("fr")
    [block] = french.blocks.values()
    assert "failed" not in block["@translation"]


def test_the_upgrade_adds_who_gave_up_to_the_catalog(site, monkeypatch):
    catalog = site.portal_catalog
    catalog.delColumn(translate.GIVEN_UP_BY)
    setuphandlers.add_given_up_column(None)
    _ten_pages(site)
    _failing_on_3(
        monkeypatch, translators.TranslatorError("500 LLM translation failed.")
    )
    sweep.sweep(path(site), batch_seconds=10)

    given_up = catalog.unrestrictedSearchResults(Language="fr", portal_type="Document")
    assert {
        brain.getPath(): getattr(brain, translate.GIVEN_UP_BY)
        for brain in given_up
        if getattr(brain, translate.GIVEN_UP_BY)
    } == {"/plone/fr/page-3": (settings.translator_id(),)}


def test_a_page_the_translator_is_busy_for_is_tried_again_next_time(
    site, monkeypatch, caplog
):
    # Busy (a rate limit, 503, no connection) is about the moment, not the
    # page: left stale, and a run after translates only that one.
    _ten_pages(site)
    _failing_on_3(monkeypatch, translators.TranslatorBusy("503 Service Unavailable"))
    outcome = sweep.sweep(path(site), batch_seconds=10)
    assert len(outcome["translated"]) == 9
    assert outcome["remaining"] == ["/plone/en/page-3"]
    assert "giving up" not in caplog.text

    sent = []
    monkeypatch.setitem(
        translators.TRANSLATORS,
        "stub",
        lambda htmls, source, target: (
            sent.extend(htmls) or translators.stub(htmls, source, target)
        ),
    )
    assert sweep.sweep(path(site), batch_seconds=10)["translated"] == [
        "/plone/en/page-3"
    ]
    assert sent and all("3" in html for html in sent)


def test_the_account_refused_stops_the_sweep_at_once(site, monkeypatch, caplog):
    # A key that isn't valid fails every page the same way: the sweep stops at
    # the first, says why, and gives up on nothing (a fixed key, all of them).
    _ten_pages(site)
    calls: list[str] = []

    def refused(htmls, source, target):
        calls.append(target)
        raise translators.TranslatorAccountError("400 API key not valid")

    monkeypatch.setitem(translators.TRANSLATORS, "stub", refused)
    with pytest.raises(translators.TranslatorAccountError, match="API key not valid"):
        sweep.sweep(path(site), batch_seconds=10)
    assert "giving up" not in caplog.text
    # The first page's languages were sent at once; no page after it.
    assert len(calls) <= len(sweep.machine_languages())

    monkeypatch.setitem(translators.TRANSLATORS, "stub", translators.stub)
    assert len(sweep.sweep(path(site), batch_seconds=10)["translated"]) == 10


# The claim is kept for as long as its holder runs, however long that is: a
# batch on a big site takes minutes, longer than an abandoned claim's
# CLAIM_SECONDS, and another web server's batch would sweep beside it. A
# script that changes the site (an import) holds it too, so no sweep writes
# beside its transaction; it waits for a sweep's batch to end, up to a time.


@pytest.fixture
def short_claims(monkeypatch):
    monkeypatch.setattr(sweep, "CLAIM_SECONDS", 1.5)


def test_a_batch_longer_than_an_abandoned_claim_keeps_its_claim(
    site, short_claims, monkeypatch
):
    real = sweep.stale_pages

    def slow(site):
        time.sleep(3.5)
        return real(site)

    monkeypatch.setattr(sweep, "stale_pages", slow)
    first = {}
    running = threading.Thread(
        target=lambda: first.update(sweep.batch(path(site), seconds=10))
    )
    running.start()
    try:
        time.sleep(2.5)  # past CLAIM_SECONDS, still finding what is stale
        assert sweep.batch(path(site), seconds=10) == {"busy": True}
    finally:
        running.join()
    assert first["remaining"] == []
    assert translated_count(site) == 5


def test_while_a_script_holds_the_site_no_sweep_writes(site, short_claims):
    with sweep.held(path(site)):
        time.sleep(2.5)  # past CLAIM_SECONDS
        assert sweep.batch(path(site), seconds=10) == {"busy": True}
        assert translated_count(site) == 0
    assert sweep.batch(path(site), seconds=10)["remaining"] == []


def test_holding_the_site_waits_for_a_batch_to_end(site, short_claims, monkeypatch):
    real = sweep.stale_pages

    def slow(site):
        time.sleep(0.8)
        return real(site)

    monkeypatch.setattr(sweep, "stale_pages", slow)
    first = {}
    running = threading.Thread(
        target=lambda: first.update(sweep.batch(path(site), seconds=10))
    )
    running.start()
    try:
        time.sleep(0.3)  # the batch has the claim
        with sweep.held(path(site), wait=30):
            # The batch ended before the script began.
            assert first["remaining"] == []
            assert translated_count(site) == 5
    finally:
        running.join()


def test_holding_the_site_fails_when_the_wait_runs_out(site, short_claims):
    with (
        sweep.held(path(site)),
        pytest.raises(sweep.SiteBusy, match=path(site)),
        sweep.held(path(site), wait=1.0),
    ):
        pass


def test_a_holder_is_told_when_it_waits(site, short_claims):
    waits = []
    with (
        sweep.held(path(site)),
        pytest.raises(sweep.SiteBusy),
        sweep.held(path(site), wait=0.6, on_wait=lambda: waits.append(1)),
    ):
        pass
    assert waits == [1]  # once, however long it waits
    with sweep.held(path(site), on_wait=lambda: waits.append(2)):
        pass
    assert waits == [1]


def test_an_error_in_the_held_block_is_the_one_raised(site, short_claims, monkeypatch):
    # Even when the claim was lost meanwhile: the block's failure is what
    # its caller must see.
    def lost(site, now, by):
        raise sweep.LostClaim("lost")

    monkeypatch.setattr(sweep, "renew", lost)
    with pytest.raises(KeyError, match="the block's"), sweep.held(path(site)):
        time.sleep(1.0)  # a renewal finds the claim lost
        raise KeyError("the block's")


# A sweep runs batch after batch, taking the claim again the moment it lets
# it go: a holder polling for it never got in, and a deploy waited its whole
# wait for a sweep of hours (2026-12-09). A holder waiting marks the claim
# wanted: while the mark is fresh nobody else takes it, so the sweep yields at
# its batch's end and the waiter takes it.


def test_a_wanted_claim_is_the_waiter_s_next(site):
    now = time.time()
    sweep.want(site, now, by="waiter")
    assert sweep.claim(site, now, by="sweep") is False
    assert sweep.claim(site, now, by="waiter") is True
    sweep.release(site, by="waiter")
    # Taken: the mark is gone, and the sweep goes on.
    assert sweep.claim(site, now, by="sweep") is True


def test_a_mark_not_refreshed_is_let_go(site):
    sweep.want(site, time.time() - sweep.WANTED_SECONDS - 1, by="gone")
    assert sweep.claim(site, time.time(), by="sweep") is True


def test_the_first_waiter_s_mark_stands(site):
    now = time.time()
    sweep.want(site, now, by="first")
    sweep.want(site, now, by="second")
    assert sweep.claim(site, now, by="second") is False
    assert sweep.claim(site, now, by="first") is True


def test_a_holder_waiting_marks_the_claim_wanted_and_takes_it_at_the_batch_s_end(
    site, short_claims
):
    with sweep.held(path(site)):
        with pytest.raises(sweep.SiteBusy), sweep.held(path(site), wait=1.0):
            pass
        transaction.begin()
        # The waiter gave up: its mark is gone with it.
        assert sweep.WANTED not in IAnnotations(site)


def test_a_waiter_is_in_before_the_sweep_takes_the_claim_back(site, monkeypatch):
    # The sweep's batch lets the claim go and its next batch takes it again
    # at once: stand in for that gap with one that a poll every
    # WAIT_STEP_SECONDS would miss, every time.
    holder = sweep.Lease(path(site))
    assert holder.acquire()
    got_in = []

    def wait_for_it():
        with sweep.held(path(site), wait=30):
            got_in.append(time.monotonic())

    waiting = threading.Thread(target=wait_for_it)
    waiting.start()
    time.sleep(2 * sweep.WAIT_STEP_SECONDS)  # it has marked the claim wanted
    holder.release()
    # The sweep's next batch, at once: refused, the claim is wanted.
    assert sweep.Lease(path(site)).acquire() is False
    waiting.join(timeout=30)
    assert got_in


def test_shallower_pages_are_swept_first(site):
    # Breadth first: a language's top pages, and the templates every page
    # draws its layout from (two levels down), before anything deeper. In
    # path order a new language's templates came near the end, and its pages
    # failed for hours until they were made (2026-12-09).
    with api.env.adopt_roles(["Manager"]):
        deep = api.content.create(
            site["en"], "Document", id="a-section", title="A section"
        )
        deeper = api.content.create(deep, "Document", id="a-page", title="A page")
        deeper.blocks = {"a": card("Deep")}
        deeper.blocks_layout = {"items": ["a"]}
        deeper.reindexObject()
        deep.blocks = {"a": card("Section")}
        deep.blocks_layout = {"items": ["a"]}
        deep.reindexObject()
    transaction.commit()
    paths = [p for p, _ in sweep.stale_pages(site)]
    depths = [p.count("/") for p in paths]
    assert depths == sorted(depths), paths
    assert paths.index("/plone/en/a-section/a-page") == len(paths) - 1


def test_what_a_site_finds_by_path_is_swept_first(site):
    # The items in a folder that keeps its translations' ids are what a site
    # finds by path: its templates, which every page draws its layout from.
    # A language added has none of them until they are made, and its pages
    # fail until then: they go before every other page, however deep.
    with api.env.adopt_roles(["Manager"]):
        folder = api.content.create(
            site["en"], "Document", id="zz-templates", title="Templates"
        )
        folder.machine_translation = {"keep_ids": True}
        layout = api.content.create(folder, "Document", id="a-layout", title="A layout")
        for page in (folder, layout):
            page.blocks = {"a": card(page.title)}
            page.blocks_layout = {"items": ["a"]}
            page.reindexObject()
    transaction.commit()
    paths = [p for p, _ in sweep.stale_pages(site)]
    assert paths[:2] == ["/plone/en/zz-templates", "/plone/en/zz-templates/a-layout"], (
        paths
    )
