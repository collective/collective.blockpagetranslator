"""The record of a translation's own fields (behaviors.py) goes on every type
whose pages have blocks: a translation is of its source's type, and machine
translation writes the record into it."""

from collective.blockpagetranslator.settings import TRANSLATED_IDS
from plone import api
from plone.app.multilingual.interfaces import ILanguageIndependentFieldsManager
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.multilingual.interfaces import ITranslationManager
from plone.registry import field
from plone.registry import Record
from plone.registry.interfaces import IRegistry
from zope.component import getUtility


BEHAVIOR = "collective.blockpagetranslator.machine_translation"
BLOCKS = "volto.blocks"


def add_record_behavior(context) -> None:
    """On install (the profile's post handler) and as the 1000 → 1001 upgrade.
    A type added later with blocks needs the behavior too; machine translation
    refuses to write into one without it."""
    for fti in api.portal.get_tool("portal_types").listTypeInfo():
        behaviors = list(getattr(fti, "behaviors", ()) or ())
        if BLOCKS in behaviors and BEHAVIOR not in behaviors:
            # As the types control panel changes it, so the type's schema
            # is read again.
            fti.manage_changeProperties(behaviors=(*behaviors, BEHAVIOR))


def add_translated_ids_setting(context) -> None:
    """The 1001 → 1002 upgrade: the setting registry.xml adds on install,
    empty, so no language is renamed (settings.translated_ids). Added on its
    own: importing registry.xml again would empty the site's other settings."""
    registry = getUtility(IRegistry)
    if TRANSLATED_IDS in registry.records:
        return
    registry.records[TRANSLATED_IDS] = Record(
        field.List(
            title="Languages named from their translated titles",
            value_type=field.TextLine(),
        ),
        [],
    )


def copy_language_independent_fields(context) -> None:
    """The 1002 → 1003 upgrade: each translation takes its source's language
    independent fields (language_independent.py, and any a site marks), as one
    made since has them. A translation made before was given none of them.
    The source is the item in the site's default language."""
    default = api.portal.get_registry_record("plone.default_language")
    catalog = api.portal.get_tool("portal_catalog")
    for brain in catalog.unrestrictedSearchResults(Language=default):
        source = brain._unrestrictedGetObject()
        # The site root is in the default language too, and is no translation's
        # source.
        if not ITranslatable.providedBy(source) or source is api.portal.get():
            continue
        manager = ILanguageIndependentFieldsManager(source)
        translations = ITranslationManager(source).get_translations()
        for language, translation in translations.items():
            if language == default:
                continue
            if manager.copy_fields(translation):
                translation.reindexObject()
