"""The record of a translation's own fields (behaviors.py) goes on every type
machine translation translates: every type plone.app.multilingual can
translate, and every type with blocks. A translation is of its source's type,
and machine translation writes the record into it."""

from collective.blockpagetranslator import budget
from collective.blockpagetranslator import languages
from collective.blockpagetranslator.settings import SIMULTANEOUS_CALLS
from collective.blockpagetranslator.settings import TRANSLATED_IDS
from collective.blockpagetranslator.translate import GIVEN_UP_BY
from collections.abc import Callable
from plone import api
from plone.app.multilingual.interfaces import ILanguageIndependentFieldsManager
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.multilingual.interfaces import ITranslationManager
from plone.registry import field
from plone.registry import Record
from plone.registry.interfaces import IRegistry
from ZODB.POSException import ConflictError
from zope.component import getUtility

import transaction


BEHAVIOR = "collective.blockpagetranslator.machine_translation"
BLOCKS = "volto.blocks"
# plone.app.multilingual's behavior: a type with it can be translated, so
# machine translation translates it (translate.translated_type).
TRANSLATABLE = "plone.translatable"


def add_record_behavior(context) -> None:
    """On install (the profile's post handler), and as the 1000 → 1001,
    1005 → 1006 and 1006 → 1007 upgrades. A type made translatable or given
    blocks later needs the behavior too; machine translation refuses to write
    into one without it."""
    for fti in api.portal.get_tool("portal_types").listTypeInfo():
        behaviors = list(getattr(fti, "behaviors", ()) or ())
        wanted = BLOCKS in behaviors or TRANSLATABLE in behaviors
        if wanted and BEHAVIOR not in behaviors:
            # As the types control panel changes it, so the type's schema
            # is read again.
            fti.manage_changeProperties(behaviors=(*behaviors, BEHAVIOR))


def post_install(context) -> None:
    """The profile's post handler: the record behavior, and each language's
    folder in the language workflow (languages.py) in the state it had."""
    add_record_behavior(context)
    add_given_up_column(context)
    languages.use_language_workflow(context)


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


def add_budget_record(context) -> None:
    """The 1003 → 1004 upgrade: the monthly budget's record (budget.py),
    empty. Only it: importing the registry again would empty the site's
    translator and languages."""
    registry = getUtility(IRegistry)
    if budget.SETTING not in registry:
        registry.records[budget.SETTING] = Record(
            field.Int(title="Characters a month", required=False)
        )


def add_given_up_column(context) -> None:
    """The 1008 → 1009 upgrade, and on install: the catalog's column of who
    gave up translating each translation (translate.given_up_by), so the sweep
    tries again what another translator gave up. Empty on every brain until
    its object is next indexed, as nothing was given up before it."""
    catalog = api.portal.get_tool("portal_catalog")
    if GIVEN_UP_BY not in catalog.schema():
        catalog.addColumn(GIVEN_UP_BY)


def add_simultaneous_calls_record(context) -> None:
    """The 1007 → 1008 upgrade: at most 3 translator calls at once
    (page_translation). Only this record: importing the registry again would
    empty the site's translator and languages."""
    registry = getUtility(IRegistry)
    if SIMULTANEOUS_CALLS not in registry:
        registry.records[SIMULTANEOUS_CALLS] = Record(
            field.Int(title="Translator calls at once", required=False), 3
        )


# The 1002 → 1003 upgrade writes to every translation, on a site a sweep may be
# writing to: in transactions of this many sources, each retried this many
# times when a sweep's write conflicts with it.
BATCH = 50
ATTEMPTS = 5


def _copy_fields(portal, paths: list[str], default: str) -> None:
    for path in paths:
        source = portal.unrestrictedTraverse(path)
        # The site root is in the default language too, and is no translation's
        # source.
        if not ITranslatable.providedBy(source) or source is portal:
            continue
        manager = ILanguageIndependentFieldsManager(source)
        translations = ITranslationManager(source).get_translations()
        for language, translation in translations.items():
            if language == default:
                continue
            if manager.copy_fields(translation):
                translation.reindexObject()


def copy_language_independent_fields(
    context,
    batch_size: int = BATCH,
    commit: Callable[[], None] = transaction.commit,
    abort: Callable[[], None] = transaction.abort,
) -> None:
    """The 1002 → 1003 upgrade: each translation takes its source's language
    independent fields (language_independent.py, and any a site marks), as one
    made since has them. A translation made before was given none of them.
    The source is the item in the site's default language.

    It writes to every translation, and the site's sweep may be writing to them
    meanwhile (for hours, while it translates a new language): so it commits
    every `batch_size` sources, and a batch whose commit conflicts with a sweep
    is read again and done again, up to ATTEMPTS times, then the conflict
    stops it. It never waits for the sweep, so a release can always run it."""
    default = api.portal.get_registry_record("plone.default_language")
    portal = api.portal.get()
    catalog = api.portal.get_tool("portal_catalog")
    paths = [
        brain.getPath() for brain in catalog.unrestrictedSearchResults(Language=default)
    ]
    for start in range(0, len(paths), batch_size):
        batch = paths[start : start + batch_size]
        for attempt in range(1, ATTEMPTS + 1):
            try:
                _copy_fields(portal, batch, default)
                commit()
                break
            except ConflictError:
                abort()
                if attempt == ATTEMPTS:
                    raise


def translate_files(context) -> None:
    """The 1005 → 1006 upgrade: File and Image get the record behavior, so
    they are translated (add_record_behavior). The sweep finds them as it
    finds every translatable item (translate.sources): nothing to reindex."""
    add_record_behavior(context)


def translate_every_type(context) -> None:
    """The 1006 → 1007 upgrade: every translatable type gets the record
    behavior (add_record_behavior), so folders and links are translated as
    pages are, and each language has the same structure."""
    add_record_behavior(context)
