"""Translating a page into its translations: what is sent, what is written,
and what is left alone (#644's tests, against a fake translator)."""

from collective.blockpagetranslator import translate
from lxml import html as lxml_html
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest


def card(title, href="/x"):
    return {
        "@type": "card",
        "title": title,
        "href": href,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


def slate_block(text):
    return {
        "@type": "slate",
        "value": [{"type": "p", "children": [{"text": text}]}],
        "searchableText": f'<div data-field="value" data-format="slate"><p data-slate="0">{text}</p></div>',
    }


class Fake:
    """Puts "FR " before the text of each field, and records what it was sent."""

    def __init__(self):
        self.sent = []

    def __call__(self, htmls, source, target):
        self.sent.append(list(htmls))
        out = []
        for html in htmls:
            parts = []
            for el in lxml_html.fragments_fromstring(html):
                inner = el if el.get("data-format") != "slate" else el[0]
                inner.text = f"{target.upper()} {inner.text}"
                parts.append(lxml_html.tostring(el, encoding="unicode"))
            out.append("".join(parts))
        return out


@pytest.fixture
def page(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    en = api.content.create(
        portal["en"], "Document", id="report", title="Report", description="A summary"
    )
    en.blocks = {"a": card("First"), "b": slate_block("Words")}
    en.blocks_layout = {"items": ["a", "b"]}
    return en


def fr(en):
    return ITranslationManager(en).get_translation("fr")


def test_blocks_and_the_page_s_title_are_translated(page):
    fake = Fake()
    translate.translate_item(page, fake)
    t = fr(page)
    assert t.blocks_layout == {"items": ["a", "b"]}
    assert t.blocks["a"]["title"] == "FR First"
    assert t.blocks["b"]["value"] == [{"type": "p", "children": [{"text": "FR Words"}]}]
    assert t.blocks["a"]["searchableText"] == '<div data-field="title">FR First</div>'
    assert (t.title, t.description) == ("FR Report", "FR A summary")


def test_fields_not_in_the_text_follow_the_source(page):
    translate.translate_item(page, Fake())
    page.blocks = {**page.blocks, "a": card("First", href="/elsewhere")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert fr(page).blocks["a"]["href"] == "/elsewhere"
    assert fake.sent == []  # its text didn't change


def test_a_rerun_after_one_edit_sends_only_that_block(page):
    translate.translate_item(page, Fake())
    page.blocks = {**page.blocks, "b": slate_block("New words")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert fake.sent == [[page.blocks["b"]["searchableText"]]]
    assert fr(page).blocks["a"]["title"] == "FR First"
    assert fr(page).blocks["b"]["value"][0]["children"][0]["text"] == "FR New words"


def test_a_block_corrected_by_hand_survives_and_is_flagged(page):
    translate.translate_item(page, Fake())
    t = fr(page)
    # As the editor's save writes it: the field and its searchableText.
    t.blocks = {
        **t.blocks,
        "a": {
            **t.blocks["a"],
            "title": "Premier",
            "searchableText": '<div data-field="title">Premier</div>',
        },
    }
    page.blocks = {**page.blocks, "a": card("First, changed")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert fr(page).blocks["a"]["title"] == "Premier"
    assert fake.sent == []
    assert translate.needs_review(fr(page)) == ["a"]


def test_a_result_for_a_source_changed_meanwhile_is_refused(page):
    translate.translate_item(page, Fake())
    page.blocks = {**page.blocks, "a": card("Second")}
    planned = translate.plan(page, "fr")
    results = Fake()([html for _, html in planned.texts], "en", "fr")
    page.blocks = {**page.blocks, "a": card("Changed while it ran")}
    report = translate.apply(page, "fr", planned, results)
    assert report["refused"] == ["a"]
    assert fr(page).blocks["a"]["title"] == "FR First"


def test_a_container_s_blocks_are_translated(page):
    page.blocks = {
        "s": {
            "@type": "section",
            "searchableText": '<div data-field="heading">Heading</div>',
            "heading": "Heading",
            "blocks": {"c": card("Inner")},
            "blocks_layout": {"items": ["c"]},
        }
    }
    page.blocks_layout = {"items": ["s"]}
    translate.translate_item(page, Fake())
    s = fr(page).blocks["s"]
    assert s["heading"] == "FR Heading"
    assert s["blocks"]["c"]["title"] == "FR Inner"


def test_a_block_removed_from_the_source_goes(page):
    translate.translate_item(page, Fake())
    page.blocks = {"a": page.blocks["a"]}
    page.blocks_layout = {"items": ["a"]}
    translate.translate_item(page, Fake())
    assert list(fr(page).blocks) == ["a"]
    assert fr(page).blocks_layout == {"items": ["a"]}


def test_a_block_with_no_text_is_copied(page):
    page.blocks = {**page.blocks, "img": {"@type": "image", "url": "/pic"}}
    page.blocks_layout = {"items": ["a", "b", "img"]}
    translate.translate_item(page, Fake())
    assert fr(page).blocks["img"] == {"@type": "image", "url": "/pic"}


def test_a_block_whose_search_text_is_plain_is_copied_not_sent(page):
    # Search text written as plain words marks no field: nothing says where a
    # translation would go. The frontend writes HTML when it asks to.
    page.blocks = {
        **page.blocks,
        "p": {"@type": "card", "title": "Plain", "searchableText": "Plain"},
    }
    page.blocks_layout = {"items": ["a", "b", "p"]}
    fake = Fake()
    translate.translate_item(page, fake)
    assert "Plain" not in fake.sent[0]
    assert fr(page).blocks["p"] == page.blocks["p"]
