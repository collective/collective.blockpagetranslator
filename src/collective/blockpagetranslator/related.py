"""A translation's related items are the related pages in its language.

A related item is a relation to a page, and plone.app.multilingual copies
none to a translation. Machine translation writes them as it switches links
(translate._Links): each related item's translation into the
translation's language where it has one, else the item itself (a file with no
translation, a page not translated yet). A relation needs the item to exist,
so a page translated later than the page relating to it is put right when its
translation is registered: the translations in that language that relate to
its source are switched to it.

The translation's record keeps what machine translation last wrote
(RELATED_ITEMS, the items' intids): related items that differ from it are a
person's, and machine translation leaves them alone.
"""

from collective.blockpagetranslator.behaviors import FIELD
from collective.blockpagetranslator.behaviors import IMachineTranslation
from plone import api
from plone.base.interfaces import ILanguage
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.relationfield.behavior import IRelatedItems
from z3c.relationfield import RelationValue
from z3c.relationfield.event import updateRelations
from zc.relation.interfaces import ICatalog
from zope.component import getUtility
from zope.intid.interfaces import IIntIds


RELATED_ITEMS = "related_items"


def _ids(obj) -> list[int]:
    return [rel.to_id for rel in getattr(obj, "relatedItems", None) or []]


def _in(target, language: str):
    """`target`'s translation into `language`, or `target` when it has none."""
    if ITranslatable.providedBy(target):
        manager = ITranslationManager(target)
        if manager.has_translation(language):
            return manager.get_translation(language)
    return target


def _machine_s(translation, record: dict) -> bool:
    """Whether machine translation may write `translation`'s related items:
    they are what it last wrote, or there are none and it has written none."""
    written = record.get(RELATED_ITEMS)
    current = _ids(translation)
    return current == written if written is not None else not current


def _set(translation, record: dict, ids: list[int]) -> None:
    translation.relatedItems = [RelationValue(i) for i in ids]
    updateRelations(translation, None)
    record[RELATED_ITEMS] = ids


def write(source, translation, language: str, record: dict) -> None:
    """Give `translation` (into `language`) its source's related items, each
    in `language` where it has a translation. `record` is the translation's
    machine translation record, written to by the caller."""
    if not IRelatedItems.providedBy(translation) or not _machine_s(translation, record):
        return
    intids = getUtility(IIntIds)
    ids = [
        intids.getId(_in(rel.to_object, language))
        for rel in getattr(source, "relatedItems", None) or []
        if rel.to_object is not None
    ]
    if ids != _ids(translation):
        _set(translation, record, ids)
    else:
        record[RELATED_ITEMS] = ids


def on_registration(event) -> None:
    """A new translation is registered: the translations in its language
    whose machine-written related items relate to its source (the item in the
    default language) relate to it instead."""
    translation, language = event.target, event.language
    default = api.portal.get_registry_record("plone.default_language")
    if language == default:
        return
    manager = ITranslationManager(translation)
    if not manager.has_translation(default):
        return
    intids = getUtility(IIntIds)
    source_id = intids.queryId(manager.get_translation(default))
    translation_id = intids.queryId(translation)
    if source_id is None or translation_id is None:
        return
    relations = getUtility(ICatalog).findRelations({
        "to_id": source_id,
        "from_attribute": "relatedItems",
    })
    for relation in list(relations):
        relating = relation.from_object
        if relating is None or ILanguage(relating).get_language() != language:
            continue
        if not IMachineTranslation.providedBy(relating):
            # No record of its own (reading one would acquire its folder's):
            # machine translation never set its related items.
            continue
        record = dict(getattr(relating, FIELD, None) or {})
        if record.get(RELATED_ITEMS) != _ids(relating):
            continue
        _set(
            relating,
            record,
            [translation_id if i == source_id else i for i in _ids(relating)],
        )
        setattr(relating, FIELD, record)
        relating.reindexObject()
