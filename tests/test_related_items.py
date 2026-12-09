"""A translation's related items are the related pages in its language.

A related item is a relation to a page, and plone.app.multilingual copies
none to a translation, so a translation had no related items, or a person
pointed them at the source language's pages. Machine translation writes them
as it switches links (#688): each related page's translation into the
translation's language where it has one, else the page itself. A page
translated after the page that relates to it: when its translation is
registered, the translations relating to its source are switched to it. A
translation whose related items a person chose keeps them."""

from collective.blockpagetranslator import translate
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from z3c.relationfield import RelationValue
from z3c.relationfield.event import updateRelations
from zope.component import getUtility
from zope.interface import alsoProvides
from zope.intid.interfaces import IIntIds

import pytest


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def portal(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


def page(portal, item_id, title):
    return api.content.create(portal["en"], "Document", id=item_id, title=title)


def relate(obj, *targets):
    intids = getUtility(IIntIds)
    obj.relatedItems = [RelationValue(intids.getId(t)) for t in targets]
    updateRelations(obj, None)


def related(obj) -> list[str]:
    return ["/".join(r.to_object.getPhysicalPath()[2:]) for r in obj.relatedItems or []]


def test_a_related_page_already_translated_is_its_translation(portal):
    report = page(portal, "report", "A report")
    response = page(portal, "response", "The response")
    relate(report, response)
    translate.translate_item(response, stub)
    translate.translate_item(report, stub)
    assert related(translate.translation_of(report, "fr")) == ["fr/response"]


def test_a_related_page_translated_later_is_switched_to_its_translation(portal):
    report = page(portal, "report", "A report")
    response = page(portal, "response", "The response")
    relate(report, response)
    translate.translate_item(report, stub)
    # Not translated yet: the page itself, until it is.
    assert related(translate.translation_of(report, "fr")) == ["en/response"]
    translate.translate_item(response, stub)
    assert related(translate.translation_of(report, "fr")) == ["fr/response"]


def test_an_item_with_no_translation_is_kept(portal):
    report = page(portal, "report", "A report")
    pdf = api.content.create(portal["en"], "File", id="the-pdf", title="The PDF")
    relate(report, pdf)
    translate.translate_item(report, stub)
    assert related(translate.translation_of(report, "fr")) == ["en/the-pdf"]


def test_a_change_to_the_source_s_related_items_follows(portal):
    report = page(portal, "report", "A report")
    response = page(portal, "response", "The response")
    other = page(portal, "other", "Another page")
    relate(report, response)
    translate.translate_item(report, stub)
    relate(report, other)
    report.title = "A report, revised"
    translate.translate_item(report, stub)
    assert related(translate.translation_of(report, "fr")) == ["en/other"]


def test_related_items_a_person_chose_are_theirs(portal):
    report = page(portal, "report", "A report")
    response = page(portal, "response", "The response")
    other = page(portal, "other", "Another page")
    relate(report, response)
    translate.translate_item(report, stub)
    french = translate.translation_of(report, "fr")
    relate(french, other)
    report.title = "A report, revised"
    translate.translate_item(report, stub)
    translate.translate_item(response, stub)
    assert related(translate.translation_of(report, "fr")) == ["en/other"]
