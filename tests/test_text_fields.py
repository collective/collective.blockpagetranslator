"""Every field of words is translated, not only the title and description.

A type's fields come from its schema and its behaviors. A plain text field
(`TextLine`, `Text`) holds words, and is translated as the title and
description are, with the same record: sent again when its source changes,
never written over once a person changed it. A field marked language
independent is plone.app.multilingual's: copied, the same in every language.

Some text fields aren't words: an event's repeat rule, its contact's email and
phone (fields.py marks them `INotWords`; a site marks its own the same way).
Those are never sent; the event's are marked language independent too, so
they're copied.
"""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.fields import INotWords
from DateTime import DateTime
from plone import api
from plone.app.event.dx.behaviors import IEventContact
from plone.app.event.dx.behaviors import IEventLocation
from plone.app.event.dx.behaviors import IEventRecurrence
from plone.app.multilingual.dx.interfaces import ILanguageIndependentField
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.namedfile.file import NamedBlobFile
from zope.interface import alsoProvides
from zope.interface import noLongerProvides

import pytest


RULE = "RRULE:FREQ=WEEKLY;COUNT=3"


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def portal(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


@pytest.fixture
def event(portal):
    item = api.content.create(
        portal["en"],
        "Event",
        id="open-day",
        title="Open day",
        start=DateTime("2027/01/10 10:00").asdatetime(),
        end=DateTime("2027/01/10 12:00").asdatetime(),
    )
    item.location = "Level 3, the front desk"
    item.contact_name = "The front desk"
    item.contact_email = "desk@example.org"
    item.contact_phone = "02 9000 0000"
    item.recurrence = RULE
    item.sync_uid = "open-day@example.org"
    item.reindexObject()
    return item


@pytest.fixture
def report(portal):
    item = api.content.create(
        portal["en"], "File", id="report.pdf", title="Annual report"
    )
    item.file = NamedBlobFile(b"%PDF-1.4", filename="report.pdf")
    item.rights = "Copyright the authors"
    item.reindexObject()
    return item


def fr(obj):
    return ITranslationManager(obj).get_translation("fr")


def test_an_event_s_location_and_contact_are_translated(event):
    translate.translate_item(event, stub)
    assert fr(event).location == "FR Level 3, the front desk"
    assert fr(event).contact_name == "FR The front desk"
    assert fr(event).title == "FR Open day"


def test_a_file_s_rights_are_translated(report):
    translate.translate_item(report, stub)
    assert fr(report).rights == "FR Copyright the authors"


def test_text_that_is_not_words_is_never_sent(event):
    sent = []

    def recording(htmls, source, target):
        sent.extend(htmls)
        return stub(htmls, source, target)

    translate.translate_item(event, recording)
    words = " ".join(sent)
    for value in (RULE, "desk@example.org", "02 9000 0000", "open-day@example.org"):
        assert value not in words


def test_an_event_s_settings_are_copied(event):
    translate.translate_item(event, stub)
    assert fr(event).recurrence == RULE
    assert fr(event).contact_email == "desk@example.org"
    assert fr(event).contact_phone == "02 9000 0000"


@pytest.mark.parametrize(
    "schema, name",
    [
        (IEventRecurrence, "recurrence"),
        (IEventContact, "contact_email"),
        (IEventContact, "contact_phone"),
        (IEventContact, "event_url"),
    ],
)
def test_an_event_s_settings_are_language_independent(schema, name):
    assert ILanguageIndependentField.providedBy(schema[name])
    assert INotWords.providedBy(schema[name])


def test_a_changed_field_is_sent_again(event):
    translate.translate_item(event, stub)
    assert translate.plan(event, "fr").texts == []
    event.location = "Level 4"
    keys = [key for key, _ in translate.plan(event, "fr").texts]
    assert keys == [f"{translate.PAGE_KEY}location"]
    translate.translate_item(event, stub)
    assert fr(event).location == "FR Level 4"


def test_a_field_a_person_changed_is_left_alone(event):
    translate.translate_item(event, stub)
    fr(event).location = "Niveau 3, l'accueil"
    event.location = "Level 4"
    translate.translate_item(event, stub)
    assert fr(event).location == "Niveau 3, l'accueil"


def test_a_field_a_site_marks_as_not_words_is_not_translated(event):
    field = IEventLocation["location"]
    alsoProvides(field, INotWords)
    try:
        translate.translate_item(event, stub)
        assert not fr(event).location
    finally:
        noLongerProvides(field, INotWords)


def test_a_translation_with_only_a_translated_field_is_machine_made(event):
    """made_by_hand: a recorded field of any name is machine translation's."""
    translate.translate_item(event, stub)
    translation = fr(event)
    record = dict(translation.machine_translation)
    for name in ("title", "description", "id"):
        record.pop(name, None)
    translation.machine_translation = record
    assert not translate.made_by_hand(translation)
