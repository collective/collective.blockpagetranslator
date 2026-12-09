"""A page's settings are the same in every language, and only its words are
translated.

plone.app.multilingual makes a translation as a new item of the same type and
copies to it only the fields marked language independent; it marks an event's
start and end and nothing else. So a translation was made with none of its
source's settings: no publishing dates (a translation sorted as 1969), shown in
the navigation when its source is excluded, and no subjects, table of contents,
lead image or authors. Those fields are marked language independent here
(language_independent.py): copied when a translation is made, and kept the same
in every language afterwards. Translations made before keep what they have
until the upgrade step copies them across."""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.language_independent import FIELDS
from collective.blockpagetranslator.setuphandlers import (
    copy_language_independent_fields,
)
from DateTime import DateTime
from plone import api
from plone.app.dexterity.behaviors.metadata import IBasic
from plone.app.dexterity.behaviors.metadata import IPublication
from plone.app.multilingual.dx.interfaces import ILanguageIndependentField
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides
from zope.lifecycleevent import modified

import pytest


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def portal(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


def settings(obj):
    # The dates as Plone reads and its edit form shows them (IPublication): the
    # copy goes through the same adapter, which keeps a date's clock time in
    # the server's zone.
    return {
        "effective": IPublication(obj).effective,
        "expires": IPublication(obj).expires,
        "exclude_from_nav": obj.exclude_from_nav,
        "subjects": obj.subject,
        "table_of_contents": obj.table_of_contents,
        "creators": obj.creators,
    }


def a_page(portal):
    page = api.content.create(portal["en"], "Document", id="report", title="A report")
    page.effective_date = DateTime("2025-03-07 10:00")
    page.expiration_date = DateTime("2027-03-07 10:00")
    page.exclude_from_nav = True
    page.subject = ("evidence", "custody")
    page.table_of_contents = True
    page.creators = ("an-editor",)
    page.reindexObject()
    return page


def test_settings_are_marked_and_words_are_not():
    names = {name for _schema, name in FIELDS}
    assert names >= {
        "effective",
        "expires",
        "exclude_from_nav",
        "subjects",
        "table_of_contents",
        "image",
        "nextPreviousEnabled",
        "versioning_enabled",
        "creators",
        "contributors",
    }
    for schema, name in FIELDS:
        assert ILanguageIndependentField.providedBy(schema[name]), name
    for name in ("title", "description"):
        assert not ILanguageIndependentField.providedBy(IBasic[name]), name


def test_a_new_translation_has_its_source_settings(portal):
    page = a_page(portal)
    translate.translate_item(page, stub)
    french = translate.translation_of(page, "fr")
    assert settings(french) == settings(page)
    assert french.title == "FR A report"


def test_a_change_to_a_setting_reaches_every_language(portal):
    page = a_page(portal)
    translate.translate_item(page, stub)
    french = translate.translation_of(page, "fr")
    page.exclude_from_nav = False
    page.subject = ("evidence",)
    modified(page)
    assert french.exclude_from_nav is False
    assert french.subject == ("evidence",)


def test_the_upgrade_gives_existing_translations_their_source_settings(portal):
    page = a_page(portal)
    translate.translate_item(page, stub)
    french = translate.translation_of(page, "fr")
    # A translation made before the fields were marked: none of the settings.
    french.effective_date = None
    french.expiration_date = None
    french.exclude_from_nav = False
    french.subject = ()
    french.table_of_contents = False
    french.creators = ()
    copy_language_independent_fields(portal)
    assert settings(french) == settings(page)
    # Its words are its own.
    assert french.title == "FR A report"
