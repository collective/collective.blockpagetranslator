"""A translation's uid is a fixed function of its source's uid and its
language, so a page can link to a translation before it exists; and a
translation's links are switched to the pages' translations when it is
written."""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.uids import translation_uid
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.app.uuid.utils import uuidToObject
from zope.interface import alsoProvides

import pytest
import translated
import re
import transaction


class Stub:
    """Puts "<LANG> " before each piece of text."""

    def __call__(self, htmls, source, target):
        return [
            re.sub(r">([^<]+)<", lambda m: f">{target.upper()} {m.group(1)}<", html)
            for html in htmls
        ]


def linking(title: str, uid: str) -> dict:
    """A page's blocks with a link to `uid` in each place a stored link sits:
    a link field, a rich text link, and a template's @id."""
    return {
        "card": {
            "@type": "card",
            "title": title,
            "href": [{"@id": f"../resolveuid/{uid}"}],
            "@template": {"@id": f"../resolveuid/{uid}", "slot": "main"},
            "searchableText": f'<div data-field="title">{title}</div>',
        },
        "text": {
            "@type": "slate",
            "value": [
                {
                    "type": "p",
                    "children": [
                        {
                            "type": "link",
                            "data": {"url": f"resolveuid/{uid}"},
                            "children": [{"text": "More"}],
                        }
                    ],
                }
            ],
            "searchableText": (
                '<div data-field="value" data-format="slate">'
                '<p data-slate="0"><a data-slate="1">More</a></p></div>'
            ),
        },
    }


def links(translation) -> list[str]:
    card = translated.block(translation, "card")
    text = translated.block(translation, "text")
    return [
        card["href"][0]["@id"],
        card["@template"]["@id"],
        text["value"][0]["children"][0]["data"]["url"],
    ]


@pytest.fixture
def portal(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


def page(portal, id_: str, blocks: dict | None = None):
    en = api.content.create(portal["en"], "Document", id=id_, title=id_.title())
    en.blocks = blocks or {}
    en.blocks_layout = {"items": list(en.blocks)}
    return en


def test_the_uid_is_a_fixed_function_of_the_source_and_language():
    uid = "0123456789abcdef0123456789abcdef"
    assert translation_uid(uid, "fr") == translation_uid(uid, "fr")
    assert translation_uid(uid, "fr") != translation_uid(uid, "de")
    assert len(translation_uid(uid, "fr")) == 32
    int(translation_uid(uid, "fr"), 16)


def test_a_machine_translation_has_the_uid(portal):
    en = page(portal, "about")
    translate.translate_item(en, Stub())
    fr = ITranslationManager(en).get_translation("fr")
    assert api.content.get_uuid(fr) == translation_uid(api.content.get_uuid(en), "fr")
    assert uuidToObject(translation_uid(api.content.get_uuid(en), "fr")) == fr


def test_a_translation_a_person_makes_has_the_uid(portal):
    # German is translated by people: plone.app.multilingual's own add, as
    # Volto's Translate makes it.
    en = page(portal, "about")
    de = ITranslationManager(en).add_translation("de")
    assert api.content.get_uuid(de) == translation_uid(api.content.get_uuid(en), "de")
    assert api.content.find(UID=api.content.get_uuid(de))[0].getObject() == de


def test_a_translation_made_from_another_translation_takes_the_source_s(portal):
    en = page(portal, "about")
    de = ITranslationManager(en).add_translation("de")
    fr = ITranslationManager(de).add_translation("fr")
    assert api.content.get_uuid(fr) == translation_uid(api.content.get_uuid(en), "fr")


def test_the_default_language_s_page_keeps_its_uid(portal):
    en = api.content.create(portal["en"], "Document", id="about", title="About")
    uid = api.content.get_uuid(en)
    ITranslationManager(en).add_translation("de")
    assert api.content.get_uuid(en) == uid


def test_a_page_linked_as_a_translation_keeps_its_uid(multilingual_functional):
    # An existing page, once saved, may be linked to: its uid stays.
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    en = page(portal, "about")
    de = api.content.create(portal["de"], "Document", id="ueber", title="Über")
    transaction.commit()
    uid = api.content.get_uuid(de)
    ITranslationManager(en).register_translation("de", de)
    assert api.content.get_uuid(de) == uid


def test_a_link_to_a_page_not_yet_translated_points_at_its_translation(portal):
    contact = page(portal, "contact")
    about = page(portal, "about", linking("About", api.content.get_uuid(contact)))
    translate.translate_item(about, Stub())
    fr_uid = translation_uid(api.content.get_uuid(contact), "fr")
    fr_about = ITranslationManager(about).get_translation("fr")
    assert links(fr_about) == [
        f"../resolveuid/{fr_uid}",
        f"../resolveuid/{fr_uid}",
        f"resolveuid/{fr_uid}",
    ]
    # The link resolves once the page it names is translated.
    translate.translate_item(contact, Stub())
    assert uuidToObject(fr_uid) == ITranslationManager(contact).get_translation("fr")


def test_a_link_to_an_existing_translation_points_at_it(multilingual_functional):
    # A translation made before uids were fixed keeps its own uid; links go
    # to it.
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    contact = page(portal, "contact")
    old = api.content.create(portal["fr"], "Document", id="contact", title="Contact")
    transaction.commit()
    ITranslationManager(contact).register_translation("fr", old)
    about = page(portal, "about", linking("About", api.content.get_uuid(contact)))
    translate.translate_item(about, Stub())
    fr_about = ITranslationManager(about).get_translation("fr")
    assert links(fr_about)[0] == f"../resolveuid/{api.content.get_uuid(old)}"


def test_a_link_to_a_file_is_switched_to_the_file_s_translation(portal):
    # A file is translated as a page is: its translation, with its title in
    # the page's language, downloads the same file.
    file_ = api.content.create(portal["en"], "File", id="report.pdf")
    uid = api.content.get_uuid(file_)
    about = page(portal, "about", linking("About", uid))
    translate.translate_item(about, Stub())
    fr_about = ITranslationManager(about).get_translation("fr")
    assert set(links(fr_about)) == {
        f"../resolveuid/{translation_uid(uid, 'fr')}",
        f"resolveuid/{translation_uid(uid, 'fr')}",
    }


def test_a_link_to_a_shared_item_is_kept(portal):
    # An item outside the language folders (shared templates) has no
    # translation.
    shared = api.content.create(portal, "Document", id="templates", title="Templates")
    uid = api.content.get_uuid(shared)
    about = page(portal, "about", linking("About", uid))
    translate.translate_item(about, Stub())
    fr_about = ITranslationManager(about).get_translation("fr")
    assert links(fr_about)[0] == f"../resolveuid/{uid}"


def test_a_rerun_after_switching_sends_nothing_and_flags_nothing(portal):
    contact = page(portal, "contact")
    about = page(portal, "about", linking("About", api.content.get_uuid(contact)))
    translate.translate_item(about, Stub())
    translate.translate_item(contact, Stub())
    sent = []
    translate.translate_item(about, lambda h, s, t: sent.append(h) or Stub()(h, s, t))
    fr_about = ITranslationManager(about).get_translation("fr")
    assert sent == []
    assert translated.block(fr_about, "card")["title"] == "FR About"
