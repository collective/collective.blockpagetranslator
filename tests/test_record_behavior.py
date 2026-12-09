"""The record of a translation's own fields (behaviors.py) is on every type
with blocks, so a translation can hold it; one that can't is refused loudly."""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.setuphandlers import BEHAVIOR
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


def test_every_type_with_blocks_has_the_record(multilingual):
    types = api.portal.get_tool("portal_types")
    with_blocks = [
        fti.getId()
        for fti in types.listTypeInfo()
        if "volto.blocks" in (getattr(fti, "behaviors", ()) or ())
    ]
    assert "Document" in with_blocks
    for name in with_blocks:
        assert BEHAVIOR in types[name].behaviors, name


def test_the_record_is_a_hidden_field_of_the_translation(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    en = api.content.create(portal["en"], "Document", id="about", title="About")
    translate.translate_item(en, stub)
    fr = translate.translation_of(en, "fr")
    assert fr.title == "FR About"
    assert set(fr.machine_translation) == {"title", "source_uid", "id", "related_items"}
    assert set(fr.machine_translation["title"]) == {"source", "written"}
    assert fr.machine_translation["source_uid"] == en.UID()


def test_a_type_without_the_record_is_refused(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    fti = api.portal.get_tool("portal_types")["Document"]
    # As the types control panel changes it, so the type's schema is read again.
    fti.manage_changeProperties(
        behaviors=tuple(b for b in fti.behaviors if b != BEHAVIOR)
    )
    en = api.content.create(portal["en"], "Document", id="about", title="About")
    with pytest.raises(LookupError, match="no machine translation record"):
        translate.translate_item(en, stub)
