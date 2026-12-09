"""A language is shown when it is ready.

Each language's folder has its own workflow: translating (hidden from
visitors), published and private. A language added to the site starts
translating: plone.app.multilingual publishes a new language's folder only
when its workflow has a `publish` transition, and this one has none. The
sweep publishes a translating machine language once every source page has a
translation in it. A language an editor hid (private) stays hidden, and a
language people translate waits for an editor to show it.
"""

from AccessControl.SecurityManagement import getSecurityManager
from AccessControl.SecurityManagement import newSecurityManager
from AccessControl.SecurityManagement import setSecurityManager
from AccessControl.SpecialUsers import nobody
from collective.blockpagetranslator import languages
from collective.blockpagetranslator import sweep
from plone import api
from plone.app.multilingual.browser.setup import SetupMultilingualSite
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from Products.CMFCore.utils import _checkPermission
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
    for n in range(2):
        page = api.content.create(
            portal["en"], "Document", id=f"page-{n}", title=f"Page {n}"
        )
        page.blocks = {"a": card(f"Card {n}")}
        page.blocks_layout = {"items": ["a"]}
        page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()
    return portal


def add_language(portal, code: str, machine: bool) -> None:
    """As the language control panel adds one."""
    api.portal.set_registry_record(
        "plone.available_languages",
        [*api.portal.get_registry_record("plone.available_languages"), code],
    )
    SetupMultilingualSite().setupSite(portal)
    if machine:
        api.portal.set_registry_record(
            "collective.blockpagetranslator.machine_languages",
            [
                *api.portal.get_registry_record(
                    "collective.blockpagetranslator.machine_languages"
                ),
                code,
            ],
        )
    transaction.commit()


def state(portal, code: str) -> str:
    transaction.begin()
    return api.content.get_state(portal[code])


def visitors_see(portal, code: str) -> bool:
    """Whether a visitor who isn't signed in may view the language's folder."""
    previous = getSecurityManager()
    newSecurityManager(None, nobody)
    try:
        return bool(_checkPermission("View", portal[code]))
    finally:
        setSecurityManager(previous)


def test_the_languages_a_site_had_stay_shown(site):
    for code in ("en", "fr", "de"):
        assert state(site, code) == "published"
        assert visitors_see(site, code)


def test_a_language_added_starts_hidden_while_it_is_translated(site):
    add_language(site, "es", machine=True)
    assert state(site, "es") == "translating"
    assert not visitors_see(site, "es")
    # Not before every page is in it.
    assert languages.show_ready(site) == []
    assert state(site, "es") == "translating"


def test_the_sweep_shows_a_language_once_every_page_is_in_it(site):
    add_language(site, "es", machine=True)
    sweep.sweep("/".join(site.getPhysicalPath()))
    assert state(site, "es") == "published"
    assert visitors_see(site, "es")


def test_a_language_people_translate_waits_for_an_editor(site):
    add_language(site, "it", machine=False)
    sweep.sweep("/".join(site.getPhysicalPath()))
    assert state(site, "it") == "translating"


def test_a_language_an_editor_hid_stays_hidden(site):
    add_language(site, "es", machine=True)
    transaction.begin()
    api.content.transition(site["es"], transition="hide")
    transaction.commit()
    sweep.sweep("/".join(site.getPhysicalPath()))
    assert state(site, "es") == "private"
    assert not visitors_see(site, "es")


def test_a_language_set_back_to_translating_is_shown_again_when_ready(site):
    transaction.begin()
    api.content.transition(site["fr"], transition="retranslate")
    transaction.commit()
    assert not visitors_see(site, "fr")
    sweep.sweep("/".join(site.getPhysicalPath()))
    assert state(site, "fr") == "published"


def test_the_upgrade_keeps_each_language_s_state(site):
    """A site that had the translator before: its language folders follow
    the site's default workflow."""
    wftool = api.portal.get_tool("portal_workflow")
    wftool.setChainForPortalTypes(["LRF"], "(Default)")
    api.content.transition(site["de"], transition="retract")
    transaction.commit()
    languages.use_language_workflow(None)
    transaction.commit()
    assert state(site, "en") == "published"
    assert state(site, "fr") == "published"
    assert state(site, "de") == "private"
    assert visitors_see(site, "fr")
    assert not visitors_see(site, "de")
