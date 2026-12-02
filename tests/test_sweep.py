"""The sweep, `POST @@translate-stale`: what a save didn't translate in time,
what was imported without a save, a new language. Each call translates stale
pages one at a time for about SWEEP_SECONDS, each in short transactions of its
own, and answers how many are left. One call at a time per site: a claim in
the database; a second call answers "busy". It takes the site's token.
"""

from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translators
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import requests
import time
import transaction


TOKEN = "a-test-token"  # noqa: S105 (the tests' own)


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


@pytest.fixture
def site(multilingual_server, monkeypatch):
    portal = multilingual_server["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    monkeypatch.setenv(sweep.TOKEN_SETTING, TOKEN)
    # Pages made as an import makes them: with machine translation off, so
    # no save translates them; the sweep is what finds them.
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


def call(portal, token=TOKEN):
    response = requests.post(
        f"{portal.absolute_url()}/@@translate-stale",
        headers={"Accept": "application/json", sweep.TOKEN_HEADER: token},
        timeout=60,
    )
    transaction.begin()  # see what the call committed
    return response.status_code, (response.json() if response.content else None)


def translated(portal):
    return sum(
        1
        for n in range(5)
        if ITranslationManager(portal["en"][f"page-{n}"]).has_translation("fr")
    )


def test_it_translates_what_is_stale_and_answers_what_is_left(site):
    status, body = call(site)
    assert status == 200, body
    assert body["remaining"] == 0
    assert len(body["translated"]) == 5
    assert translated(site) == 5
    assert (
        ITranslationManager(site["en"]["page-0"])
        .get_translation("fr")
        .blocks["a"]["title"]
        == "[fr] Card 0"
    )


def test_a_second_call_has_nothing_to_do(site):
    call(site)
    status, body = call(site)
    assert (status, body["translated"], body["remaining"]) == (200, [], 0)


def test_it_stops_at_its_time_and_the_next_call_goes_on(site, monkeypatch):
    def slow(htmls, source, target):
        time.sleep(0.4)
        return translators.stub(htmls, source, target)

    monkeypatch.setitem(translators.TRANSLATORS, "stub", slow)
    monkeypatch.setattr(sweep, "SWEEP_SECONDS", 0.5)
    status, body = call(site)
    assert status == 200
    assert 0 < len(body["translated"]) < 5
    assert body["remaining"] == 5 - len(body["translated"])
    while body["remaining"]:
        status, body = call(site)
    assert translated(site) == 5


def test_one_call_at_a_time(site):
    sweep.claim(site, now=time.time())
    transaction.commit()
    status, body = call(site)
    assert (status, body["busy"]) == (200, True)
    assert translated(site) == 0


def test_an_abandoned_claim_is_taken_over(site):
    sweep.claim(site, now=time.time() - sweep.CLAIM_SECONDS - 1)
    transaction.commit()
    status, body = call(site)
    assert status == 200 and body["remaining"] == 0
    assert translated(site) == 5


@pytest.mark.parametrize("token", ["", "wrong"])
def test_it_takes_the_site_s_token(site, token):
    status, _ = call(site, token=token)
    assert status in (401, 403)
    assert translated(site) == 0
