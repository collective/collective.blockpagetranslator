"""A block's `searchableText` may be HTML that marks each field
(`<div data-field="title">…</div>`): the translation source. The catalog
indexes its text, not its tags or attribute names."""

from plone import api
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID

import pytest


HTML = (
    '<div data-field="title">Annual report</div>'
    '<p class="lead" data-field="description">Our findings &amp; outcomes</p>'
)


@pytest.fixture
def portal(integration):
    portal = integration["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    return portal


def page(portal, id_, block):
    obj = api.content.create(portal, "Document", id=id_, title=id_)
    obj.blocks = {"b": block}
    obj.blocks_layout = {"items": ["b"]}
    obj.reindexObject()
    return obj


def found(portal, word):
    return [b.getId for b in api.content.find(SearchableText=word)]


def test_html_searchable_text_is_found_by_its_words(portal):
    page(portal, "html", {"@type": "teaser", "searchableText": HTML})
    for word in ("Annual", "findings", "outcomes"):
        assert found(portal, word) == ["html"], word


def test_not_by_its_tags_or_attributes(portal):
    page(portal, "html", {"@type": "teaser", "searchableText": HTML})
    for word in ("div", "data-field", "field", "lead", "class", "amp"):
        assert found(portal, word) == [], word


def test_plain_searchable_text_is_indexed_as_it_is(portal):
    page(portal, "plain", {"@type": "teaser", "searchableText": "Plain words a < b"})
    assert found(portal, "Plain") == ["plain"]


def test_a_block_without_searchable_text_is_indexed_as_before(portal):
    slate = {
        "@type": "slate",
        "value": [{"type": "p", "children": [{"text": "Slate words"}]}],
        "plaintext": "Slate words",
    }
    page(portal, "slate", slate)
    assert found(portal, "Slate") == ["slate"]


def test_inline_markup_stays_inside_its_word(portal):
    # Only block elements (and line breaks) part words, as an editor's plain text does.
    html = (
        '<div data-field="value" data-format="slate">'
        '<p>un<u>believ</u>able H<sub>2</sub>O re<a href="/x">ad</a></p>'
        "<ul><li>one</li><li>two</li></ul>line<br>break</div>"
    )
    page(portal, "inline", {"@type": "slate", "searchableText": html})
    for word in ("unbelievable", "H2O", "read", "one", "two", "line", "break"):
        assert found(portal, word) == ["inline"], word
    for part in ("believ", "able"):
        assert found(portal, part) == [], part
