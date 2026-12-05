"""Translating a page into its translations: what is sent, what is written,
and what is left alone (#644's tests, against a fake translator)."""

from collective.blockpagetranslator import block_html
from collective.blockpagetranslator import translate
from lxml import html as lxml_html
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import translated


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
    assert translated.layout(t) == ["a", "b"]
    assert not {"a", "b"} & set(t.blocks)  # blocks of their own
    assert translated.block(t, "a")["@translation"] == {
        "fingerprint": block_html.fingerprint(page.blocks["a"]["searchableText"]),
        "by": "machine",
    }
    assert translated.block(t, "a")["title"] == "FR First"
    assert translated.block(t, "b")["value"] == [
        {"type": "p", "children": [{"text": "FR Words"}]}
    ]
    assert (
        translated.block(t, "a")["searchableText"]
        == '<div data-field="title">FR First</div>'
    )
    assert (t.title, t.description) == ("FR Report", "FR A summary")


def test_fields_not_in_the_text_follow_the_source(page):
    translate.translate_item(page, Fake())
    page.blocks = {**page.blocks, "a": card("First", href="/elsewhere")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert translated.block(fr(page), "a")["href"] == "/elsewhere"
    assert fake.sent == []  # its text didn't change


def test_a_rerun_after_one_edit_sends_only_that_block(page):
    translate.translate_item(page, Fake())
    page.blocks = {**page.blocks, "b": slate_block("New words")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert fake.sent == [[page.blocks["b"]["searchableText"]]]
    assert translated.block(fr(page), "a")["title"] == "FR First"
    assert (
        translated.block(fr(page), "b")["value"][0]["children"][0]["text"]
        == "FR New words"
    )


def test_a_block_a_person_rewrote_is_theirs(page):
    translate.translate_item(page, Fake())
    t = fr(page)
    # As the editor's save writes it: the field, its searchableText, and the
    # record Inka makes a person's.
    own_id = next(i for i, b in t.blocks.items() if b["@canonical"] == "a")
    mine = translated.block(t, "a")
    t.blocks = {
        **t.blocks,
        own_id: {
            **mine,
            "title": "Premier",
            "searchableText": '<div data-field="title">Premier</div>',
            "@translation": {**mine["@translation"], "by": "manual"},
        },
    }
    page.blocks = {**page.blocks, "a": card("First, changed")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert translated.block(fr(page), "a")["title"] == "Premier"
    assert fake.sent == []


def test_a_block_with_text_and_no_record_is_a_person_s(page):
    # Copied by a person, or written before records: never written over.
    translate.translate_item(page, Fake())
    t = fr(page)
    own_id = next(i for i, b in t.blocks.items() if b["@canonical"] == "a")
    t.blocks = {
        **t.blocks,
        own_id: {k: v for k, v in t.blocks[own_id].items() if k != "@translation"},
    }
    page.blocks = {**page.blocks, "a": card("First, changed")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert translated.block(fr(page), "a")["title"] == "FR First"
    assert fake.sent == []


def test_a_title_a_person_rewrote_is_theirs(page):
    translate.translate_item(page, Fake())
    fr(page).title = "Rapport"
    page.title = "Report, changed"
    translate.translate_item(page, Fake())
    assert fr(page).title == "Rapport"
    assert fr(page).description == "FR A summary"


def test_a_changed_title_is_translated_again(page):
    translate.translate_item(page, Fake())
    page.title = "Report, changed"
    fake = Fake()
    translate.translate_item(page, fake)
    assert fr(page).title == "FR Report, changed"
    assert fake.sent == [['<div data-field="title">Report, changed</div>']]


def test_a_result_for_a_source_changed_meanwhile_is_refused(page):
    translate.translate_item(page, Fake())
    page.blocks = {**page.blocks, "a": card("Second")}
    planned = translate.plan(page, "fr")
    results = Fake()([html for _, html in planned.texts], "en", "fr")
    page.blocks = {**page.blocks, "a": card("Changed while it ran")}
    report = translate.apply(page, "fr", planned, results)
    assert report["refused"] == ["a"]
    assert translated.block(fr(page), "a")["title"] == "FR First"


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
    s = translated.block(fr(page), "s")
    assert s["heading"] == "FR Heading"
    assert translated.block(fr(page), "c")["title"] == "FR Inner"
    # The child has an id of its own, and the container's layout names it.
    (child_id,) = s["blocks"]
    assert child_id != "c"
    assert s["blocks_layout"] == {"items": [child_id]}


def test_a_block_removed_from_the_source_goes(page):
    translate.translate_item(page, Fake())
    page.blocks = {"a": page.blocks["a"]}
    page.blocks_layout = {"items": ["a"]}
    translate.translate_item(page, Fake())
    assert [b["@canonical"] for b in fr(page).blocks.values()] == ["a"]
    assert translated.layout(fr(page)) == ["a"]


def test_a_block_with_no_text_is_copied(page):
    page.blocks = {**page.blocks, "img": {"@type": "image", "url": "/pic"}}
    page.blocks_layout = {"items": ["a", "b", "img"]}
    translate.translate_item(page, Fake())
    assert translated.block(fr(page), "img") == {
        "@type": "image",
        "url": "/pic",
        "@canonical": "img",
    }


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
    assert translated.block(fr(page), "p") == {**page.blocks["p"], "@canonical": "p"}


def test_a_block_copied_without_words_is_translated_once_it_has_them(page):
    # A block with no search text is copied as it is (a template's, before its
    # own blocks had search text). With no words, it is no one's yet: once its
    # source has words, they are translated.
    page.blocks = {
        **page.blocks,
        "a": {k: v for k, v in card("First").items() if k != "searchableText"},
    }
    translate.translate_item(page, Fake())
    assert translated.block(fr(page), "a")["title"] == "First"
    assert "@translation" not in translated.block(fr(page), "a")
    page.blocks = {**page.blocks, "a": card("First")}
    fake = Fake()
    translate.translate_item(page, fake)
    assert fake.sent == [[page.blocks["a"]["searchableText"]]]
    assert translated.block(fr(page), "a")["title"] == "FR First"
    assert translated.block(fr(page), "a")["@translation"]["by"] == "machine"
