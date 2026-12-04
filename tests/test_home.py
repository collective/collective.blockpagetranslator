"""The home page: with plone.app.multilingual, the default language's folder
(/en) holds the home page's blocks, and its translations are the other
language folders, which plone.app.multilingual made, not this package."""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.translate import is_source
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import translated


class Fake:
    """Puts "<LANG> " before each field's text."""

    def __call__(self, htmls, source, target):
        return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def home(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    en = portal["en"]
    en.blocks = {
        "hero": {
            "@type": "hero",
            "title": "Welcome",
            "searchableText": '<div data-field="title">Welcome</div>',
        }
    }
    en.blocks_layout = {"items": ["hero"]}
    return portal


def test_the_default_language_s_folder_is_a_source_and_the_others_are_not(home):
    assert is_source(home["en"])
    assert not is_source(home["fr"])


def test_the_home_page_s_blocks_reach_the_other_language_s_folder(home):
    reports = translate.translate_item(home["en"], Fake())
    assert reports["fr"]["translated"] == ["hero"]
    assert translated.block(home["fr"], "hero")["title"] == "FR Welcome"
    assert translated.layout(home["fr"]) == ["hero"]


def test_a_language_folder_keeps_its_language_s_name(home):
    home["en"].description = "The home page"
    translate.translate_item(home["en"], Fake())
    assert translated.block(home["fr"], "hero")["title"] == "FR Welcome"
    assert home["fr"].title == "Français"
    assert home["fr"].description == ""


def test_a_language_folder_s_block_a_person_rewrote_is_left_alone(home):
    translate.translate_item(home["en"], Fake())
    fr = home["fr"]
    own_id = next(iter(fr.blocks))
    fr.blocks = {
        own_id: {
            **fr.blocks[own_id],
            "title": "Bienvenue",
            "@translation": {**fr.blocks[own_id]["@translation"], "by": "manual"},
        }
    }
    home["en"].blocks = {
        "hero": {
            "@type": "hero",
            "title": "Welcome, changed",
            "searchableText": '<div data-field="title">Welcome, changed</div>',
        }
    }
    translate.translate_item(home["en"], Fake())
    assert translated.block(home["fr"], "hero")["title"] == "Bienvenue"


def test_the_sweep_finds_the_home_page_when_it_is_stale(home, monkeypatch):
    # An import changes it without a save: the sweep is what translates it.
    from collective.blockpagetranslator import sweep

    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    stale = [path for path, _ in sweep.stale_pages(home)]
    assert "/".join(home["en"].getPhysicalPath()) in stale
    translate.translate_item(home["en"], Fake())
    stale = [path for path, _ in sweep.stale_pages(home)]
    assert "/".join(home["en"].getPhysicalPath()) not in stale
