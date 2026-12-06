"""A translation follows its source: what changed without new words, where
the source moved to, and whether it still exists. A site's content can change
with no editor's save (an import), so the sweep finds each of these.

- **Without new words:** a block with no text added or removed, blocks
  reordered, a field the text doesn't hold (an image, a link, a template):
  the translation is out of date, and is written again.
- **Moved or renamed:** the translation moves into the translation of the
  source's folder; in a folder that keeps its contents' ids (ids.py) it takes
  the source's id.
- **Deleted:** a machine translation of a source that is gone is deleted. One
  a person has worked on is kept, and logged, for a person to decide; so is a
  folder that still holds anything.
"""

from collective.blockpagetranslator import follow
from collective.blockpagetranslator import translate
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import logging
import pytest
import translated


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


def card(title, href="/x"):
    return {
        "@type": "card",
        "title": title,
        "href": href,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


IMAGE = {"@type": "image", "url": "/pic"}


@pytest.fixture
def portal(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


def make(container, name, **blocks):
    page = api.content.create(container, "Document", id=name, title=name.title())
    page.blocks = blocks
    page.blocks_layout = {"items": list(blocks)}
    return page


@pytest.fixture
def page(portal):
    page = make(portal["en"], "report", a=card("First"), b=card("Second"))
    translate.translate_item(page, stub)
    return page


def fr(source):
    return translate.translation_of(source, "fr")


def path(obj) -> str:
    return "/".join(obj.getPhysicalPath()[2:])


def test_a_translation_just_written_is_up_to_date(page):
    assert not follow.out_of_date(page, "fr")


def test_a_block_with_no_words_added_is_written_into_the_translation(page):
    page.blocks = {**page.blocks, "img": IMAGE}
    page.blocks_layout = {"items": ["a", "img", "b"]}
    assert follow.out_of_date(page, "fr")
    translate.translate_item(page, stub)
    assert translated.layout(fr(page)) == ["a", "img", "b"]
    assert not follow.out_of_date(page, "fr")


def test_blocks_reordered_are_reordered_in_the_translation(page):
    page.blocks_layout = {"items": ["b", "a"]}
    assert follow.out_of_date(page, "fr")
    translate.translate_item(page, stub)
    assert translated.layout(fr(page)) == ["b", "a"]


def test_a_block_removed_goes_from_the_translation(page):
    page.blocks = {"a": page.blocks["a"]}
    page.blocks_layout = {"items": ["a"]}
    assert follow.out_of_date(page, "fr")
    translate.translate_item(page, stub)
    assert translated.layout(fr(page)) == ["a"]


def test_a_field_the_text_does_not_hold_follows(page):
    page.blocks = {**page.blocks, "a": card("First", href="/elsewhere")}
    assert follow.out_of_date(page, "fr")
    translate.translate_item(page, stub)
    assert translated.block(fr(page), "a")["href"] == "/elsewhere"
    assert translated.block(fr(page), "a")["title"] == "FR First"


def test_a_page_with_no_translation_is_out_of_date(portal):
    page = make(portal["en"], "new", a=card("New"))
    assert follow.out_of_date(page, "fr")


@pytest.fixture
def sections(portal):
    one = api.content.create(portal["en"], "Document", id="one", title="One")
    two = api.content.create(portal["en"], "Document", id="two", title="Two")
    for folder in (one, two):
        translate.translate_item(folder, stub)
    page = make(one, "page", a=card("Words"))
    translate.translate_item(page, stub)
    return one, two, page


def test_a_moved_source_s_translation_moves_into_its_new_folder_s(sections):
    one, two, page = sections
    assert path(fr(page)).startswith(path(fr(one)) + "/")
    moved = api.content.move(page, two)
    assert follow.out_of_date(moved, "fr")
    translate.translate_item(moved, stub)
    assert fr(moved).__parent__ == fr(two)
    assert not follow.out_of_date(moved, "fr")


def test_a_source_moved_where_the_folder_has_no_translation_yet(portal, sections):
    _, _, page = sections
    three = api.content.create(portal["en"], "Document", id="three", title="Three")
    moved = api.content.move(page, three)
    translate.translate_item(moved, stub)
    assert fr(moved).__parent__ == fr(three)


def test_in_a_folder_that_keeps_ids_a_renamed_source_s_translation_is_renamed(
    portal,
):
    templates = api.content.create(
        portal["en"], "Document", id="templates", title="Templates"
    )
    templates.machine_translation = {"keep_ids": True}
    footer = make(templates, "footer", a=card("Footer"))
    translate.translate_item(footer, stub)
    renamed = api.content.rename(footer, new_id="site-footer")
    assert follow.out_of_date(renamed, "fr")
    translate.translate_item(renamed, stub)
    assert path(fr(renamed)) == "fr/templates/site-footer"


def test_a_machine_translation_of_a_deleted_source_is_deleted(portal, page, caplog):
    where = path(fr(page))
    api.content.delete(page)
    caplog.set_level(logging.INFO, logger="collective.blockpagetranslator")
    report = follow.remove_orphans(portal)
    assert report == {"deleted": [where], "kept": []}
    assert where.split("/")[-1] not in portal["fr"]
    # Logged: a deletion is never silent.
    assert f"{where}: its source is gone; deleted" in caplog.text


def test_a_translation_a_person_worked_on_is_kept_and_logged(portal, page, caplog):
    t = fr(page)
    own_id = next(i for i, b in t.blocks.items() if b["@canonical"] == "a")
    t.blocks = {
        **t.blocks,
        own_id: {
            **t.blocks[own_id],
            "title": "Premier",
            "searchableText": '<div data-field="title">Premier</div>',
            "@translation": {**t.blocks[own_id]["@translation"], "by": "manual"},
        },
    }
    where = path(t)
    api.content.delete(page)
    caplog.set_level(logging.WARNING, logger="collective.blockpagetranslator")
    assert follow.remove_orphans(portal) == {"deleted": [], "kept": [where]}
    assert "report" in portal["fr"]
    assert where in caplog.text


def test_a_title_a_person_rewrote_keeps_it_too(portal, page):
    fr(page).title = "Rapport"
    where = path(fr(page))
    api.content.delete(page)
    assert follow.remove_orphans(portal)["kept"] == [where]


def test_a_folder_still_holding_something_is_kept(portal, sections):
    one, two, page = sections
    # A page of its own, not a translation: it holds it.
    api.content.create(fr(one), "Document", id="mine", title="Mine")
    where = path(fr(one))
    api.content.move(page, two)
    api.content.delete(one)
    report = follow.remove_orphans(portal)
    assert where in report["kept"]


def test_the_language_folders_and_a_source_s_translation_stay(portal, page):
    assert follow.remove_orphans(portal) == {"deleted": [], "kept": []}
    assert fr(page) is not None


def test_a_translation_with_a_block_a_person_added_is_not_rebuilt(page):
    # Rebuilt from its source, it would lose the block: a person's work.
    t = fr(page)
    t.blocks = {**t.blocks, "mine": card("Seulement en français")}
    t.blocks_layout = {"items": [*t.blocks_layout["items"], "mine"]}
    page.blocks_layout = {"items": ["b", "a"]}
    assert not follow.out_of_date(page, "fr")
    assert "mine" in fr(page).blocks


def test_a_page_in_a_folder_with_no_translation_stays_where_it_was_made(portal):
    # A folder of files is no translation source: plone.app.multilingual
    # makes its pages' translations in the nearest folder that has one.
    from plone.dexterity.utils import createContentInContainer

    # As an import makes it: the site's type rules would refuse it here.
    folder = createContentInContainer(
        portal["en"], "Folder", checkConstraints=False, id="files", title="Files"
    )
    page = make(folder, "inside", a=card("Inside"))
    translate.translate_item(page, stub)
    assert fr(page).__parent__ == portal["fr"]
    assert not follow.out_of_date(page, "fr")
    translate.translate_item(page, stub)
    assert translate.translation_of(folder, "fr") is None


def test_the_shared_folder_is_never_an_orphan(portal):
    # plone.app.multilingual's language independent folder in each language
    # folder: alone in its group, whatever blocks it carries.
    from plone.app.multilingual.interfaces import ILanguageIndependentFolder

    (shared,) = [
        obj
        for obj in portal["fr"].objectValues()
        if ILanguageIndependentFolder.providedBy(obj)
    ]
    shared.blocks = {"x": {**card("Copied"), "@canonical": "y"}}
    shared.blocks_layout = {"items": ["x"]}
    shared.reindexObject()
    assert follow.remove_orphans(portal) == {"deleted": [], "kept": []}
