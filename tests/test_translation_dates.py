"""A translation's publishing dates (`effective`, `expires`).

plone.app.multilingual's add_translation copies only language-independent
fields, and the workflow transition that gives a translation its source's
state sets no date (only plone.restapi's @workflow does), so a translation
was published with none: Plone then reports it as its FLOOR_DATE, 31 December
1969. A translation starts with its source's dates instead, and after that
they are its own: a later change to the source's isn't copied.
"""

from collective.blockpagetranslator import translate
from DateTime import DateTime
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest


PUBLISHED = DateTime("2025-11-27T17:56:00+00:00")
EXPIRES = DateTime("2030-06-30T00:00:00+00:00")


def same(htmls, source, target):
    return list(htmls)


@pytest.fixture
def page(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return api.content.create(portal["en"], "Document", id="report", title="Report")


def fr(en):
    return ITranslationManager(en).get_translation("fr")


def catalogued(obj):
    (brain,) = api.content.find(UID=api.content.get_uuid(obj))
    return brain


def test_a_new_translation_starts_with_its_source_s_dates(page):
    page.setEffectiveDate(PUBLISHED)
    page.setExpirationDate(EXPIRES)
    translate.translate_item(page, same)
    t = fr(page)
    assert t.effective_date == PUBLISHED
    assert t.expiration_date == EXPIRES


def test_the_catalog_has_them(page):
    page.setEffectiveDate(PUBLISHED)
    translate.translate_item(page, same)
    assert catalogued(fr(page)).effective == PUBLISHED


def test_a_published_source_s_translation_is_published_with_its_date(page):
    page.setEffectiveDate(PUBLISHED)
    api.content.transition(page, to_state="published")
    translate.translate_item(page, same)
    t = fr(page)
    assert api.content.get_state(t) == "published"
    assert t.effective_date == PUBLISHED


def test_an_undated_source_s_translation_is_undated(page):
    translate.translate_item(page, same)
    t = fr(page)
    assert t.effective_date is None
    assert t.expiration_date is None


def test_after_that_its_dates_are_its_own(page):
    page.setEffectiveDate(PUBLISHED)
    translate.translate_item(page, same)
    page.setEffectiveDate(DateTime("2026-01-15T09:00:00+00:00"))
    page.title = "Report, revised"
    translate.translate_item(page, same)
    assert fr(page).effective_date == PUBLISHED
