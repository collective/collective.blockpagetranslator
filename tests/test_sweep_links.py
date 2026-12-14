"""The sweep puts a translation's links right: one linking to an item that was
translated after it (a file before files were translated, an item moved into
the default language's folder) links to the item's translation, though its
source never changed. Only the links are written, and a page whose links are
right is left alone."""

from collective.blockpagetranslator import sweep
from collective.blockpagetranslator.uids import translation_uid
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.event import notify
from zope.interface import alsoProvides
from zope.lifecycleevent import ObjectModifiedEvent

import pytest
import transaction


def linking(uid: str) -> dict:
    """A card linking to `uid`, and text with a link to it."""
    return {
        "card": {
            "@type": "card",
            "title": "Read it",
            "href": [{"@id": f"../resolveuid/{uid}"}],
            "searchableText": '<div data-field="title">Read it</div>',
        },
        "text": {
            "@type": "slate",
            "value": [
                {
                    "type": "p",
                    "children": [
                        {
                            "type": "link",
                            "data": {"url": f"resolveuid/{uid}"},
                            "children": [{"text": "More"}],
                        },
                    ],
                }
            ],
            "searchableText": (
                '<div data-field="value" data-format="slate">'
                '<p data-slate="0"><a data-slate="1">More</a></p></div>'
            ),
        },
    }


def links(translation) -> list[str]:
    found = []
    for block in translation.blocks.values():
        if block.get("@type") == "card":
            found.append(block["href"][0]["@id"])
        if block.get("@type") == "slate":
            found.append(block["value"][0]["children"][0]["data"]["url"])
    return sorted(found)


@pytest.fixture
def site(multilingual_functional, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    return portal


def path(portal):
    return "/".join(portal.getPhysicalPath())


def sweep_once(portal):
    transaction.commit()
    sweep.batch(path(portal), seconds=30)
    transaction.begin()  # see what the sweep committed


@pytest.fixture
def written_before_its_link(site):
    """/en/about, translated while the file it links to was no source; the
    file then moved into /en and translated."""
    # No save translates them: the sweep does, as after an import.
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    file_ = api.content.create(site, "File", id="report.pdf", title="Report")
    uid = api.content.get_uuid(file_)
    about = api.content.create(site["en"], "Document", id="about", title="About")
    about.blocks = linking(uid)
    about.blocks_layout = {"items": list(about.blocks)}
    # An editor's save, or an import, records the page's links.
    notify(ObjectModifiedEvent(about))
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    sweep_once(site)
    fr_about = ITranslationManager(site["en"]["about"]).get_translation("fr")
    assert links(fr_about) == [f"../resolveuid/{uid}", f"resolveuid/{uid}"]
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    moved = api.content.move(site["report.pdf"], site["en"])
    moved.language = "en"
    moved.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    sweep_once(site)  # the file's translation
    return uid


def test_the_sweep_switches_a_link_to_an_item_translated_later(
    site, written_before_its_link
):
    uid = written_before_its_link
    fr_uid = translation_uid(uid, "fr")
    assert (
        ITranslationManager(site["en"]["report.pdf"]).get_translation("fr") is not None
    )
    sweep_once(site)
    fr_about = ITranslationManager(site["en"]["about"]).get_translation("fr")
    assert links(fr_about) == [f"../resolveuid/{fr_uid}", f"resolveuid/{fr_uid}"]


def test_then_the_page_is_left_alone(site, written_before_its_link):
    sweep_once(site)
    sweep_once(site)
    assert sweep.stale_pages(site) == []


def test_a_page_whose_links_were_right_is_not_written_again(site):
    """A page linking to a file that is a source: its link is the uid the
    file's translation will have, right before the file is translated."""
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    file_ = api.content.create(site["en"], "File", id="report.pdf", title="Report")
    about = api.content.create(site["en"], "Document", id="about", title="About")
    about.blocks = linking(api.content.get_uuid(file_))
    about.blocks_layout = {"items": list(about.blocks)}
    notify(ObjectModifiedEvent(about))
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    sweep_once(site)
    sweep_once(site)
    assert sweep.stale_pages(site) == []
