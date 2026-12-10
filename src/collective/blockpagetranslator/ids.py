"""Translations that keep their source's id.

A folder whose record says `keep_ids` (behaviors.py) asks that every
translation of an item in it, at any depth, has the item's id, and is in the
translation of the item's folder: /en/templates/footer's French is
/fr/templates/footer. A site that finds items by path sets it on that folder.

Machine translation makes the folders' translations first (translate.py). A
translation a person makes is named from its translated title, so it is
renamed when it is registered. One that can't be at its path is refused.
"""

from Acquisition import aq_base
from Acquisition import aq_chain
from Acquisition import aq_inner
from Acquisition import aq_parent
from collective.blockpagetranslator.behaviors import FIELD
from collective.blockpagetranslator.behaviors import KEEP_IDS
from collective.blockpagetranslator.moving import move
from collective.blockpagetranslator.settings import installed
from collective.blockpagetranslator.uids import _new
from plone import api
from plone.app.multilingual.interfaces import ILanguageRootFolder
from plone.app.multilingual.interfaces import ITranslationManager
from plone.base.interfaces import IPloneSiteRoot
from plone.namedfile.interfaces import INamedField
from plone.rfc822.interfaces import IPrimaryFieldInfo


def keeps_ids(obj) -> bool:
    """Whether translations of `obj` keep its id: it, or a folder it is in,
    says so."""
    for item in aq_chain(aq_inner(obj)):
        if ILanguageRootFolder.providedBy(item) or IPloneSiteRoot.providedBy(item):
            return False
        if (getattr(aq_base(item), FIELD, None) or {}).get(KEEP_IDS):
            return True
    return False


def named_by_its_file(obj) -> bool:
    """Whether `obj`'s primary field holds a file (a File's `file`, an
    Image's `image`), so its id is that file's name."""
    info = IPrimaryFieldInfo(obj, None)
    return info is not None and INamedField.providedBy(info.field)


def _path(obj) -> str:
    return "/".join(obj.getPhysicalPath())


def keep_id_on_registration(event) -> None:
    """A translation just registered (plone.app.multilingual's
    ITranslationRegisteredEvent) of an item whose translations keep its id
    takes it, if it was made in this transaction."""
    target = event.target
    if not installed() or not _new(target):
        return
    default = api.portal.get_registry_record("plone.default_language")
    if event.language == default:
        return
    source = ITranslationManager(target).get_translation(default)
    if source is None or source is target or not keeps_ids(source):
        return
    folder = aq_parent(aq_inner(source))
    expected = ITranslationManager(folder).get_translation(event.language)
    container = aq_parent(aq_inner(target))
    if expected is None or _path(expected) != _path(container):
        raise ValueError(
            f"{_path(target)}: translations of the items in {_path(folder)} "
            f"keep their paths: translate {_path(folder)} first, and make "
            "this in its translation"
        )
    if target.getId() == source.getId():
        return
    if source.getId() in container.objectIds():
        raise ValueError(
            f"{_path(container)}/{source.getId()} is taken: it is where "
            f"{_path(source)}'s translation goes"
        )
    move(target, container, source.getId())
