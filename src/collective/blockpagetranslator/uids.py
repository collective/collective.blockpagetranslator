"""A translation's uid: a fixed function of its source's uid and its language.

So a page can link to a page's translation before it is made: machine
translation writes the link (translate.py), and the translation, whenever it
is made, takes that uid. Every translation made as plone.app.multilingual
registers it takes it, whoever makes it: machine translation, or a person
with Volto's or Inka's Translate. Its source is its group's page in the
site's default language.

An item that existed before it was registered as a translation (linked as
one) keeps its uid: links to it may already exist.
"""

from collective.blockpagetranslator.settings import installed
from plone import api
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.uuid.utils import uuidToObject
from plone.uuid.interfaces import IMutableUUID
from plone.uuid.interfaces import IUUID
from ZODB.utils import z64

import uuid


# Fixed for good: changing it changes every translation's uid.
NAMESPACE = uuid.UUID("13b31813-e614-5f01-99ae-55cd29fe3fa7")


def translation_uid(source_uid: str, language: str) -> str:
    """The uid of the translation into `language` of the item `source_uid`,
    written as Plone writes uids (32 hex characters)."""
    return uuid.uuid5(NAMESPACE, f"{source_uid}/{language}").hex


def _new(obj) -> bool:
    """Made in this transaction: never committed, so nothing links to it."""
    return getattr(obj, "_p_serial", z64) == z64


def assign_on_registration(event) -> None:
    """A translation just registered (plone.app.multilingual's
    ITranslationRegisteredEvent) takes its uid, if it was made in this
    transaction and its group has a page in the default language."""
    target = event.target
    if not installed() or not _new(target):
        return
    default = api.portal.get_registry_record("plone.default_language")
    if event.language == default:
        return
    source = ITranslationManager(target).get_translation(default)
    if source is None or source is target:
        return
    uid = translation_uid(IUUID(source), event.language)
    if IUUID(target) == uid:
        return
    holder = uuidToObject(uid, unrestricted=True)
    if holder is not None:
        raise ValueError(
            f"{'/'.join(target.getPhysicalPath())}: its uid {uid} is "
            f"{'/'.join(holder.getPhysicalPath())}'s, a former translation of "
            f"{'/'.join(source.getPhysicalPath())}: delete it or link it instead"
        )
    IMutableUUID(target).set(uid)
    target.reindexObject(idxs=["UID"])
