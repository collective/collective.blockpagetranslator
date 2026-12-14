"""A translation's links go to the items' translations in its language, as
they are, not as they were when it was written.

Machine translation switches each link as it writes a translation
(translate._Links): to the item's translation, or the uid its translation
will have when the item is one machine translation translates. An item that
wasn't one then (outside the language folders, or of a type not translated
yet: files and images until upgrade 1006) keeps its link. The page that
links to it never changes, so the sweep, which writes a translation when its
source changed, never writes it again: its link stays to the default
language's item (staging, 2026-12-14: every translated page's PDF links).

- `on_registration`: an item's translation is registered: the translations
  in its language of the pages linking to the item (plone.app.linkintegrity's
  relations) have their links switched.
- `relink_all`: every machine translation's links switched, for a site whose
  translations were written before (upgrade 1008).

Only the links are written: no words are translated, and a block that is a
person's (translate._a_person_s) is left as it is, as is a translation a
person made (translate.made_by_hand).
"""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.settings import machine_languages
from plone import api
from plone.app.multilingual.interfaces import ILanguageRootFolder
from plone.app.multilingual.interfaces import ITranslationManager
from plone.base.interfaces import ILanguage
from zc.relation.interfaces import ICatalog
from zope.component import getUtility
from zope.event import notify
from zope.intid.interfaces import IIntIds
from zope.lifecycleevent import ObjectModifiedEvent

from Acquisition import aq_base

import logging


logger = logging.getLogger("collective.blockpagetranslator")


def relink(translation, language: str) -> bool:
    """Switch `translation`'s links (it is in `language`) as machine
    translation switches them now. Whether anything changed."""
    blocks = getattr(aq_base(translation), "blocks", None)
    if not blocks or translate.made_by_hand(translation):
        return False
    switch = translate._Links(language).switch
    switched = {
        key: block if isinstance(block, dict) and translate._a_person_s(block) else switch(block)
        for key, block in blocks.items()
    }
    if switched == blocks:
        return False
    translation.blocks = switched
    # The links' relations (plone.app.linkintegrity) and the catalog follow.
    notify(ObjectModifiedEvent(translation))
    return True


def on_registration(event) -> None:
    """A new translation is registered: the translations in its language
    of the pages linking to its source (the item in the default language)
    link to it. The pages linking to it are plone.app.linkintegrity's
    relations: an editor's save, or an import, records a page's links;
    machine translation, which writes no modified event, doesn't record its
    translations', so a translation linking to it is found from its source."""
    translation, language = event.target, event.language
    default = api.portal.get_registry_record("plone.default_language")
    if language == default or language not in machine_languages():
        return
    manager = ITranslationManager(translation)
    if not manager.has_translation(default):
        return
    source_id = getUtility(IIntIds).queryId(manager.get_translation(default))
    if source_id is None:
        return
    relations = getUtility(ICatalog).findRelations({
        "to_id": source_id,
        "from_attribute": "isReferencing",
    })
    linking = {}
    for relation in list(relations):
        obj = relation.from_object
        if obj is None:
            continue
        if ILanguage(obj).get_language() == default:
            obj = ITranslationManager(obj).get_translation(language)
            if obj is None:
                continue
        elif ILanguage(obj).get_language() != language:
            continue
        linking[getUtility(IIntIds).queryId(obj)] = obj
    for obj in linking.values():
        relink(obj, language)


def relink_all(site) -> list[str]:
    """Switch every machine translation's links on `site`: the paths, from
    the site, of those that changed."""
    default = api.portal.get_registry_record("plone.default_language")
    depth = len(site.getPhysicalPath())
    changed = []
    for language in machine_languages():
        if language == default:
            continue
        for brain in site.portal_catalog.unrestrictedSearchResults(Language=language):
            obj = brain._unrestrictedGetObject()
            if ILanguageRootFolder.providedBy(obj):
                continue
            if relink(obj, language):
                changed.append("/" + "/".join(obj.getPhysicalPath()[depth:]))
    logger.info("links switched on %d translation(s)", len(changed))
    return changed
