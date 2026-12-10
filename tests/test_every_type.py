"""Every translatable item is translated, so each language has the same
structure.

What is translated isn't a list of types: any item in the default language's
folder that plone.app.multilingual can translate (ITranslatable) is a source,
whatever its type: a page, a file, an image, a folder, a link. A folder with no
blocks has its title and description translated, and its contents' translations
go in it, so /en/publications/videos/talk's French is in
/fr/publications/videos' translation, not one level up. A language
independent folder is shared by every language, and is no source.

A link's address isn't words: it is copied, and a link to an item in the
default language goes to that item's translation.
"""

from Acquisition import aq_base
from collective.blockpagetranslator import moving
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator.settings import TRANSLATED_IDS
from collective.blockpagetranslator.setuphandlers import BEHAVIOR
from collective.blockpagetranslator.setuphandlers import translate_every_type
from collective.blockpagetranslator.uids import translation_uid
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.dexterity.utils import createContentInContainer
from plone.namedfile.file import NamedBlobFile
from plone.uuid.interfaces import IUUID
from zope.interface import alsoProvides

import pytest


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def portal(multilingual, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    # The test site's types allow no Folder in a language folder: as on a site
    # whose folders came by import, which doesn't check what a type allows.
    return portal


@pytest.fixture
def publications(portal):
    return folder(portal["en"], "publications", "Publications")


@pytest.fixture
def videos(publications):
    return folder(publications, "videos", "Videos", "Our hearings, recorded")


@pytest.fixture
def talk(videos):
    return api.content.create(videos, "Document", id="talk", title="A talk")


@pytest.fixture
def report(videos):
    item = api.content.create(videos, "File", id="report.pdf", title="Annual report")
    item.file = NamedBlobFile(b"%PDF-1.4", filename="report.pdf")
    item.reindexObject()
    return item


def folder(container, name, title, description=""):
    """A Folder, wherever the test site's types allow it or not (as an import
    makes one: folders of files and images under pages and in the language
    folder)."""
    return createContentInContainer(
        container,
        "Folder",
        checkConstraints=False,
        id=name,
        title=title,
        description=description,
    )


def fr(obj):
    return ITranslationManager(obj).get_translation("fr")


def test_a_translation_is_made_where_the_site_s_types_would_refuse_it(portal, videos):
    """Its source is there (an import put it there), so its translation goes
    there too: a language folder that allows no Folder still gets one."""
    types = api.portal.get_tool("portal_types")
    assert "Folder" not in types["LRF"].allowed_content_types
    translate.translate_item(videos, stub)
    assert fr(videos).portal_type == "Folder"
    assert fr(videos).Language() == "fr"


def test_a_folder_is_a_source(videos):
    assert translate.is_source(videos)


def test_a_folder_s_title_and_description_are_translated(videos):
    translate.translate_item(videos, stub)
    assert fr(videos).title == "FR Videos"
    assert fr(videos).description == "FR Our hearings, recorded"
    assert fr(videos).portal_type == "Folder"


def test_a_page_in_a_folder_is_in_the_folder_s_translation(publications, videos, talk):
    translate.translate_item(talk, stub)
    assert fr(talk).aq_parent == fr(videos)
    assert fr(videos).aq_parent == fr(publications)


def test_a_file_in_a_folder_is_in_the_folder_s_translation(videos, report):
    translate.translate_item(report, stub)
    assert fr(report).aq_parent == fr(videos)
    assert fr(report).getId() == "report.pdf"


def test_a_page_placed_above_its_folder_is_moved_into_it(publications, videos, talk):
    """As translations made before folders were translated were placed."""
    translate.translate_item(talk, stub)
    api.content.move(fr(talk), fr(publications))
    assert fr(talk).aq_parent == fr(publications)
    talk.title = "A longer talk"
    translate.translate_item(talk, stub)
    assert fr(talk).aq_parent == fr(videos)


def test_the_sweep_finds_a_folder_with_no_translation(portal, videos):
    assert "/plone/en/publications/videos" in [
        path for path, _ in sweep.stale_pages(portal)
    ]


def test_the_sweep_finds_a_page_placed_above_its_folder(
    portal, publications, videos, talk
):
    translate.translate_item(videos, stub)
    translate.translate_item(talk, stub)
    api.content.move(fr(talk), fr(publications))
    assert "/plone/en/publications/videos/talk" in [
        path for path, _ in sweep.stale_pages(portal)
    ]


@pytest.fixture
def link_to(publications):
    def make(url, name="link"):
        return api.content.create(
            publications, "Link", id=name, title="The hearing", remoteUrl=url
        )

    return make


def test_a_link_is_translated(link_to):
    link = link_to("https://example.org/hearing")
    translate.translate_item(link, stub)
    assert fr(link).title == "FR The hearing"
    assert fr(link).remoteUrl == "https://example.org/hearing"


def test_a_link_s_address_is_not_sent(link_to):
    link = link_to("https://example.org/hearing")
    texts = " ".join(html for _, html in translate.plan(link, "fr").texts)
    assert "example.org" not in texts


def test_a_link_to_a_page_goes_to_its_translation(link_to, talk):
    link = link_to("${portal_url}/resolveuid/" + IUUID(talk))
    translate.translate_item(link, stub)
    assert fr(link).remoteUrl == (
        "${portal_url}/resolveuid/" + translation_uid(IUUID(talk), "fr")
    )


def test_a_link_s_new_address_reaches_its_translation(link_to):
    link = link_to("https://example.org/hearing")
    translate.translate_item(link, stub)
    link.remoteUrl = "https://example.org/hearing-2"
    link.setModificationDate(fr(link).modified() + 1)
    assert translate.mark_current(link, "fr")
    assert fr(link).remoteUrl == "https://example.org/hearing-2"


def test_an_address_a_person_put_on_a_translation_is_left_alone(link_to):
    link = link_to("https://example.org/hearing")
    translate.translate_item(link, stub)
    fr(link).remoteUrl = "https://example.org/audience"
    link.remoteUrl = "https://example.org/hearing-2"
    link.title = "The hearing, again"
    translate.translate_item(link, stub)
    assert fr(link).remoteUrl == "https://example.org/audience"


def test_every_translatable_type_has_the_record(portal):
    types = api.portal.get_tool("portal_types")
    for name in ("Folder", "Link", "Document", "File", "Image"):
        assert BEHAVIOR in types[name].behaviors, name


def test_the_upgrade_gives_a_translatable_type_the_record(portal, videos):
    fti = api.portal.get_tool("portal_types")["Folder"]
    fti.manage_changeProperties(
        behaviors=tuple(b for b in fti.behaviors if b != BEHAVIOR)
    )
    translate_every_type(None)
    assert BEHAVIOR in fti.behaviors
    translate.translate_item(videos, stub)
    assert fr(videos).title == "FR Videos"


def test_a_folder_is_named_from_its_translated_title_where_types_would_refuse_it(
    publications, videos
):
    """Renamed in a language folder that allows no Folder, as it was made
    there (a rename checks what the folder allows, as an add does)."""
    api.portal.set_registry_record(TRANSLATED_IDS, ["fr"])
    translate.translate_item(videos, stub)
    assert fr(videos).getId() == "fr-videos"
    assert fr(videos).aq_parent == fr(publications)


def test_a_folder_is_moved_where_types_would_refuse_it(portal, videos):
    """A page allows no Folder; a translation still goes where its source's
    translation belongs, and keeps its place among the folder's items."""
    page = api.content.create(portal["en"], "Document", id="page", title="Page")
    moved = moving.move(videos, page, "videos")
    assert moved.aq_parent == page
    assert aq_base(page["videos"]) is aq_base(moved)
    assert "/plone/en/page/videos" in [
        brain.getPath()
        for brain in api.portal.get_tool("portal_catalog").unrestrictedSearchResults(
            portal_type="Folder"
        )
    ]


def test_a_rename_keeps_the_item_s_place_in_its_folder(publications, videos):
    folder(publications, "last", "Last")
    assert publications.getObjectPosition("videos") == 0
    moving.move(videos, publications, "films")
    assert publications.getObjectPosition("films") == 0
