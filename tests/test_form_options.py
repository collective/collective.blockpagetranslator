"""A form's options in a translation (#644, decision 6, option b).

A form block keeps its questions in `subblocks`. A choice question's options
are either a plain list (`input_values`: each option is both what people read
and what the form submits) or label/value pairs (`set_values` on,
`display_values`: the value is language independent, and not in the search
text).

Translated, a plain list would submit French: answers split by language, and
a rule waiting on "Yes" stops matching. The block's search text says what to
do instead, with no schema, in additional attributes on each word's field:
`data-labels`, where its translation's labels go, and `data-switch`, a field
turned on to use them. The translation keeps the source's words as the
values, writes `{label, value}` pairs to `data-labels` (the translated words
the labels, the source's the values), and turns `data-switch` on. Answers and
rules are then the same in every language, and no existing form has to be
converted by hand.
"""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator import translators
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import re
import translated


def option(n, words):
    """An option's field, with where its labels go and what turns them on."""
    return (
        f'<div data-field="subblocks/0/input_values/{n}"'
        ' data-labels="subblocks/0/display_values"'
        f' data-switch="subblocks/0/set_values">{words}</div>'
    )


def form():
    """A form block: its questions, and their search text."""
    return {
        "@type": "form",
        "title": "Tell us",
        "subblocks": [
            {
                "field_id": "call",
                "field_type": "single_choice",
                "label": "Can we call you?",
                "input_values": ["Yes", "No"],
            },
            {
                "field_id": "phone",
                "field_type": "text",
                "label": "Phone",
                "rules": [
                    {
                        "action": "show",
                        "question": "call",
                        "condition": "value_is",
                        "value": "Yes",
                    }
                ],
            },
            {
                "field_id": "region",
                "field_type": "select",
                "label": "Region",
                "set_values": True,
                "display_values": [{"label": "The far west", "value": "west"}],
            },
        ],
        "searchableText": (
            '<div data-field="title">Tell us</div>'
            '<div data-list="subblocks" data-id-field="field_id"></div>'
            '<div data-field="subblocks/0/label">Can we call you?</div>'
            f"{option(0, 'Yes')}{option(1, 'No')}"
            '<div data-field="subblocks/1/label">Phone</div>'
            '<div data-field="subblocks/2/label">Region</div>'
            '<div data-field="subblocks/2/display_values/0/label">The far west</div>'
        ),
    }


def note(text):
    return {
        "@type": "card",
        "title": text,
        "searchableText": f'<div data-field="title">{text}</div>',
    }


def fake(htmls, source, target):
    """`FR ` before each field's words."""
    return translators.mark(htmls, f"{target.upper()} ")


@pytest.fixture
def page(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    en = api.content.create(portal["en"], "Document", id="contact", title="Contact")
    en.blocks = {"f": form(), "n": note("Before you start")}
    en.blocks_layout = {"items": ["f", "n"]}
    return en


def questions(en):
    t = ITranslationManager(en).get_translation("fr")
    return {q["@canonical"]: q for q in translated.block(t, "f")["subblocks"]}


def test_a_plain_list_submits_the_source_s_options(page):
    translate.translate_item(page, fake)
    call = questions(page)["call"]
    assert call["set_values"] is True
    assert call["display_values"] == [
        {"label": "FR Yes", "value": "Yes"},
        {"label": "FR No", "value": "No"},
    ]
    assert call["input_values"] == ["Yes", "No"]


def test_a_list_whose_words_come_back_the_same_is_converted_too(page):
    # "OK" is French too: every translation of a form has the same shape.
    translate.translate_item(page, lambda htmls, source, target: list(htmls))
    call = questions(page)["call"]
    assert call["set_values"] is True
    assert call["display_values"] == [
        {"label": "Yes", "value": "Yes"},
        {"label": "No", "value": "No"},
    ]


def test_without_the_attributes_a_plain_list_is_translated_as_any_words(page):
    # Nothing but the attributes says the words are values: the package knows
    # no forms.
    block = form()
    block["searchableText"] = re.sub(
        r' data-(?:labels|switch)="[^"]*"', "", block["searchableText"]
    )
    page.blocks = {**page.blocks, "f": block}
    translate.translate_item(page, fake)
    call = questions(page)["call"]
    assert call["input_values"] == ["FR Yes", "FR No"]
    assert "set_values" not in call


def test_the_question_s_own_words_are_still_translated(page):
    translate.translate_item(page, fake)
    assert questions(page)["call"]["label"] == "FR Can we call you?"


def test_options_with_values_already_set_keep_theirs(page):
    translate.translate_item(page, fake)
    assert questions(page)["region"]["display_values"] == [
        {"label": "FR The far west", "value": "west"}
    ]


def test_a_rule_waiting_on_an_answer_still_matches_one(page):
    translate.translate_item(page, fake)
    found = questions(page)
    values = [o["value"] for o in found["call"]["display_values"]]
    assert found["phone"]["rules"][0]["value"] in values


def test_the_source_form_is_unchanged(page):
    translate.translate_item(page, fake)
    call = page.blocks["f"]["subblocks"][0]
    assert call["input_values"] == ["Yes", "No"]
    assert "set_values" not in call
    assert "display_values" not in call


def test_a_form_kept_from_an_earlier_translation_still_submits_the_source_s(page):
    # Another block changes: the form isn't sent again, but is rebuilt from
    # the source with the words the translation already has.
    translate.translate_item(page, fake)
    page.blocks = {**page.blocks, "n": note("Before you begin")}
    translate.translate_item(page, fake)
    assert questions(page)["call"]["display_values"] == [
        {"label": "FR Yes", "value": "Yes"},
        {"label": "FR No", "value": "No"},
    ]


def test_each_question_keeps_its_id(page):
    # Rules name the question they read, and formsupport files answers, by
    # its id: kept, both hold in every language. A translation is a page of
    # its own, so its ids needn't differ from the source's.
    translate.translate_item(page, fake)
    found = questions(page)
    assert [q["field_id"] for q in found.values()] == ["call", "phone", "region"]
    assert found["phone"]["rules"][0]["question"] == "call"
