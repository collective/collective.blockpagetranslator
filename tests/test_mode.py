"""Machine and manual translations: a person's translation is never written
to; an editor takes a machine translation over, and hands it back."""

from collective.blockpagetranslator import mode
from collective.blockpagetranslator import translate
from collective.blockpagetranslator.translators import stub
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.component import getMultiAdapter
from zope.interface import alsoProvides

import json
import pytest


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


@pytest.fixture
def page(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    en = api.content.create(portal["en"], "Document", id="report", title="Report")
    en.blocks = {"a": card("First"), "b": card("Second")}
    en.blocks_layout = {"items": ["a", "b"]}
    return en


def fr(en):
    return ITranslationManager(en).get_translation("fr")


def edit_by_hand(translation, key, title):
    # As the editor's save writes it: the field and its searchableText.
    translation.blocks = {**translation.blocks, key: card(title)}


def test_a_person_s_translation_is_never_written(page):
    theirs = ITranslationManager(page).add_translation("fr")
    theirs.blocks = {"a": card("Le leur")}
    theirs.blocks_layout = {"items": ["a"]}
    assert translate.translate_item(page, stub) == {}
    assert fr(page).blocks == {"a": card("Le leur")}
    assert mode.status(page)["fr"]["status"] == "manual"


def test_a_language_not_machine_translated_is_left_missing(page):
    translate.translate_item(page, stub)
    status = mode.status(page)
    assert status["de"] == {"status": "missing", "machine": False}
    assert status["fr"]["status"] == "machine"


def test_taking_over_stops_machine_translation(page):
    translate.translate_item(page, stub)
    mode.take_over(fr(page))
    edit_by_hand(fr(page), "a", "Le mien")
    page.blocks = {**page.blocks, "b": card("Changed")}
    assert translate.translate_item(page, stub) == {}
    assert fr(page).blocks["a"]["title"] == "Le mien"
    assert fr(page).blocks["b"]["title"] == "[fr] Second"
    assert mode.status(page)["fr"]["status"] == "manual"


def test_handing_back_translates_every_block_afresh(page):
    translate.translate_item(page, stub)
    mode.take_over(fr(page))
    edit_by_hand(fr(page), "a", "Le mien")
    mode.hand_back(fr(page))
    translate.translate_item(page, stub)
    assert fr(page).blocks["a"]["title"] == "[fr] First"
    assert mode.status(page)["fr"] == {
        "status": "machine",
        "machine": True,
        "review": [],
        "stale": False,
        "@id": fr(page).absolute_url(),
    }


def test_handing_back_one_corrected_block(page):
    translate.translate_item(page, stub)
    edit_by_hand(fr(page), "a", "Le mien")
    edit_by_hand(fr(page), "b", "Le second")
    page.blocks = {"a": card("First, again"), "b": card("Second, again")}
    translate.translate_item(page, stub)
    assert mode.status(page)["fr"]["review"] == ["a", "b"]
    mode.hand_back_block(fr(page), "a")
    translate.translate_item(page, stub)
    assert fr(page).blocks["a"]["title"] == "[fr] First, again"
    assert fr(page).blocks["b"]["title"] == "Le second"
    assert mode.status(page)["fr"]["review"] == ["b"]


def test_status_says_when_machine_translation_has_changes_to_make(page):
    translate.translate_item(page, stub)
    page.blocks = {**page.blocks, "a": card("Changed")}
    assert mode.status(page)["fr"]["stale"] is True


def _service(context, method, body=None):
    request = context.REQUEST
    request["BODY"] = json.dumps(body or {}).encode()
    request.method = method
    service = getMultiAdapter(
        (context, request), name=f"{method}_application_json_@machine-translation"
    )
    return service.reply()


def test_the_endpoint_answers_status_and_takes_over_from_any_page_of_the_group(page):
    translate.translate_item(page, stub)
    assert _service(fr(page), "GET")["languages"]["fr"]["status"] == "machine"
    out = _service(fr(page), "POST", {"action": "take-over", "language": "fr"})
    assert out["languages"]["fr"]["status"] == "manual"
    out = _service(page, "POST", {"action": "hand-back", "language": "fr"})
    assert out["languages"]["fr"]["status"] == "machine"


def test_the_endpoint_refuses_what_it_can_t_do(page):
    translate.translate_item(page, stub)
    assert "error" in _service(page, "POST", {"action": "delete", "language": "fr"})
    assert "error" in _service(page, "POST", {"action": "take-over", "language": "de"})
    assert "error" in _service(
        page, "POST", {"action": "hand-back-block", "language": "fr"}
    )
