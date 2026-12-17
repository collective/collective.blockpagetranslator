"""A folder can ask for its contents' translations to keep their ids: its
record says `keep_ids` (behaviors.py). A site that finds items by path (a
frontend that names its templates /<lang>/templates/footer) sets it on that
folder, so each language's copy is at the same path in its own folder."""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.behaviors import IMachineTranslation
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides
from zope.schema.interfaces import ValidationError

import pytest


def stub(htmls, source, target):
    return [html.replace('">', f'">{target.upper()} ', 1) for html in htmls]


@pytest.fixture
def portal(multilingual):
    portal = multilingual["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    return portal


@pytest.fixture
def templates(portal):
    folder = api.content.create(
        portal["en"], "Document", id="templates", title="Page templates"
    )
    folder.machine_translation = {"keep_ids": True}
    return folder


def path(obj) -> str:
    return "/".join(obj.getPhysicalPath()[2:])


def test_the_record_holds_the_setting():
    IMachineTranslation["machine_translation"].validate({
        "keep_ids": True,
        "title": {"source": "a", "written": "b"},
    })
    with pytest.raises(ValidationError):
        IMachineTranslation["machine_translation"].validate({"keep_ids": "yes"})


def test_a_machine_translation_is_made_in_its_folder_s_translation(templates):
    footer = api.content.create(templates, "Document", id="footer", title="Footer")
    # The folder first: what is in it waits for its translation, which keeps
    # its id too.
    translate.translate_item(templates, stub)
    translate.translate_item(footer, stub)
    fr = translate.translation_of(footer, "fr")
    assert path(fr) == "fr/templates/footer"
    assert translate.translation_of(templates, "fr") == fr.__parent__


def test_a_translation_a_person_makes_takes_the_source_s_id(portal, templates):
    # Volto's Translate names the page from its translated title.
    footer = api.content.create(templates, "Document", id="footer", title="Footer")
    fr_templates = ITranslationManager(templates).add_translation("fr")
    assert path(fr_templates) == "fr/templates"
    fr = api.content.create(
        fr_templates, "Document", id="pied-de-page", title="Pied de page"
    )
    ITranslationManager(footer).register_translation("fr", fr)
    assert path(translate.translation_of(footer, "fr")) == "fr/templates/footer"


def test_a_translation_outside_its_folder_s_translation_is_refused(portal, templates):
    footer = api.content.create(templates, "Document", id="footer", title="Footer")
    fr = api.content.create(portal["fr"], "Document", id="footer", title="Pied")
    with pytest.raises(ValueError, match=r"translate \S*en/templates first"):
        ITranslationManager(footer).register_translation("fr", fr)


def test_a_taken_id_is_refused(portal, templates):
    footer = api.content.create(templates, "Document", id="footer", title="Footer")
    fr_templates = ITranslationManager(templates).add_translation("fr")
    api.content.create(fr_templates, "Document", id="footer", title="Other")
    with pytest.raises(ValueError, match="fr/templates/footer is taken"):
        translate.translate_item(footer, stub)


def test_other_translations_keep_the_id_they_are_given(portal):
    about = api.content.create(portal["en"], "Document", id="about", title="About")
    fr = api.content.create(portal["fr"], "Document", id="a-propos", title="À propos")
    ITranslationManager(about).register_translation("fr", fr)
    assert path(translate.translation_of(about, "fr")) == "fr/a-propos"
