"""Reading a block's searchableText HTML and writing a translation of it back.

The HTML is the format Inka writes when a frontend asks for it (Inka's
frontend guide, "Search text as HTML, for translation"). The HTML in these
tests is what Inka's own tests assert it writes for the same blocks
(packages/helpers/searchableText.test.js), so both sides pin one format.
"""

from collective.blockpagetranslator import block_html
from copy import deepcopy

import pytest


def slate(text):
    return [{"type": "p", "children": [{"text": text}]}]


def test_pieces_are_each_field_with_its_path_and_format():
    html = (
        '<div data-field="title">First</div>'
        '<div data-field="value" data-format="slate"><p data-slate="0">Words</p></div>'
        '<div data-field="file" data-format="reference" translate="no">Annual report</div>'
    )
    assert [(p.path, p.format) for p in block_html.pieces(html)] == [
        (["title"], "text"),
        (["value"], "slate"),
        (["file"], "reference"),
    ]


def test_a_text_field_is_written_back():
    block = {"@type": "card", "title": "First", "description": "Second"}
    out = block_html.write_back(
        block,
        '<div data-field="title">Premier</div><div data-field="description">Deuxième</div>',
    )
    assert out == {"@type": "card", "title": "Premier", "description": "Deuxième"}


def test_entities_are_decoded_and_line_breaks_kept():
    block = {"@type": "card", "title": "x", "description": "x"}
    out = block_html.write_back(
        block,
        '<div data-field="title">A &amp; &lt;b&gt; "q"</div>'
        '<div data-field="description">Line one\nLine two</div>',
    )
    assert out["title"] == 'A & <b> "q"'
    assert out["description"] == "Line one\nLine two"


def test_the_block_given_is_not_changed():
    block = {"@type": "card", "title": "First"}
    before = deepcopy(block)
    block_html.write_back(block, '<div data-field="title">Premier</div>')
    assert block == before


SOURCE_SLATE = [
    {
        "type": "p",
        "children": [
            {"text": "un"},
            {"type": "strong", "children": [{"text": "believ"}]},
            {"text": "able "},
            {
                "type": "link",
                "data": {"url": "/x", "target": "_blank"},
                "children": [{"text": "here"}],
            },
        ],
    },
    {"type": "ul", "children": [{"type": "li", "children": [{"text": "one"}]}]},
]
# What Inka writes for SOURCE_SLATE.
SOURCE_HTML = (
    '<div data-field="value" data-format="slate">'
    '<p data-slate="0">un<strong data-slate="1">believ</strong>able <a data-slate="2">here</a></p>'
    '<ul data-slate="3"><li data-slate="4">one</li></ul></div>'
)


def test_slate_is_rebuilt_from_the_translation_keeping_each_element_s_data():
    # A translator may move words, and the inline elements with them.
    translated = (
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0"><a data-slate="2">ici</a> in<strong data-slate="1">croy</strong>able</p>'
        '<ul data-slate="3"><li data-slate="4">un</li></ul></div>'
    )
    out = block_html.write_back({"@type": "slate", "value": SOURCE_SLATE}, translated)
    assert out["value"] == [
        {
            "type": "p",
            "children": [
                {
                    "type": "link",
                    "data": {"url": "/x", "target": "_blank"},
                    "children": [{"text": "ici"}],
                },
                {"text": " in"},
                {"type": "strong", "children": [{"text": "croy"}]},
                {"text": "able"},
            ],
        },
        {"type": "ul", "children": [{"type": "li", "children": [{"text": "un"}]}]},
    ]


def test_writing_back_the_source_html_gives_the_source_slate():
    out = block_html.write_back({"@type": "slate", "value": SOURCE_SLATE}, SOURCE_HTML)
    assert out["value"] == SOURCE_SLATE


def test_a_leaf_keeps_its_marks():
    value = [
        {"type": "p", "children": [{"text": "Plain "}, {"text": "Bold", "bold": True}]}
    ]
    out = block_html.write_back(
        {"@type": "slate", "value": value},
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0">Simple <span data-slate-leaf="1">Gras</span></p></div>',
    )
    assert out["value"] == [
        {"type": "p", "children": [{"text": "Simple "}, {"text": "Gras", "bold": True}]}
    ]


def test_an_element_the_source_does_not_have_fails_loudly():
    with pytest.raises(ValueError, match="7"):
        block_html.write_back(
            {"@type": "slate", "value": slate("x")},
            '<div data-field="value" data-format="slate"><p data-slate="7">x</p></div>',
        )


def test_object_lists_are_reached_by_position():
    block = {
        "@type": "table",
        "table": {
            "rows": [
                {
                    "key": "r1",
                    "cells": [
                        {
                            "key": "c1",
                            "@type": "tableHeaderCell",
                            "value": slate("Header"),
                        }
                    ],
                },
                {
                    "key": "r2",
                    "cells": [
                        {
                            "key": "c2",
                            "@type": "tableCell",
                            "blocks": [
                                {"@id": "s", "@type": "slate", "value": slate("Cell")}
                            ],
                        }
                    ],
                },
            ]
        },
    }
    out = block_html.write_back(
        block,
        '<div data-field="table/rows/1/cells/0/blocks/0/value" data-format="slate">'
        '<p data-slate="0">Cellule</p></div>',
    )
    assert out["table"]["rows"][1]["cells"][0]["blocks"][0]["value"] == slate("Cellule")
    assert out["table"]["rows"][0] == block["table"]["rows"][0]


def test_a_key_with_slash_or_tilde_is_unescaped():
    block = {
        "@type": "inObject",
        "box": {"blocks": {"a/b~c": {"@type": "card", "title": "T"}}},
    }
    out = block_html.write_back(
        block, '<div data-field="box/blocks/a~1b~0c/title">Titre</div>'
    )
    assert out["box"]["blocks"]["a/b~c"]["title"] == "Titre"


def test_a_reference_is_left_alone():
    block = {
        "@type": "pdf",
        "file": [{"@id": "/files/report", "title": "Annual report"}],
    }
    out = block_html.write_back(
        block,
        '<div data-field="file" data-format="reference" translate="no">Rapport</div>',
    )
    assert out == block


def test_a_path_the_block_does_not_have_fails_loudly():
    with pytest.raises(KeyError, match="nope"):
        block_html.write_back({"@type": "card"}, '<div data-field="nope/title">x</div>')


def test_the_fingerprint_is_inka_s():
    # Inka records the same fingerprint on a block it translates
    # (sourceFingerprint, its test vector): a hash of the search text over its
    # UTF-16 code units, so an em dash is one and an emoji two.
    assert block_html.fingerprint("Design — We design in English. 👋") == (
        "5646dfa26d09d690"
    )


def test_the_fingerprint_is_the_html_s():
    assert block_html.fingerprint(SOURCE_HTML) == block_html.fingerprint(SOURCE_HTML)
    assert block_html.fingerprint(SOURCE_HTML) != block_html.fingerprint(
        SOURCE_HTML + " "
    )


GUIDED = (
    '<div data-regions=""></div>'
    '<div data-list="table/rows" data-id-field="key"></div>'
    '<div data-field="table/rows/0/label">A &amp; B</div>'
)


def test_the_guide_names_each_container_with_its_path():
    assert block_html.guide(GUIDED) == [
        block_html.Container("regions", []),
        block_html.Container("list", ["table", "rows"], "key"),
    ]


def test_a_guide_is_not_a_field():
    assert [p.path for p in block_html.pieces(GUIDED)] == [
        ["table", "rows", "0", "label"]
    ]


def test_a_translator_is_sent_the_fields_as_they_were_written():
    assert (
        block_html.fields_html(GUIDED)
        == '<div data-field="table/rows/0/label">A &amp; B</div>'
    )


def test_a_guide_element_written_otherwise_fails_loudly():
    with pytest.raises(ValueError):
        block_html.fields_html(
            '<div data-list="rows" data-id-field="key" hidden></div>'
        )


def test_a_list_with_no_id_field_fails_loudly():
    with pytest.raises(ValueError):
        block_html.guide('<div data-list="rows"></div>')


def test_plain_words_name_no_container():
    assert block_html.guide("Plain words") == []


VALUES = (
    '<div data-field="q/options/0">Yes</div>'
    '<div data-values="q/options" data-labels="q/labelled"'
    ' data-switch="q/labelled_on"></div>'
)


def test_a_values_guide_names_the_list_its_labels_and_its_switch():
    assert block_html.values(VALUES) == [
        block_html.Values(["q", "options"], ["q", "labelled"], ["q", "labelled_on"])
    ]


def test_a_values_guide_needs_no_switch():
    assert block_html.values(
        '<div data-values="options" data-labels="labelled"></div>'
    ) == [block_html.Values(["options"], ["labelled"], None)]


def test_a_values_guide_is_neither_a_field_nor_a_container_nor_sent():
    assert [p.path for p in block_html.pieces(VALUES)] == [["q", "options", "0"]]
    assert block_html.guide(VALUES) == []
    assert block_html.fields_html(VALUES) == '<div data-field="q/options/0">Yes</div>'


def test_a_values_guide_with_no_labels_fails_loudly():
    with pytest.raises(ValueError):
        block_html.values('<div data-values="options"></div>')


def test_plain_words_name_no_values():
    assert block_html.values("Plain words") == []
