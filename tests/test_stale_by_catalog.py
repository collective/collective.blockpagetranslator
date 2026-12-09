"""What is stale is found by search, not by building translations.

The catalog has what it takes: each page's translation group and modified
date. A source is stale in a machine language when its group has no member
in that language, or that machine translation is older than its source (its
source saved, or written by an import, since), or not in its source's
folder's translation (its source moved: a move keeps a page's date). Finding
them builds no translation: a sweep over a site where nothing changed costs a
catalog search. The home page, translated into each language's folder, is
checked as written: one page per site.
"""

from collective.blockpagetranslator import follow
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import transaction


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


@pytest.fixture
def site(multilingual_functional, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    for n in range(3):
        page = api.content.create(
            portal["en"], "Document", id=f"page-{n}", title=f"Page {n}"
        )
        page.blocks = {"a": card(f"Card {n}")}
        page.blocks_layout = {"items": ["a"]}
        page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()
    sweep.sweep("/".join(portal.getPhysicalPath()))
    transaction.begin()
    return portal


def stale(site) -> list[str]:
    transaction.begin()
    return [path.rsplit("/", 1)[1] for path, _ in sweep.stale_pages(site)]


def only_the_home_page(real):
    """`real`, refusing every page but the home page (the default language's
    folder, checked as written: one page per site)."""

    def check(page, language):
        if page.getId() != "en":
            raise AssertionError(f"{page.getId()} was built to find what is stale")
        return real(page, language)

    return check


def test_where_nothing_changed_nothing_is_built(site, monkeypatch):
    monkeypatch.setattr(translate, "plan", only_the_home_page(translate.plan))
    monkeypatch.setattr(follow, "out_of_date", only_the_home_page(follow.out_of_date))
    assert stale(site) == []


def test_a_source_saved_since_is_stale(site):
    page = site["en"]["page-1"]
    page.blocks = {"a": card("Changed")}
    page.notifyModified()
    page.reindexObject()
    transaction.commit()
    assert stale(site) == ["page-1"]


def test_a_source_moved_since_is_stale(site):
    with api.env.adopt_roles(["Manager"]):
        section = api.content.create(
            site["en"], "Document", id="section", title="Section"
        )
        section.blocks = {"a": card("Section")}
        section.blocks_layout = {"items": ["a"]}
        section.reindexObject()
    transaction.commit()
    sweep.sweep("/".join(site.getPhysicalPath()))
    transaction.begin()
    with api.env.adopt_roles(["Manager"]):
        api.content.move(source=site["en"]["page-2"], target=site["en"]["section"])
    transaction.commit()
    # Its new folder was changed by the move too (Plone dates a folder an
    # item moves into): written again, harmlessly.
    assert "page-2" in stale(site)


def test_a_language_added_makes_every_source_stale(site):
    api.portal.set_registry_record(
        "collective.blockpagetranslator.machine_languages", ["fr", "de"]
    )
    transaction.commit()
    # The home page (the English folder) is checked as written, as before:
    # here it has nothing to translate.
    assert sorted(stale(site)) == ["page-0", "page-1", "page-2"]


def test_a_person_s_translation_is_never_stale(site):
    api.portal.set_registry_record(
        "collective.blockpagetranslator.machine_languages", ["fr", "de"]
    )
    with api.env.adopt_roles(["Manager"]):
        for n in range(3):
            own = api.content.create(
                site["de"],
                "Document",
                id=f"seite-{n}",
                title=f"Seite {n}",
                language="de",
            )
            ITranslationManager(site["en"][f"page-{n}"]).register_translation("de", own)
    transaction.commit()
    page = site["en"]["page-0"]
    page.notifyModified()
    page.reindexObject()
    transaction.commit()
    # Still stale for French, its machine translation; never for German.
    assert stale(site) == ["page-0"]
    transaction.begin()
    assert "de" not in sweep.stale_languages(site, site["en"]["page-0"])
