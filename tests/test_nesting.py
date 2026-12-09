"""A translation's blocks are copies at every depth, each with `@canonical`
naming its source: every block in a region under a new id, every item of an
object list under its own (a form's rules name its questions by their ids).
The backend has no schema: the search text names each container whose items
have ids:

- `<div data-regions="box"></div>`: the object at that path holds `blocks`,
  and every list in its `blocks_layout` names keys of them;
- `<div data-list="table/rows" data-id-field="key"></div>`: an object list,
  its items keyed by `key`.
"""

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


class Fake:
    """Puts "FR " before the text of each field, and records what it was
    sent. An element it is sent that is not a field fails it: it would be
    sent to a real translator too."""

    def __init__(self):
        self.sent = []

    def __call__(self, htmls, source, target):
        self.sent.append(list(htmls))
        out = []
        for html in htmls:
            parts = []
            for el in lxml_html.fragments_fromstring(html):
                assert el.get("data-field") is not None, html
                el.text = f"{target.upper()} {el.text}"
                parts.append(lxml_html.tostring(el, encoding="unicode"))
            out.append("".join(parts))
        return out


def regions(at=""):
    return f'<div data-regions="{at}"></div>'


def object_list(at, id_field):
    return f'<div data-list="{at}" data-id-field="{id_field}"></div>'


def field(at, text):
    return f'<div data-field="{at}">{text}</div>'


def link(text):
    return {"@type": "link", "text": text, "searchableText": field("text", text)}


@pytest.fixture
def page(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return api.content.create(portal["en"], "Document", id="nested", title="Nested")


def fr(en):
    return ITranslationManager(en).get_translation("fr")


def put(page, **blocks):
    page.blocks = blocks
    page.blocks_layout = {"items": list(blocks)}


def at(node, path: str):
    for part in path.split("/"):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def test_every_region_of_a_container_names_its_blocks_new_ids(page):
    # A footer keeps its links in a region of their own name, not `items`.
    put(
        page,
        f={
            "@type": "footer",
            "searchableText": regions(),
            "blocks": {"l1": link("Careers"), "l2": link("Contact")},
            "blocks_layout": {"footerLinks": ["l1"], "more": ["l2"]},
        },
    )
    translate.translate_item(page, Fake())
    footer = translated.block(fr(page), "f")
    ids = {b["@canonical"]: i for i, b in footer["blocks"].items()}
    assert footer["blocks_layout"] == {"footerLinks": [ids["l1"]], "more": [ids["l2"]]}
    assert not {"l1", "l2"} & set(footer["blocks"])
    assert translated.block(fr(page), "l1")["text"] == "FR Careers"


def test_every_region_of_data_names_its_blocks_new_ids(page):
    put(
        page,
        a={
            "@type": "accordion",
            "searchableText": regions("data"),
            "data": {
                "blocks": {"p": link("Panel")},
                "blocks_layout": {"panels": ["p"]},
            },
        },
    )
    translate.translate_item(page, Fake())
    data = translated.block(fr(page), "a")["data"]
    (own,) = data["blocks"]
    assert own != "p"
    assert data["blocks_layout"] == {"panels": [own]}


def table():
    return {
        "@type": "table",
        "searchableText": "".join([
            object_list("table/rows", "key"),
            object_list("table/rows/0/cells", "key"),
            field("table/rows/0/cells/0/value", "Header"),
            object_list("table/rows/1/cells", "key"),
            object_list("table/rows/1/cells/0/blocks", "@id"),
            field("table/rows/1/cells/0/blocks/0/text", "Cell"),
        ]),
        "table": {
            "rows": [
                {
                    "key": "r1",
                    "cells": [{"key": "c1", "@type": "headerCell", "value": "Header"}],
                },
                {
                    "key": "r2",
                    "cells": [
                        {
                            "key": "c2",
                            "@type": "cell",
                            "blocks": [{"@id": "s", "@type": "link", "text": "Cell"}],
                        }
                    ],
                },
            ]
        },
    }


def test_object_list_items_at_any_depth_keep_their_ids_and_record_them(page):
    put(page, t=table())
    translate.translate_item(page, Fake())
    out = translated.block(fr(page), "t")
    for path, id_field, source in [
        ("table/rows/0", "key", "r1"),
        ("table/rows/1", "key", "r2"),
        ("table/rows/0/cells/0", "key", "c1"),
        ("table/rows/1/cells/0", "key", "c2"),
        ("table/rows/1/cells/0/blocks/0", "@id", "s"),
    ]:
        item = at(out, path)
        assert item["@canonical"] == source, path
        # A translation is a page of its own: an item's id can be the
        # source's, and whatever names it (a form's rules) still finds it.
        assert item[id_field] == source, path
    # The words are written where the source's were.
    assert at(out, "table/rows/0/cells/0/value") == "FR Header"
    assert at(out, "table/rows/1/cells/0/blocks/0/text") == "FR Cell"


def test_a_region_the_indexer_does_not_visit_and_what_its_blocks_hold(page):
    put(
        page,
        b={
            "@type": "boxed",
            "searchableText": "".join([
                regions("box"),
                regions("box/blocks/s"),
                object_list("box/blocks/s/blocks/f/subblocks", "field_id"),
                field("box/blocks/s/blocks/f/subblocks/0/label", "Name"),
            ]),
            "box": {
                "blocks": {
                    "s": {
                        "@type": "section",
                        "blocks": {
                            "f": {
                                "@type": "form",
                                "subblocks": [{"field_id": "q1", "label": "Name"}],
                            }
                        },
                        "blocks_layout": {"items": ["f"]},
                    }
                },
                "blocks_layout": {"items": ["s"]},
            },
        },
    )
    translate.translate_item(page, Fake())
    box = translated.block(fr(page), "b")["box"]
    (s_id,) = box["blocks"]
    assert s_id != "s"
    assert box["blocks_layout"] == {"items": [s_id]}
    section = box["blocks"][s_id]
    assert section["@canonical"] == "s"
    (f_id,) = section["blocks"]
    assert f_id != "f"
    assert section["blocks_layout"] == {"items": [f_id]}
    form = section["blocks"][f_id]
    assert form["@canonical"] == "f"
    (question,) = form["subblocks"]
    assert question["@canonical"] == "q1"
    assert question["field_id"] == "q1"
    assert question["label"] == "FR Name"


def test_a_block_with_no_words_keeps_its_items_ids_and_nothing_is_sent(page):
    put(
        page,
        f={
            "@type": "form",
            "searchableText": object_list("subblocks", "field_id"),
            "subblocks": [{"field_id": "q1"}, {"field_id": "q2"}],
        },
    )
    fake = Fake()
    translate.translate_item(page, fake)
    # Only the page's title is sent.
    assert fake.sent == [[field("title", "Nested")]]
    items = translated.block(fr(page), "f")["subblocks"]
    assert [i["@canonical"] for i in items] == ["q1", "q2"]
    assert [i["field_id"] for i in items] == ["q1", "q2"]


def test_the_guide_is_not_sent_to_the_translator(page):
    put(page, t=table())
    fake = Fake()
    translate.translate_item(page, fake)
    (sent,) = [html for batch in fake.sent for html in batch if "Header" in html]
    assert "data-list" not in sent and "data-regions" not in sent


def test_ids_stay_the_same_when_the_page_is_translated_again(page):
    put(page, t=table(), l=link("Other"))
    translate.translate_item(page, Fake())
    before = translated.block(fr(page), "t")
    page.blocks = {**page.blocks, "l": link("Changed")}
    translate.translate_item(page, Fake())
    assert translated.block(fr(page), "t") == before
