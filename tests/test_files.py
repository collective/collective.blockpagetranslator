"""A file or an image in every machine language.

A File or Image in the default language has a translation in each machine
language, as a page has: in its folder's translation, at its id, its title
and description machine-translated. It has no blocks, and no file of its
own: its file is its source's, the same stored file. Replacing the source's
file replaces it in its translations when they are next written or dated
current (by the sweep, or the save's own translation), as a page's words
reach its translations. A file a person put on a translation is theirs, and
left alone, as a title a person wrote is.

Not plone.app.multilingual's language independent fields: those are kept the
same from any translation to every other, so a file put on a translation
would replace its source's.

The sweep finds one with no translation, or whose title or description
changed, as it finds a page.
"""

from collective.blockpagetranslator import follow
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator.settings import TRANSLATED_IDS
from collective.blockpagetranslator.setuphandlers import BEHAVIOR
from collective.blockpagetranslator.setuphandlers import translate_files
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.namedfile.file import NamedBlobFile
from plone.namedfile.file import NamedBlobImage
from zope.interface import alsoProvides

import pytest
import sys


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
    # Translated first: what is in a folder waits for its translation.
    folder = api.content.create(
        portal["en"], "Document", id="publications", title="Publications"
    )
    translate.translate_item(folder, stub)
    return folder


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


def test_a_file_keeps_its_id_where_translations_are_named_from_their_titles(
    report, folder
):
    """Its id is its file's name (report.pdf): a translation named from its
    translated title would lose the extension visitors download it by."""
    api.portal.set_registry_record(TRANSLATED_IDS, ["fr"])
    translate.translate_item(report, stub)
    assert fr(report).getId() == "report.pdf"
    assert fr(report).title == "FR Annual report"


def test_an_image_keeps_its_id_where_translations_are_named_from_their_titles(
    photo,
):
    api.portal.set_registry_record(TRANSLATED_IDS, ["fr"])
    translate.translate_item(photo, stub)
    assert fr(photo).getId() == "photo.gif"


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


def pdf(data=b"%PDF-1.4 report 2", name="report-2.pdf"):
    return NamedBlobFile(data, filename=name, contentType="application/pdf")


def test_replacing_the_file_replaces_it_in_every_translation(report):
    translate.translate_item(report, stub)
    report.file = pdf()
    translate.translate_item(report, stub)
    assert fr(report).file is report.file


def test_a_replaced_file_reaches_a_translation_dated_current(report):
    # Nothing to translate: the save's translation only dates it current.
    translate.translate_item(report, stub)
    report.file = pdf()
    report.setModificationDate(fr(report).modified() + 1)
    assert translate.mark_current(report, "fr")
    assert fr(report).file is report.file


def test_a_file_a_person_put_on_a_translation_is_left_alone(report):
    translate.translate_item(report, stub)
    theirs = pdf(b"%PDF-1.4 rapport", "rapport.pdf")
    fr(report).file = theirs
    report.file = pdf()
    translate.translate_item(report, stub)
    assert fr(report).file is theirs
    assert report.file.filename == "report-2.pdf"


@pytest.fixture
def unread(monkeypatch):
    """Machine translation never reads a stored file's bytes: a PDF can be
    large, and kept in remote storage, and the sweep looks at every file in
    every language. (Indexing a file's text for search reads it, as for any
    file a site holds; that's the catalog's, not this package's.)"""
    real = NamedBlobFile._getData

    def refuse(self):
        caller = sys._getframe(1).f_code.co_filename
        if "collective/blockpagetranslator" in caller:
            raise AssertionError(f"{self.filename}'s bytes were read")
        return real(self)

    monkeypatch.setattr(NamedBlobFile, "data", property(refuse))
    monkeypatch.setattr(NamedBlobFile, "_data", property(refuse))


def test_sharing_a_file_never_reads_it(report, unread):
    translate.translate_item(report, stub)
    report.file = pdf()
    translate.translate_item(report, stub)
    assert fr(report).file is report.file


def test_dating_a_file_current_never_reads_it(report, unread):
    translate.translate_item(report, stub)
    report.file = pdf()
    report.setModificationDate(fr(report).modified() + 1)
    assert translate.mark_current(report, "fr")
    assert fr(report).file is report.file


def test_a_person_s_file_is_told_apart_without_reading_it(report, unread):
    translate.translate_item(report, stub)
    theirs = pdf(b"%PDF-1.4 rapport", "rapport.pdf")
    fr(report).file = theirs
    report.file = pdf()
    translate.translate_item(report, stub)
    assert fr(report).file is theirs


def test_a_page_s_rich_text_is_not_shared(portal, folder):
    from plone.app.textfield.value import RichTextValue

    page = api.content.create(folder, "Document", id="about", title="About")
    page.text = RichTextValue("<p>Words</p>", "text/html", "text/x-html-safe")
    translate.translate_item(page, stub)
    assert getattr(fr(page), "text", None) is not page.text


def test_a_translated_file_has_nothing_left_to_send(report):
    translate.translate_item(report, stub)
    assert translate.plan(report, "fr").texts == []


@pytest.fixture
def folder_with_words(folder):
    """A page whose blocks have words: an item in it has none, though
    acquisition would hand it the page's."""
    folder.blocks = {
        "b": {
            "@type": "card",
            "title": "Words",
            "searchableText": '<div data-field="title">Words</div>',
        }
    }
    folder.blocks_layout = {"items": ["b"]}
    return folder


def test_a_file_sends_only_its_own_words(folder_with_words, report):
    assert [key for key, _ in translate.plan(report, "fr").texts] == [
        "@page/title",
        "@page/description",
    ]


def test_an_image_sends_only_its_own_words(folder_with_words, photo):
    assert [key for key, _ in translate.plan(photo, "fr").texts] == [
        "@page/title",
        "@page/description",
    ]


def test_a_file_in_a_translated_page_has_nothing_left_to_send(
    folder_with_words, report
):
    translate.translate_item(folder_with_words, stub)
    translate.translate_item(report, stub)
    assert translate.plan(report, "fr").texts == []


def test_a_file_in_a_page_whose_words_changed_has_nothing_to_send(
    folder_with_words, report
):
    # Its page's words are its page's to send, not each item's in it.
    translate.translate_item(folder_with_words, stub)
    translate.translate_item(report, stub)
    folder_with_words.blocks["b"]["searchableText"] = (
        '<div data-field="title">New</div>'
    )
    assert translate.plan(report, "fr").texts == []
    assert not follow.out_of_date(report, "fr")


def test_a_page_whose_blocks_were_never_set_has_none_of_its_folder_s(
    folder_with_words,
):
    # Its type has blocks, so Dexterity answers with the field's default
    # before acquisition can hand it its folder's.
    page = api.content.create(folder_with_words, "Document", id="new", title="New")
    page.__dict__.pop("blocks", None)
    page.__dict__.pop("blocks_layout", None)
    assert "blocks" not in page.__dict__
    assert translate.own_blocks(page) == {}
    assert [key for key, _ in translate.plan(page, "fr").texts] == ["@page/title"]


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


def test_file_and_image_have_the_record(portal):
    types = api.portal.get_tool("portal_types")
    assert BEHAVIOR in types["File"].behaviors
    assert BEHAVIOR in types["Image"].behaviors


def test_the_upgrade_lets_a_file_made_before_be_translated(portal, folder):
    """The sweep finds every translatable item, files among them, with no
    reindex; the upgrade gives the type the record its translation needs."""
    fti = api.portal.get_tool("portal_types")["File"]
    fti.manage_changeProperties(
        behaviors=tuple(b for b in fti.behaviors if b != BEHAVIOR)
    )
    item = api.content.create(folder, "File", id="old.pdf", title="Old report")
    item.file = pdf(name="old.pdf")
    item.reindexObject()
    translate_files(None)
    assert "/plone/en/publications/old.pdf" in [
        path for path, _ in sweep.stale_pages(portal)
    ]
    translate.translate_item(item, stub)
    assert fr(item).title == "FR Old report"
