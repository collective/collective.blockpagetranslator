"""A file or an image in every machine language (pretagov/nswdesignsystem.docs#777).

A File or Image in the default language has a translation in each machine
language, as a page has: in its folder's translation, at its id, its title
and description machine-translated. It has no blocks, and no file of its
own: its file is its source's, the same stored file, marked language
independent, so replacing the source's file replaces it in every language.
The sweep finds one with no translation, or whose title or description
changed, as it finds a page.
"""

from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.namedfile.file import NamedBlobFile
from plone.namedfile.file import NamedBlobImage
from zope.interface import alsoProvides
from zope.lifecycleevent import modified

import pytest


GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def portal(multilingual, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


@pytest.fixture
def folder(portal):
    return api.content.create(
        portal["en"], "Document", id="publications", title="Publications"
    )


@pytest.fixture
def report(folder):
    item = api.content.create(
        folder,
        "File",
        id="report.pdf",
        title="Annual report",
        description="The year in review",
    )
    item.file = NamedBlobFile(
        b"%PDF-1.4 report", filename="report.pdf", contentType="application/pdf"
    )
    item.reindexObject()
    return item


@pytest.fixture
def photo(folder):
    item = api.content.create(
        folder, "Image", id="photo.gif", title="Our office", description="Level 3"
    )
    item.image = NamedBlobImage(GIF, filename="photo.gif")
    item.reindexObject()
    return item


def fr(obj):
    return ITranslationManager(obj).get_translation("fr")


def test_a_file_is_a_source(report):
    assert translate.is_source(report)


def test_an_image_is_a_source(photo):
    assert translate.is_source(photo)


def test_a_file_s_translation_is_in_its_folder_s_translation_at_its_id(report, folder):
    translate.translate_item(report, stub)
    assert fr(report).aq_parent == fr(folder)
    assert fr(report).getId() == "report.pdf"
    assert fr(report).Language() == "fr"


def test_a_file_s_title_and_description_are_translated(report):
    translate.translate_item(report, stub)
    assert fr(report).title == "FR Annual report"
    assert fr(report).description == "FR The year in review"


def test_a_file_s_translation_shares_its_file(report):
    translate.translate_item(report, stub)
    assert fr(report).file is report.file


def test_an_image_s_translation_shares_its_image(photo):
    translate.translate_item(photo, stub)
    assert fr(photo).image is photo.image
    assert fr(photo).title == "FR Our office"


def test_replacing_the_file_replaces_it_in_every_translation(report):
    translate.translate_item(report, stub)
    report.file = NamedBlobFile(
        b"%PDF-1.4 report 2", filename="report-2.pdf", contentType="application/pdf"
    )
    modified(report)
    assert fr(report).file is report.file


def test_a_translated_file_has_nothing_left_to_send(report):
    translate.translate_item(report, stub)
    assert translate.plan(report, "fr").texts == []


def test_a_changed_title_is_sent_again(report):
    translate.translate_item(report, stub)
    report.title = "Annual report 2026"
    assert [key for key, _ in translate.plan(report, "fr").texts] == ["@page/title"]


def test_the_sweep_finds_a_file_with_no_translation(portal, report):
    assert "/plone/en/publications/report.pdf" in [
        path for path, _ in sweep.stale_pages(portal)
    ]


def test_the_sweep_finds_an_image_with_no_translation(portal, photo):
    assert "/plone/en/publications/photo.gif" in [
        path for path, _ in sweep.stale_pages(portal)
    ]
