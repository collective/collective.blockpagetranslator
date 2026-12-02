"""Translation in the background: a save in the site's default language
queues its page once it commits; a worker plans, calls the translator outside
any transaction, and applies; a periodic sweep queues whatever is stale.

The tests drain the in-memory queue after a commit, as a worker thread does:
each task in its own connection and transactions.
"""

from collective.blockpagetranslator import queue
from collective.blockpagetranslator import translators
from collective.taskqueue2.huey_config import huey_taskqueue
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import transaction


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


@pytest.fixture
def site(multilingual_functional, monkeypatch):
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    huey_taskqueue.flush()
    return portal


def set_translator(portal, name):
    api.portal.set_registry_record("collective.blockpagetranslator.translator", name)
    transaction.commit()


def drain() -> int:
    """Run what is queued, as a worker does; how many tasks ran."""
    ran = 0
    while (task := huey_taskqueue.dequeue()) is not None:
        huey_taskqueue.execute(task)
        ran += 1
    return ran


def english_page(portal, title="First"):
    page = api.content.create(portal["en"], "Document", id="report", title="Report")
    page.blocks = {"a": card(title)}
    page.blocks_layout = {"items": ["a"]}
    return page


def french(portal):
    drain()
    transaction.begin()  # see what the worker committed
    page = portal["en"]["report"]
    manager = ITranslationManager(page)
    return manager.get_translation("fr") if manager.has_translation("fr") else None


def test_the_stub_marks_each_field_s_text_with_the_language():
    assert translators.stub(
        [
            '<div data-field="title">First</div>'
            '<div data-field="value" data-format="slate"><p data-slate="0">un<strong data-slate="1">b</strong></p></div>'
            '<div data-field="file" data-format="reference" translate="no">Report</div>'
        ],
        "en",
        "fr",
    ) == [
        '<div data-field="title">[fr] First</div>'
        '<div data-field="value" data-format="slate"><p data-slate="0">[fr] un<strong data-slate="1">b</strong></p></div>'
        '<div data-field="file" data-format="reference" translate="no">Report</div>'
    ]


def test_saving_an_english_page_translates_it_once_it_commits(site):
    english_page(site)
    transaction.commit()
    fr = french(site)
    assert fr.blocks["a"]["title"] == "[fr] First"
    assert fr.title == "[fr] Report"


def test_only_the_machine_languages_are_made(site):
    english_page(site)
    transaction.commit()
    french(site)
    assert not ITranslationManager(site["en"]["report"]).has_translation("de")


def test_a_translation_takes_its_source_s_workflow_state(site):
    page = english_page(site)
    api.content.transition(page, to_state="published")
    transaction.commit()
    assert api.content.get_state(french(site)) == "published"


def test_an_edit_is_translated(site):
    page = english_page(site)
    transaction.commit()
    page = site["en"]["report"]
    page.blocks = {"a": card("Second")}
    from zope.event import notify
    from zope.lifecycleevent import ObjectModifiedEvent

    notify(ObjectModifiedEvent(page))
    transaction.commit()
    assert french(site).blocks["a"]["title"] == "[fr] Second"


def test_saving_a_translation_queues_nothing(site):
    english_page(site)
    transaction.commit()
    fr = french(site)
    fr.title = "Rapport"
    from zope.event import notify
    from zope.lifecycleevent import ObjectModifiedEvent

    notify(ObjectModifiedEvent(fr))
    transaction.commit()
    assert huey_taskqueue.pending_count() == 0


def test_without_a_translator_nothing_is_queued(site):
    set_translator(site, "")
    english_page(site)
    transaction.commit()
    assert french(site) is None


def test_an_unknown_translator_fails_the_save_loudly(site):
    set_translator(site, "nosuch")
    with pytest.raises(KeyError, match="nosuch"):
        english_page(site)
    transaction.abort()


def test_the_sweep_queues_what_is_stale(site):
    set_translator(site, "")
    english_page(site)
    transaction.commit()
    assert french(site) is None
    set_translator(site, "stub")
    queued = queue.sweep_site("/".join(site.getPhysicalPath()))
    assert queued == ["/".join(site["en"]["report"].getPhysicalPath())]
    assert french(site).blocks["a"]["title"] == "[fr] First"
    assert queue.sweep_site("/".join(site.getPhysicalPath())) == []
    assert drain() == 0


def test_a_task_that_meets_a_conflict_runs_again(site):
    # A read conflict (RelStorage's CacheHasNewerTidError is one) dooms only
    # that transaction: the task runs again in a fresh one.
    from ZODB.POSException import ReadConflictError

    calls = []

    def work(portal):
        calls.append(1)
        if len(calls) == 1:
            raise ReadConflictError("stale")
        return "done"

    path = "/".join(site.getPhysicalPath())
    assert queue._in_site(path, work, commit=False) == "done"
    assert len(calls) == 2


def test_a_task_that_keeps_meeting_conflicts_fails(site):
    from ZODB.POSException import ConflictError

    def work(portal):
        raise ConflictError("always")

    with pytest.raises(ConflictError):
        queue._in_site("/".join(site.getPhysicalPath()), work, commit=False)


def test_a_task_reads_what_was_committed_after_the_last_one(site):
    english_page(site)
    transaction.commit()
    assert french(site).blocks["a"]["title"] == "[fr] First"
    page = site["en"]["report"]
    page.blocks = {"a": card("Second")}
    transaction.commit()
    # Not queued (no event): run as the sweep would, after another commit.
    queue.translate_page("/".join(site.getPhysicalPath()), page.UID())
    assert french(site).blocks["a"]["title"] == "[fr] Second"
