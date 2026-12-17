"""A site can ask for a language's machine translations to be named from their
translated titles (settings.py, `translated_ids`), as a person renames a
translation plone.app.multilingual made with its source's id. Each is named
once, when machine translation first writes its title. A folder is translated
before anything in it, so it is named while it is empty. A later title doesn't
rename it, and nor does one a person has renamed."""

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


def made_empty(source, language):
    """A translation made empty, with its source's id, as one was made on
    the way to an item in its folder before that was refused."""
    from plone.app.multilingual.interfaces import ITranslationManager

    ITranslationManager(source).add_translation(language)
    translation = translate.translation_of(source, language)
    translation.machine_translation = {"id": translation.getId()}
    return translation


def test_the_setting_is_off_by_default(portal):
    assert api.portal.get_registry_record(TRANSLATED_IDS) == []
    contact = page(portal["en"], "contact", "Contact")
    translate.translate_item(contact, stub)
    assert path(translate.translation_of(contact, "fr")) == "fr/contact"


def test_an_item_whose_folder_has_no_translation_is_refused(portal):
    # Its folder is translated first, so the folder's translation is made, and
    # named, before anything goes into it. None is made on the way.
    folder = page(portal["en"], "who", "Who we are")
    staff = page(folder, "staff", "Our staff")
    with pytest.raises(translate.FolderNotTranslated, match="en/who"):
        translate.translate_item(staff, stub)
    assert translate.translation_of(folder, "fr") is None
    assert translate.translation_of(staff, "fr") is None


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


def test_a_folder_is_named_before_anything_goes_in_it(named):
    folder = page(named["en"], "who", "Who we are")
    staff = page(folder, "staff", "Our staff")
    translate.translate_item(folder, stub)
    translate.translate_item(staff, stub)
    assert path(translate.translation_of(folder, "fr")) == "fr/fr-who-we-are"
    assert (
        path(translate.translation_of(staff, "fr")) == "fr/fr-who-we-are/fr-our-staff"
    )


def test_a_folder_translation_never_written_holds_back_what_is_in_it(named):
    # One made empty, with its source's id, before this rule (a placeholder):
    # what goes in it waits until the folder itself is translated, so the
    # folder is renamed while it is still empty.
    folder = page(named["en"], "who", "Who we are")
    staff = page(folder, "staff", "Our staff")
    made_empty(folder, "fr")
    with pytest.raises(translate.FolderNotTranslated):
        translate.translate_item(staff, stub)
    assert translate.translation_of(staff, "fr") is None


def test_a_folder_translation_with_items_in_it_keeps_its_id(named):
    # Made empty before folders were translated first, and items put in it:
    # naming it now would move them all, in one transaction.
    folder = page(named["en"], "who", "Who we are")
    fr_folder = made_empty(folder, "fr")
    page(fr_folder, "fr-our-staff", "FR Our staff")
    translate.translate_item(folder, stub)
    fr = translate.translation_of(folder, "fr")
    assert fr.title == "FR Who we are"
    assert path(fr) == "fr/who"
    assert path(fr["fr-our-staff"]) == "fr/who/fr-our-staff"


def test_an_empty_folder_translation_is_named_from_its_title(named):
    folder = page(named["en"], "who", "Who we are")
    made_empty(folder, "fr")
    translate.translate_item(folder, stub)
    assert path(translate.translation_of(folder, "fr")) == "fr/fr-who-we-are"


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
    api.content.rename(made_empty(folder, "fr"), new_id="qui")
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
    translate.translate_item(templates, stub)
    translate.translate_item(footer, stub)
    assert path(translate.translation_of(footer, "fr")) == "fr/templates/footer"
