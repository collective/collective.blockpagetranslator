"""A file's text is extracted once, whatever the number of its translations.

A File's translations share its stored file (test_files.py), and each is
catalogued: Plone's search-text indexer for a File runs the file through
portal_transforms (pdftotext, or Tika) every time any of them is indexed, so
a PDF in 9 languages was extracted 9 times, and again for each on every
reindex. The package's indexer passes the shared blob to portal_transforms as
the object to cache the text on: the items sharing a file read the text the
first of them extracted.
"""

from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.namedfile.file import NamedBlobFile
from Products.CMFCore.indexing import processQueue
from Products.PortalTransforms.interfaces import ITransform
from zope.interface import alsoProvides
from zope.interface import implementer

import pytest
import transaction


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@implementer(ITransform)
class CountingPdfToText:
    """A PDF's text, as pdftotext would give it, counting each extraction."""

    __name__ = "counting_pdf_to_text"
    inputs = ("application/pdf",)
    output = "text/plain"

    def __init__(self):
        self.extractions = 0

    def name(self):
        return self.__name__

    def convert(self, orig, data, **kwargs):
        self.extractions += 1
        data.setData(b"pdfwordaardvark pdfwordzebra")
        return data


@pytest.fixture
def portal(multilingual, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


@pytest.fixture
def folder(portal):
    """Translated first, as the sweep does (what is in a folder waits for its
    translation), and before the counting transform is registered: that one
    exists only in memory, so a savepoint while it is registered would leave
    it a ghost that can't be loaded again."""
    folder = api.content.create(
        portal["en"], "Document", id="publications", title="Publications"
    )
    translate.translate_item(folder, stub)
    return folder


@pytest.fixture
def extractor(folder):
    """The site's only way from a PDF to text: the counting one."""
    tool = api.portal.get_tool("portal_transforms")
    for name in ("pdf_to_text", "pdf_to_html"):
        if name in tool.objectIds():
            tool.unregisterTransform(name)
    counting = CountingPdfToText()
    tool.registerTransform(counting)
    return counting


@pytest.fixture
def report(folder, extractor):
    item = api.content.create(folder, "File", id="report.pdf", title="Annual report")
    item.file = NamedBlobFile(
        b"%PDF-1.4 report", filename="report.pdf", contentType="application/pdf"
    )
    uploaded(item)
    return item


def uploaded(item):
    """Indexed and saved, as an upload's transaction does."""
    item.reindexObject()
    processQueue()
    transaction.savepoint(optimistic=True)


def fr(obj):
    return ITranslationManager(obj).get_translation("fr")


def searchable_words(obj):
    catalog = api.portal.get_tool("portal_catalog")
    rid = catalog.getrid("/".join(obj.getPhysicalPath()))
    return catalog.getIndexDataForRID(rid)["SearchableText"]


def test_a_saved_file_and_its_translations_extract_its_text_once(report, extractor):
    before = extractor.extractions
    translate.translate_item(report, stub)
    for _ in range(3):
        report.reindexObject()
        fr(report).reindexObject()
        processQueue()
    assert extractor.extractions - before == 1


def test_a_translation_is_found_by_its_file_s_text(report):
    translate.translate_item(report, stub)
    fr(report).reindexObject()
    assert "pdfwordaardvark" in searchable_words(fr(report))


def test_a_translation_is_found_by_its_own_title(report):
    translate.translate_item(report, stub)
    fr(report).reindexObject()
    assert "fr" in searchable_words(fr(report))


def test_a_replaced_file_is_extracted_as_it_s_uploaded_and_once_for_its_translations(
    report, extractor
):
    translate.translate_item(report, stub)
    processQueue()
    before = extractor.extractions
    report.file = NamedBlobFile(
        b"%PDF-1.4 the new report",
        filename="report.pdf",
        contentType="application/pdf",
    )
    uploaded(report)
    translate.translate_item(report, stub)
    for _ in range(3):
        report.reindexObject()
        fr(report).reindexObject()
        processQueue()
    assert fr(report).file is report.file
    assert extractor.extractions - before == 2


@pytest.fixture
def reads(monkeypatch):
    """Each time a stored file's bytes are read into memory."""
    real = NamedBlobFile._getData
    counted = []

    def counting(self):
        counted.append(self.filename)
        return real(self)

    monkeypatch.setattr(NamedBlobFile, "data", property(counting))
    return counted


def test_a_file_whose_text_is_cached_is_not_read_again(report, extractor, reads):
    translate.translate_item(report, stub)
    processQueue()
    reads.clear()
    for _ in range(3):
        report.reindexObject()
        fr(report).reindexObject()
        processQueue()
    assert reads == []
