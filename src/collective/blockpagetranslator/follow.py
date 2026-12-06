"""A translation follows its source, whatever changed it: an import changes a
site's content without an editor's save, so the sweep finds each of these.

- `out_of_date`: the translation isn't what writing it now would make (a
  block with no words added, removed or moved, a field the text doesn't hold,
  a template), or isn't where it belongs (its source moved, or was renamed in
  a folder that keeps ids). translate.apply writes it, and moves it. One
  holding a block a person added is written only for new words, as before:
  rebuilt from its source, it would lose the block.
- `remove_orphans`: a machine translation whose source is gone is deleted,
  and logged.
  One a person has worked on (a block or a page field that is a person's) is
  kept and logged, for a person to decide; so is a folder that still holds
  anything. An item that was never a translation is not one of these.
"""

from Acquisition import aq_base
from collective.blockpagetranslator import translate
from collective.blockpagetranslator.settings import machine_languages
from plone import api
from plone.app.multilingual.interfaces import ILanguageIndependentFolder
from plone.app.multilingual.interfaces import ILanguageRootFolder
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.multilingual.interfaces import ITranslationManager

import logging


logger = logging.getLogger("collective.blockpagetranslator")


def out_of_date(source, language: str) -> bool:
    """Whether `source`'s translation into `language` is missing, misplaced,
    or not what writing it now would make (translate.built)."""
    translation = translate._translation(source, language, create=False)
    if translation is None:
        return True
    if translate.misplaced(source, translation, language):
        return True
    if _has_blocks_of_its_own(translation):
        # Rebuilt from its source, it would lose them: only new words, as
        # translate.plan finds them, write it.
        return False
    blocks, layout = translate.built(source, translation, language)
    return blocks != (getattr(translation, "blocks", None) or {}) or layout != (
        getattr(translation, "blocks_layout", None)
    )


def _has_blocks_of_its_own(translation) -> bool:
    """A block a person added to the translation: one copied from no
    source block."""
    return any(
        isinstance(block, dict) and not block.get("@canonical")
        for _, block in translate._all_blocks(
            getattr(translation, "blocks", None) or {}
        )
    )


def _was_a_translation(obj) -> bool:
    """Something machine translation or a person's Translate wrote: a block
    copied from another (`@canonical`), or a page field machine translation
    recorded."""
    record = translate._record(obj)
    if any(name in record for name in translate.PAGE_FIELDS):
        return True
    return any(
        isinstance(block, dict) and block.get("@canonical")
        for _, block in translate._all_blocks(getattr(obj, "blocks", None) or {})
    )


def _a_person_s_work(obj) -> bool:
    """A block or a page field of `obj` is a person's."""
    if any(
        isinstance(block, dict) and translate._a_person_s(block)
        for _, block in translate._all_blocks(getattr(obj, "blocks", None) or {})
    ):
        return True
    return any(
        (getattr(obj, name, "") or "")
        and translate._page_field_is_machine(obj, f"{translate.PAGE_KEY}{name}")
        is False
        for name in translate.PAGE_FIELDS
    )


def _holds_anything(obj) -> bool:
    ids = getattr(aq_base(obj), "objectIds", None)
    return bool(ids and obj.objectIds())


def remove_orphans(site) -> dict[str, list[str]]:
    """Delete each machine translation whose source is gone, deepest first:
    `{"deleted": [paths], "kept": [paths]}`, paths from the site."""
    default = api.portal.get_registry_record("plone.default_language")
    depth = len(site.getPhysicalPath())
    deleted, kept = [], []
    for language in machine_languages():
        if language == default:
            continue
        brains = site.portal_catalog.unrestrictedSearchResults(
            Language=language, sort_on="path", sort_order="reverse"
        )
        for brain in brains:
            obj = brain._unrestrictedGetObject()
            # The language folders and the folder each shares its files in
            # (plone.app.multilingual's) are no translations.
            if (
                ILanguageRootFolder.providedBy(obj)
                or ILanguageIndependentFolder.providedBy(obj)
                or not ITranslatable.providedBy(obj)
            ):
                continue
            if ITranslationManager(obj).has_translation(default):
                continue
            if not _was_a_translation(obj):
                continue
            where = "/".join(obj.getPhysicalPath()[depth:])
            if _a_person_s_work(obj) or _holds_anything(obj):
                kept.append(where)
                logger.warning(
                    "%s: its source is gone; kept, as it %s",
                    where,
                    "holds other items"
                    if _holds_anything(obj)
                    else "holds a person's translation",
                )
                continue
            api.content.delete(obj, check_linkintegrity=False)
            deleted.append(where)
            logger.info("%s: its source is gone; deleted", where)
    return {"deleted": deleted, "kept": kept}
