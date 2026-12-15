"""What is sent to a translator that bills by the character: a block's HTML
with only what the translation needs (wire.py), and the answer made into the
block's HTML again.

Google bills every character sent, markup included. Of a site's block HTML,
a third was markup that tells this package, not the translator, where each
translated piece goes: each field's `data-field` and `data-format`, and each
slate element's `data-slate`. Those stay here; the translator is sent the
words, the elements that hold them, and short markers.
"""

from collective.blockpagetranslator import block_html
from collective.blockpagetranslator import wire

import pytest


TITLE = '<div data-field="title">Annual report</div>'
SLATE = (
    '<div data-field="value" data-format="slate">'
    '<p data-slate="0">Some <strong data-slate="1">bold</strong> words</p>'
    "</div>"
)


def test_one_text_field_is_sent_as_its_words():
    assert wire.compact(TITLE) == "Annual report"
    assert wire.expand("Rapport annuel", TITLE) == (
        '<div data-field="title">Rapport annuel</div>'
    )


def test_one_slate_field_is_sent_with_short_markers():
    # Its first element is always the value's element 0: no marker needed.
    assert wire.compact(SLATE) == "<p>Some <strong s=1>bold</strong> words</p>"
    assert wire.expand("<p>Des mots en <strong s=1>gras</strong></p>", SLATE) == (
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0">Des mots en <strong data-slate="1">gras</strong></p>'
        "</div>"
    )


def test_a_leaf_s_marker_is_short_too():
    html = (
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0"><span data-slate-leaf="1">x</span></p></div>'
    )
    assert wire.compact(html) == "<p><span l=1>x</span></p>"
    assert wire.expand("<p><span l=1>y</span></p>", html) == html.replace(">x<", ">y<")


def test_an_answer_with_quoted_markers_is_read():
    # Google gives back the markup as it writes it, quoted.
    assert wire.expand('<p>Des <strong s="1">mots</strong></p>', SLATE) == (
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0">Des <strong data-slate="1">mots</strong></p>'
        "</div>"
    )


def test_several_fields_are_sent_numbered():
    html = TITLE + SLATE
    assert wire.compact(html) == (
        "<div i=0>Annual report</div>"
        "<div i=1><p>Some <strong s=1>bold</strong> words</p></div>"
    )
    answer = (
        "<div i=0>Rapport annuel</div>"
        '<div i=1><p>Des <strong s="1">mots</strong></p></div>'
    )
    assert wire.expand(answer, html) == (
        '<div data-field="title">Rapport annuel</div>'
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0">Des <strong data-slate="1">mots</strong></p></div>'
    )


def test_fields_answered_in_another_order_go_back_where_they_were():
    html = TITLE + '<div data-field="description">A summary</div>'
    answer = '<div i="1">Un résumé</div><div i="0">Rapport</div>'
    assert wire.expand(answer, html) == (
        '<div data-field="title">Rapport</div>'
        '<div data-field="description">Un résumé</div>'
    )


def test_a_field_not_to_translate_is_not_sent():
    # Google bills what it doesn't translate.
    name = '<div data-field="name" translate="no">ACME</div>'
    html = TITLE + name
    assert wire.compact(html) == "Annual report"
    assert wire.expand("Rapport", html) == (
        '<div data-field="title">Rapport</div>' + name
    )


def test_a_block_with_nothing_to_translate_sends_nothing():
    name = '<div data-field="name" translate="no">ACME</div>'
    assert wire.compact(name) == ""
    assert wire.expand("", name) == name


def test_words_that_look_like_markers_are_left_alone():
    html = '<div data-field="title">a s="1" &amp; b &lt;i&gt;</div>'
    assert wire.compact(html) == 'a s="1" &amp; b &lt;i&gt;'
    assert wire.expand('x s="1" &amp; y', html) == (
        '<div data-field="title">x s="1" &amp; y</div>'
    )


def test_a_field_missing_from_the_answer_raises():
    with pytest.raises(ValueError, match="fields"):
        wire.expand("<div i=0>Rapport</div>", TITLE + SLATE)


def test_words_outside_the_fields_of_the_answer_raise():
    with pytest.raises(ValueError, match="outside"):
        wire.expand("stray <div i=0>a</div><div i=1><p>b</p></div>", TITLE + SLATE)


def test_html_already_using_a_short_marker_raises():
    # Its own attribute would be taken for a marker.
    html = '<div data-field="value" data-format="slate"><p data-slate="0" s="x">a</p></div>'
    with pytest.raises(ValueError, match="s="):
        wire.compact(html)


def test_size_is_what_is_sent():
    assert wire.size(TITLE + SLATE) == len(wire.compact(TITLE + SLATE))


def test_a_block_written_back_from_a_compact_answer_is_as_from_a_full_one():
    block = {
        "@type": "slate",
        "value": [
            {
                "type": "p",
                "children": [
                    {"text": "Some "},
                    {"type": "strong", "children": [{"text": "bold"}]},
                    {"text": " words"},
                ],
            }
        ],
    }
    full = (
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0">Des <strong data-slate="1">mots</strong></p></div>'
    )
    compact = wire.expand('<p>Des <strong s="1">mots</strong></p>', SLATE)
    assert block_html.write_back(block, compact) == block_html.write_back(block, full)


def test_compacting_a_translator_sends_compact_text_and_answers_full_html():
    sent = []

    def translator(texts, source, target):
        sent.append(list(texts))
        return [t.replace("Annual report", "Rapport annuel") for t in texts]

    name = '<div data-field="name" translate="no">ACME</div>'
    out = wire.compacting(translator)([TITLE, name, SLATE], "en", "fr")

    # The block with nothing to translate isn't sent.
    assert sent == [["Annual report", "<p>Some <strong s=1>bold</strong> words</p>"]]
    assert out == ['<div data-field="title">Rapport annuel</div>', name, SLATE]
