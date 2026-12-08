"""A site can ask for a language's machine translations to be named from their
translated titles (settings.py, `translated_ids`), as a person renames a
translation plone.app.multilingual made with its source's id. Each is named
once, when machine translation first writes its title: a folder made on the
way to one of its items is named when it is translated, in any order. A later
title doesn't rename it, and nor does one a person has renamed."""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.behaviors import IMachineTranslation
from collective.blockpagetranslator.settings import TRANSLATED_IDS
from collective.blockpagetranslator.setuphandlers import add_translated_ids_setting
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.registry.interfaces import IRegistry
from zope.component import getUtility
from zope.interface import alsoProvides

import pytest


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def portal(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


@pytest.fixture
def named(portal):
    """French translations are named from their titles."""
    api.portal.set_registry_record(TRANSLATED_IDS, ["fr"])
    return portal


def path(obj) -> str:
    return "/".join(obj.getPhysicalPath()[2:])


def page(container, item_id, title):
    return api.content.create(container, "Document", id=item_id, title=title)


def test_the_setting_is_off_by_default(portal):
    assert api.portal.get_registry_record(TRANSLATED_IDS) == []
    contact = page(portal["en"], "contact", "Contact")
    translate.translate_item(contact, stub)
    assert path(translate.translation_of(contact, "fr")) == "fr/contact"


def test_a_folder_made_on_the_way_is_translated_when_its_turn_comes(portal):
    # Made empty, with its source's id, for an item in it: it is machine
    # translation's, not a page a person made (translate.made_by_hand).
    folder = page(portal["en"], "who", "Who we are")
    translate.translate_item(page(folder, "staff", "Our staff"), stub)
    fr = translate.translation_of(folder, "fr")
    assert fr.title == ""
    assert not translate.made_by_hand(fr)
    translate.translate_item(folder, stub)
    assert translate.translation_of(folder, "fr").title == "FR Who we are"


def test_the_upgrade_adds_the_setting(portal):
    registry = getUtility(IRegistry)
    del registry.records[TRANSLATED_IDS]
    add_translated_ids_setting(portal)
    assert api.portal.get_registry_record(TRANSLATED_IDS) == []


def test_the_record_holds_the_id_machine_translation_gave():
    IMachineTranslation["machine_translation"].validate({"id": "about-us"})


def test_a_machine_translation_is_named_from_its_translated_title(named):
    about = page(named["en"], "about-us", "About us")
    translate.translate_item(about, stub)
    fr = translate.translation_of(about, "fr")
    assert fr.title == "FR About us"
    assert path(fr) == "fr/fr-about-us"


def test_a_folder_made_on_the_way_is_named_when_it_is_translated(named):
    folder = page(named["en"], "who", "Who we are")
    staff = page(folder, "staff", "Our staff")
    translate.translate_item(staff, stub)
    # Its folder's translation was made for it, with the folder's id: its
    # title isn't translated yet.
    assert path(translate.translation_of(staff, "fr")) == "fr/who/fr-our-staff"

    translate.translate_item(folder, stub)
    assert path(translate.translation_of(folder, "fr")) == "fr/fr-who-we-are"
    assert (
        path(translate.translation_of(staff, "fr")) == "fr/fr-who-we-are/fr-our-staff"
    )


def test_a_later_title_does_not_rename_it(named):
    about = page(named["en"], "about-us", "About us")
    translate.translate_item(about, stub)
    about.title = "About the commission"
    translate.translate_item(about, stub)
    fr = translate.translation_of(about, "fr")
    assert fr.title == "FR About the commission"
    assert path(fr) == "fr/fr-about-us"


def test_a_translation_made_before_the_setting_keeps_its_id(portal):
    contact = page(portal["en"], "contact", "Contact")
    translate.translate_item(contact, stub)
    api.portal.set_registry_record(TRANSLATED_IDS, ["fr"])
    contact.title = "Contact the commission"
    translate.translate_item(contact, stub)
    assert path(translate.translation_of(contact, "fr")) == "fr/contact"


def test_one_a_person_renamed_keeps_its_name(named):
    folder = page(named["en"], "who", "Who we are")
    translate.translate_item(page(folder, "staff", "Our staff"), stub)
    api.content.rename(translate.translation_of(folder, "fr"), new_id="qui")
    translate.translate_item(folder, stub)
    assert path(translate.translation_of(folder, "fr")) == "fr/qui"


def test_a_taken_name_takes_a_free_one(named):
    page(named["fr"], "fr-about-us", "Another page")
    about = page(named["en"], "about-us", "About us")
    translate.translate_item(about, stub)
    assert path(translate.translation_of(about, "fr")) == "fr/fr-about-us-1"


def test_items_in_a_folder_that_keeps_ids_keep_them(named):
    templates = page(named["en"], "templates", "Page templates")
    templates.machine_translation = {"keep_ids": True}
    footer = page(templates, "footer", "Footer")
    translate.translate_item(footer, stub)
    assert path(translate.translation_of(footer, "fr")) == "fr/templates/footer"
