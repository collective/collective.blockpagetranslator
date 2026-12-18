"""Translating a page into its translations, block by block.

Each block's `searchableText` HTML is the source (block_html). A translated
block records where it came from on the block, as an editor's Translate can
record it too:

- `@canonical`: the id of the source block. Each translated block has an id of
  its own: a block id names one block on one page.
- `@translation`: `{fingerprint, by}`, the fingerprint of the source block's
  search text when its translation was written (block_html.fingerprint, the
  same value an editor computes), and who wrote the words: "machine" for this
  step, "manual" for a person. An editor makes a block "manual" when a person
  changes its words.

So:

- **Only what changed is sent.** A machine block whose fingerprint is the
  source's is not sent again.
- **A person's block is never written.** A block that is "manual", or a block
  with text and no record, is a person's. So is a whole page with nothing
  copied from a source in it (a page a person translated, linked as the
  translation, made_by_hand): it is left as it is, where it is.
- **The translation follows the source's structure,** its layout and its
  blocks, at any depth. A machine block is the source block with its
  translation written over it, so a field the HTML doesn't hold (a link's
  address, an image) follows the source. A block with no text is copied; a
  block the source no longer has goes.
- **Every block has an id of its own, at any depth; an object list's items
  keep theirs,** as an editor's Translate does, each
  with `@canonical` naming its source. Other fields name a list's items by
  id (a form's rules, the keys its answers are filed under), so those stay
  the same in every language. A block plone.restapi's indexer visits (in
  `blocks` and `data.blocks`) is found again by its `@canonical`; everything
  else in a block (a region in another object, an object list's items) is
  found by the block's search text, which names each container whose items
  have ids (block_html.guide): there is no schema here. A block's new ids
  are a fixed function of the translation, the block and where they are, so
  they stay the same each time the block is written.
- **Words that are values stay the source's** (`data-labels` on their
  fields, block_html.labelled): a form's plain options are what it submits,
  so the translated words become their labels instead.
- **A result is written only for the source it was made from.** `plan` reads
  what to send, `apply` writes the results; a block whose source changed in
  between is refused, so a long job never writes over an edit made meanwhile.

The page's own title and description are translated with the blocks. Their
record is the translation's hidden `machine_translation` field (behaviors.py):
a field whose text is no longer what was written is a person's, and left
alone. Only the site's machine-translated languages are made (settings.py).

A translation is made with its source's id, as plone.app.multilingual makes
it, and its record notes that id. In a language the site lists
(settings.translated_ids) it is named from its translated title once, when
its title is first written. A later title doesn't rename it (its address
stays), nor does one a person renamed, nor a folder's translation that already
has items in it; the items of a folder that keeps ids (ids.py) keep them.

**An item goes only into its folder's translation once that is written.**
None is made on the way, empty and with its source's id: naming it later
would move everything put in it meanwhile, in every language at once, in one
transaction. An item whose folder's translation isn't written yet waits
(FolderNotTranslated): the sweep goes breadth first, so the folder comes
first, and an item whose folder failed is left stale until the folder is done.
"""

from Acquisition import aq_base
from Acquisition import aq_chain
from Acquisition import aq_inner
from Acquisition import aq_parent
from collective.blockpagetranslator import links
from collective.blockpagetranslator import related
from collective.blockpagetranslator import block_html
from collective.blockpagetranslator.behaviors import FIELD
from collective.blockpagetranslator.behaviors import ID
from collective.blockpagetranslator.behaviors import SOURCE_UID
from collective.blockpagetranslator.behaviors import IMachineTranslation
from collective.blockpagetranslator.fields import COPIED
from collective.blockpagetranslator.fields import text_fields
from collective.blockpagetranslator.ids import keeps_ids
from collective.blockpagetranslator.ids import named_by_its_file
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import translated_ids
from collective.blockpagetranslator.settings import translator_id
from collective.blockpagetranslator.uids import translation_uid
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import field
from html import escape
from plone import api
from plone.app.multilingual.interfaces import ILanguageIndependentFolder
from plone.app.multilingual.interfaces import ILanguageRootFolder
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.uuid.utils import uuidToObject
from plone.dexterity.interfaces import IDexterityContent
from plone.dexterity.utils import iterSchemata
from plone.indexer import indexer
from plone.base.interfaces import ILanguage
from plone.base.interfaces import IPloneSiteRoot
from plone.i18n.normalizer.interfaces import IURLNormalizer
from plone.namedfile.interfaces import INamedField
from plone.restapi.behaviors import IBlocks
from plone.rfc822.interfaces import IPrimaryFieldInfo
from plone.uuid.interfaces import IUUID
from zope.component import getUtility

import re
import uuid


MACHINE = "machine"
MANUAL = "manual"

# The page's own fields, translated with its blocks under these keys (a block
# id never starts with "@").
PAGE_KEY = "@page/"
# plone.app.multilingual's language independent folder: shared, never a source.
LANGUAGE_INDEPENDENT = "LIF"

# Fixed for good: changing it changes the ids of every translation's nested
# blocks and items (_Builder.mint).
NAMESPACE = uuid.UUID("5d0a8c3e-2f4b-5e6a-9c1d-7b8e9f0a1b2c")

# What a translator is: the HTML of each block, the source language and the
# target language, to the translated HTML of each, in the same order.
Translator = Callable[[list[str], str, str], list[str]]


def translated_type(obj) -> bool:
    """Whether machine translation translates `obj`: anything
    plone.app.multilingual can translate (a page, a file, an image, a folder,
    a link), so each language has the same structure. Not a language
    independent folder, which every language shares. Its type needs the
    record behavior (setuphandlers.add_record_behavior), or writing its
    translation fails."""
    return ITranslatable.providedBy(obj) and not ILanguageIndependentFolder.providedBy(
        obj
    )


def sources(site, default: str) -> list:
    """The catalog's source items (is_source) in the default language's
    folder, it included: everything translatable (translated_type), found by
    the marker plone.app.multilingual indexes on every translatable item."""
    return [
        brain
        for brain in site.portal_catalog.unrestrictedSearchResults(
            path="/".join(site[default].getPhysicalPath()),
            Language=default,
            object_provides=ITranslatable.__identifier__,
        )
        if brain.portal_type != LANGUAGE_INDEPENDENT
    ]


def is_source(obj) -> bool:
    """A page translation starts from: one in the site's default language,
    inside that language's folder (plone.app.multilingual makes a translation
    in the translated parent, so one of a page outside every language folder
    would be made beside it). The default language's folder is one too: it
    holds the home page's blocks, and its translations are the other
    language folders (translate.py leaves their titles alone). A File or an
    Image is one as a page is (translated_type)."""
    if not translated_type(obj):
        return False
    language = ILanguage(obj).get_language()
    if ILanguageRootFolder.providedBy(obj):
        return language == api.portal.get_registry_record("plone.default_language")
    if not any(
        ILanguageRootFolder.providedBy(parent)
        and ILanguage(parent).get_language() == language
        for parent in aq_chain(aq_inner(obj))[1:]
    ):
        return False
    return language == api.portal.get_registry_record("plone.default_language")


# A link as plone.restapi stores it: to an item by its uid.
_RESOLVEUID = re.compile(r"resolveuid/([0-9a-f]{32})")


class _Links:
    """Switches a translation's links to the pages' translations into its
    language: a link to a page, file or image in the default language goes
    to its translation, the one it has, or the one machine translation will
    make (its uid is known before it exists, uids.py). A link to anything
    else (an item outside the language folders, one translated by people and
    not yet) is kept."""

    def __init__(self, language: str):
        self.language = language
        self.machine = language in machine_languages()
        self.default = api.portal.get_registry_record("plone.default_language")
        self.found: dict[str, str] = {}

    def uid(self, uid: str) -> str:
        if uid not in self.found:
            self.found[uid] = self._translated(uid) or uid
        return self.found[uid]

    def _translated(self, uid: str) -> str | None:
        target = uuidToObject(uid, unrestricted=True)
        if target is None or not ITranslatable.providedBy(target):
            return None
        if ILanguage(target).get_language() != self.default:
            return None
        manager = ITranslationManager(target)
        if manager.has_translation(self.language):
            return IUUID(manager.get_translation(self.language))
        if self.machine and is_source(target):
            return translation_uid(uid, self.language)
        return None

    def switch(self, value):
        """`value` with each stored link switched; search text, which holds
        no link, as it is."""
        if isinstance(value, str):
            return _RESOLVEUID.sub(
                lambda m: f"resolveuid/{self.uid(m.group(1))}", value
            )
        if isinstance(value, dict):
            return {
                k: v if k == "searchableText" else self.switch(v)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.switch(v) for v in value]
        return value


@dataclass
class Plan:
    texts: list[tuple[str, str]] = field(default_factory=list)  # (key, source HTML)
    fingerprints: dict[str, str] = field(default_factory=dict)


def _source_html(block: dict) -> str:
    """A block's search text, if it marks its fields; otherwise none, and the
    block is copied as it is."""
    html = block.get("searchableText") or ""
    return html if block_html.marked(html) else ""


def _field_html(name: str, value: str) -> str:
    return (
        f'<div data-field="{name}">{escape(value, quote=False)}</div>' if value else ""
    )


def _page_texts(obj) -> dict[str, str]:
    """The page's own fields of words to translate (fields.text_fields: its
    title, description and every other text field of its schema), as HTML,
    by key. None for a language folder: its title is its language's name."""
    if obj is None or ILanguageRootFolder.providedBy(obj):
        return {}
    return {
        f"{PAGE_KEY}{name}": html
        for name in text_fields(obj)
        if (html := _field_html(name, getattr(obj, name, "") or ""))
    }


def _containers(block: dict) -> list[tuple[list[str], dict]]:
    """The block maps plone.restapi's indexer visits in a block: its own
    `blocks` and `data.blocks`, with where they are."""
    found = []
    if isinstance(block.get("blocks"), dict):
        found.append((["blocks"], block))
    if isinstance(block.get("data"), dict) and isinstance(
        block["data"].get("blocks"), dict
    ):
        found.append((["data", "blocks"], block["data"]))
    return found


def _all_blocks(blocks: dict):
    """(id, block) for every block at any depth."""
    for block_id, block in blocks.items():
        yield block_id, block
        for _, holder in _containers(block):
            yield from _all_blocks(holder["blocks"])


def own_blocks(obj) -> dict:
    """`obj`'s blocks: none for a type without the blocks behavior (a File,
    an Image), where reading `blocks` would acquire its folder's."""
    return IBlocks(obj).blocks or {} if IBlocks.providedBy(obj) else {}


def own_layout(obj) -> dict | None:
    """`obj`'s blocks layout, as `own_blocks`."""
    return IBlocks(obj).blocks_layout if IBlocks.providedBy(obj) else None


def _by_canonical(translation) -> dict[str, tuple[str, dict]]:
    """A translation's blocks by the source block each came from: (its own
    id, the block)."""
    blocks = own_blocks(translation)
    return {
        block["@canonical"]: (block_id, block)
        for block_id, block in _all_blocks(blocks)
        if isinstance(block, dict) and block.get("@canonical")
    }


def _machine(block: dict | None) -> bool:
    return ((block or {}).get("@translation") or {}).get("by") == MACHINE


def _a_person_s(block: dict) -> bool:
    """Whether a translation's block is a person's: words not recorded as
    machine translation's. A block with no words (copied as it was, its
    source having none) is no one's yet."""
    return not _machine(block) and bool(_source_html(block))


def _record(translation) -> dict:
    """The translation's record of its own fields (behaviors.py): none for a
    type without the behavior, where reading it would acquire its folder's."""
    if not IMachineTranslation.providedBy(translation):
        return {}
    return dict(getattr(IMachineTranslation(translation), FIELD) or {})


# The catalog's column of given_up_by, so a scan reads it from the brain
# (sweep._is_stale).
GIVEN_UP_BY = "blockpagetranslator_given_up_by"


def given_up_by(translation) -> tuple[str, ...]:
    """The translators (settings.translator_id) that gave up translating a
    block or field of `translation` (apply's `failed`), each once."""
    ids = {
        block["@translation"]["failed"]["by"]
        for _, block in _all_blocks(own_blocks(translation))
        if isinstance(block, dict) and "failed" in (block.get("@translation") or {})
    }
    ids |= {
        entry["failed"]["by"]
        for entry in _record(translation).values()
        if isinstance(entry, dict) and "failed" in entry
    }
    return tuple(sorted(ids))


@indexer(IDexterityContent)
def given_up_by_indexer(obj) -> tuple[str, ...]:
    return given_up_by(obj)


def made_by_hand(obj) -> bool:
    """Whether nothing in `obj` was copied from a source or made by machine
    translation: no block copied from another (`@canonical`, as machine
    translation and a person's Translate copy them), no page field machine
    translation recorded, and no id it made it with. A page a
    person translated and linked to its source as its translation is theirs:
    it is never written to or moved. A language folder is translated as the
    home page (home.py), whatever it holds. One machine translation made
    (its record has the id it was made with) is its own, though empty yet."""
    if ILanguageRootFolder.providedBy(obj):
        return False
    record = _record(obj)
    if ID in record or any(name in record for name in text_fields(obj)):
        return False
    return not any(
        isinstance(block, dict) and block.get("@canonical")
        for _, block in _all_blocks(own_blocks(obj))
    )


def has_translation(source, language: str) -> bool:
    return ITranslationManager(source).has_translation(language)


def translation_of(source, language: str):
    return ITranslationManager(source).get_translation(language)


class FolderNotTranslated(LookupError):
    """An item's folder has no translation written into the language yet:
    the item waits for it (unwritten_folder)."""


def _written(translation) -> bool:
    """Whether a folder's translation has been written: a person's, or one
    machine translation wrote. One made empty, with only the id it was made
    with in its record, is not."""
    if not IMachineTranslation.providedBy(translation) or made_by_hand(translation):
        return True
    return bool(set(_record(translation)) - {ID})


def unwritten_folder(source, language: str):
    """The folder above `source` whose translation into `language` it must go
    in, when that isn't written yet (none, or one made empty); else None. The
    folders passed over are expected_place's: those that are no source."""
    folder = aq_parent(aq_inner(source))
    while True:
        if ILanguageRootFolder.providedBy(folder) or IPloneSiteRoot.providedBy(folder):
            return None
        if ITranslatable.providedBy(folder) and has_translation(folder, language):
            return None if _written(translation_of(folder, language)) else folder
        if is_source(folder):
            return folder
        folder = aq_parent(aq_inner(folder))


def _not_translated(folder, language: str) -> FolderNotTranslated:
    return FolderNotTranslated(
        f"{'/'.join(folder.getPhysicalPath())} has no translation into "
        f"{language} written yet: what is in it waits for it"
    )


def _translation(source, language: str, create: bool):
    """`source`'s translation into `language`. One made here takes its
    source's workflow state; add_translation copies its language-independent
    fields, the publishing dates among them (language_independent.py)."""
    manager = ITranslationManager(source)
    if manager.has_translation(language):
        return manager.get_translation(language)
    if not create:
        return None
    # plone.app.multilingual makes a translation in the nearest translated
    # folder, so one whose folder has none would go a level up: refused, and
    # never a folder made for it on the way (the module's docstring).
    folder = unwritten_folder(source, language)
    if folder is not None:
        raise _not_translated(folder, language)
    manager.add_translation(language)
    # Got again: registering it may have renamed it (ids.py).
    translation = manager.get_translation(language)
    if IMachineTranslation.providedBy(translation):
        record = _record(translation)
        record[ID] = translation.getId()
        setattr(translation, FIELD, record)
    translation.reindexObject()
    state = api.content.get_state(source, default=None)
    if state is not None and api.content.get_state(translation, default=None) != state:
        api.content.transition(translation, to_state=state)
    return translation


def _page_field_is_machine(translation, key: str) -> bool | None:
    """Whether a page field of an existing translation is machine
    translation's to write: True when its text is what was written, False
    when a person's (changed since, or text never recorded), None when there's
    nothing yet (no translation, or an empty field never written), as a block
    with no words is no one's."""
    if translation is None:
        return None
    name = key[len(PAGE_KEY) :]
    record = _record(translation).get(name)
    if record is None:
        return False if getattr(translation, name, "") else None
    current = _field_html(name, getattr(translation, name, "") or "")
    return block_html.fingerprint(current) == record["written"]


def _done(record: dict, field: str, fingerprint: str) -> bool:
    """Whether a field's record (a page field's, or a block's @translation)
    says it needs nothing sent: written from this source, and not given up
    by another translator than the site's (apply's `failed`: another
    translator, model or release may translate what that one couldn't)."""
    if record.get(field) != fingerprint:
        return False
    failed = record.get("failed")
    return failed is None or failed["by"] == translator_id()


def plan(source, language: str, *, again: bool = False) -> Plan:
    """What to send to translate `source` into `language`: each block and page
    field whose source changed since machine translation wrote it, or that
    has no translation yet; never a person's. With `again`, every machine
    one too (another translator's words for the same source)."""
    translation = _translation(source, language, create=False)
    planned = Plan()
    if translation is not None and made_by_hand(translation):
        return planned
    translated = _by_canonical(translation)
    record = _record(translation) if translation is not None else {}
    for key, html in _page_texts(source).items():
        fingerprint = block_html.fingerprint(html)
        ours = _page_field_is_machine(translation, key)
        if ours is False:
            continue
        if (
            ours
            and not again
            and _done(record[key[len(PAGE_KEY) :]], "source", fingerprint)
        ):
            continue
        planned.texts.append((key, html))
        planned.fingerprints[key] = fingerprint
    for block_id, block in _all_blocks(own_blocks(source)):
        html = _source_html(block)
        if not html:
            continue
        fingerprint = block_html.fingerprint(html)
        if block_id in translated:
            target = translated[block_id][1]
            if _a_person_s(target):
                continue
            if not again and _done(
                target.get("@translation") or {}, "fingerprint", fingerprint
            ):
                continue
        planned.texts.append((block_id, block_html.fields_html(html)))
        planned.fingerprints[block_id] = fingerprint
    return planned


class _Builder:
    """The translation's blocks, from the source's, the translation's own and
    the new results."""

    def __init__(
        self,
        translated: dict,
        results: dict[str, str],
        current: dict,
        uid: str,
        failed: dict | None = None,
    ):
        self.translated = translated  # source id -> (own id, block)
        self.results = results  # source id -> translated HTML
        self.current = current  # source id -> its fingerprint now
        self.uid = uid  # the translation's
        self.failed = failed  # apply's: the results are the source's words

    def blocks(self, source_blocks: dict) -> tuple[dict, dict[str, str]]:
        """The translated blocks, and each source id's id in the translation."""
        out, ids = {}, {}
        for source_id, block in source_blocks.items():
            own_id, built = self.block(block, source_id)
            out[own_id] = built
            ids[source_id] = own_id
        return out, ids

    def block(self, source: dict, source_id: str) -> tuple[str, dict]:
        own_id, target = self.translated.get(source_id, (str(uuid.uuid4()), None))
        html = _source_html(source)
        record = (target or {}).get("@translation") or {}
        # From the source: its containers' items take ids of their own. A
        # block kept from the translation has its own already.
        from_source = True
        if html and target is not None and _a_person_s(target):
            out = deepcopy(target)
            from_source = False
        elif html and source_id in self.results:
            translated = self.results[source_id]
            out = {
                **self.written(source, translated),
                "searchableText": translated,
                "@translation": {
                    "fingerprint": self.current[source_id],
                    "by": MACHINE,
                    **({"failed": dict(self.failed)} if self.failed else {}),
                },
            }
        elif html and record.get("fingerprint") == self.current[source_id]:
            # Translated already, from this source: the source's other fields
            # (a link, an image) with the translation's words.
            out = {
                **self.written(source, target["searchableText"]),
                "searchableText": target["searchableText"],
                "@translation": dict(record),
            }
        elif html and target is not None:
            out = deepcopy(target)  # not translated again yet: the last stays
            from_source = False
        else:
            out = deepcopy(source)  # no text, or no translation yet
            out.pop("@translation", None)
        out["@canonical"] = source_id
        if "block" in source:
            out["block"] = own_id
        if from_source:
            self.rekey(
                out, source_id, block_html.guide(source.get("searchableText") or "")
            )
        for path, holder in _containers(source):
            nested, ids = self.blocks(holder["blocks"])
            out_holder = out
            for part in path[:-1]:
                out_holder = out_holder.setdefault(part, {})
            out_holder["blocks"] = nested
            out_holder["blocks_layout"] = _layout(holder.get("blocks_layout"), ids)
        return own_id, out

    @staticmethod
    def written(source: dict, translated: str) -> dict:
        """The source block with the translation's words, its values kept."""
        return block_html.labelled(
            block_html.write_back(source, translated),
            source,
            source["searchableText"],
        )

    def mint(self, source_id: str, where: str, old: str) -> str:
        """The id in this translation of the item `old` of the container at
        `where` in the source block `source_id`."""
        return str(uuid.uuid5(NAMESPACE, f"{self.uid}/{source_id}/{where}/{old}"))

    def rekey(self, out: dict, source_id: str, guide: list) -> None:
        """Give the blocks of each region `guide` names in `out` (a copy of
        the source block `source_id`) ids of their own, deepest first, so each
        path is read before a container above it changes its keys; an object
        list's items keep theirs, with `@canonical`. The regions plone.restapi
        visits are built block by block (`blocks`)."""
        # The objects holding the regions the indexer visits: the block, its data.
        visited = [path[:-1] for path, _ in _containers(out)]
        for container in sorted(guide, key=lambda c: len(c.path), reverse=True):
            if container.kind == "regions" and container.path in visited:
                continue
            node = _at(out, container.path)
            where = "/".join(container.path)
            if container.kind == "list":
                # Its items keep their ids: other fields name them (a form's
                # rules, its answers' keys), and on another page the same id
                # names another item.
                ids = [item[container.id_field] for item in node]
                _unique(ids, f"{source_id}: {where}")
                for item in node:
                    item["@canonical"] = item[container.id_field]
                continue
            blocks = node["blocks"]
            ids = {}
            for region in (node.get("blocks_layout") or {}).values():
                for old in region if isinstance(region, list) else []:
                    if old in blocks and old not in ids:
                        ids[old] = self.mint(source_id, where, old)
            node["blocks"] = {
                ids[old]: _canonical(blocks[old], old, ids[old]) for old in ids
            }
            node["blocks_layout"] = _layout(node.get("blocks_layout"), ids)


def _at(node, path: list[str]):
    for part in path:
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def _unique(ids: list, where: str) -> None:
    if len(set(ids)) != len(ids):
        raise ValueError(f"{where}: an id names two items: {ids!r}")


def _canonical(block: dict, old: str, new: str) -> dict:
    """A block in a region under its new id, recording its source's."""
    out = {**block, "@canonical": old}
    if "block" in block:
        out["block"] = new
    return out


def _layout(layout, ids: dict[str, str]):
    """A layout with the translation's ids for the source's, in every list
    (a region of any name), a block the translation doesn't have left out."""
    if not isinstance(layout, dict):
        return deepcopy(layout)
    return {
        region: [ids[item] for item in items if item in ids]
        if isinstance(items, list)
        else deepcopy(items)
        for region, items in layout.items()
    }


def _fingerprints(source) -> dict[str, str]:
    """Each page field's and block's fingerprint now, by key."""
    current = {
        key: block_html.fingerprint(html) for key, html in _page_texts(source).items()
    }
    current.update({
        block_id: block_html.fingerprint(html)
        for block_id, block in _all_blocks(own_blocks(source))
        if (html := _source_html(block))
    })
    return current


def built(
    source,
    translation,
    language: str,
    results: dict[str, str] | None = None,
    current: dict[str, str] | None = None,
    failed: dict | None = None,
) -> tuple[dict, dict]:
    """The blocks and layout `translation` has once `results` (translated
    HTML by key) are written: with none, what it should have now, the
    source's structure and its fields the text doesn't hold, with the words
    it has. `failed`: apply's."""
    builder = _Builder(
        _by_canonical(translation),
        results or {},
        _fingerprints(source) if current is None else current,
        IUUID(translation),
        failed,
    )
    blocks, ids = builder.blocks(own_blocks(source))
    return _Links(language).switch(blocks), _layout(own_layout(source), ids)


def expected_place(source, language: str, create: bool):
    """Where `source`'s translation belongs: (the translation of the nearest
    folder above it that has one, the id it takes there: the source's in a
    folder that keeps ids, else None), as plone.app.multilingual places a
    translation. A folder that is a translation source (is_source) has one
    made when `create`; else it is None. A folder that is no source (a folder
    of files) is passed over: it has no translation. A language folder's
    translation is where it is."""
    if ILanguageRootFolder.providedBy(source):
        return None, None
    kept_id = source.getId() if keeps_ids(source) else None
    folder = aq_parent(aq_inner(source))
    while True:
        if ITranslatable.providedBy(folder) and has_translation(folder, language):
            return translation_of(folder, language), kept_id
        if is_source(folder):
            if not create:
                return None, kept_id
            raise _not_translated(folder, language)
        if ILanguageRootFolder.providedBy(folder):
            raise LookupError(
                f"{'/'.join(folder.getPhysicalPath())}: a language folder with "
                f"no translation into {language}"
            )
        folder = aq_parent(aq_inner(folder))


def misplaced(source, translation, language: str) -> bool:
    """Whether `translation` is not where its source's translation belongs:
    its source moved, or was renamed in a folder that keeps ids."""
    if ILanguageRootFolder.providedBy(source):
        return False
    parent, kept_id = expected_place(source, language, create=False)
    if parent is None:
        return True
    here = aq_parent(aq_inner(translation))
    if here.getPhysicalPath() != parent.getPhysicalPath():
        return True
    return kept_id is not None and translation.getId() != kept_id


def _place(source, translation, language: str):
    """`translation`, moved where its source's translation belongs
    (expected_place), which must have its folder's translation."""
    if not misplaced(source, translation, language):
        return translation
    parent, kept_id = expected_place(source, language, create=True)
    new_id = kept_id or translation.getId()
    here = aq_parent(aq_inner(translation))
    if new_id in parent.objectIds() and (
        here.getPhysicalPath() != parent.getPhysicalPath()
        or new_id != translation.getId()
    ):
        raise ValueError(
            f"{'/'.join(parent.getPhysicalPath())}/{new_id} is taken: it is "
            f"where {'/'.join(source.getPhysicalPath())}'s translation goes"
        )
    if here.getPhysicalPath() == parent.getPhysicalPath():
        return api.content.rename(translation, new_id=new_id)
    return api.content.move(translation, parent, id=new_id)


def apply(
    source,
    language: str,
    planned: Plan,
    results: list[str],
    failed: dict | None = None,
) -> dict:
    """Write `results` (the translations of `planned.texts`, in order) into
    `source`'s translation into `language`, made if it has none. A result
    whose source changed since `planned` is refused.

    With `failed` ({"by": translator_id(), "error": what the translator
    said}), the translator couldn't translate them: `results` are the source's
    own words, written so the page is in its language's folder, each field
    recorded as given up by that translator. Nothing is sent for them again
    until their source changes or another translator is the site's (_done)."""
    if len(results) != len(planned.texts):
        raise ValueError(f"{len(results)} results for {len(planned.texts)} texts")
    current = _fingerprints(source)
    accepted, refused = {}, []
    for (key, _), translated in zip(planned.texts, results, strict=True):
        if current.get(key) != planned.fingerprints[key]:
            refused.append(key)
        else:
            accepted[key] = translated
    folder = unwritten_folder(source, language)
    if folder is not None:
        raise _not_translated(folder, language)
    translation = _translation(source, language, create=True)
    if not IMachineTranslation.providedBy(translation):
        raise LookupError(
            f"{'/'.join(translation.getPhysicalPath())}: its type "
            f"{translation.portal_type} has no machine translation record "
            "(behavior collective.blockpagetranslator.machine_translation)"
        )
    translation = _place(source, translation, language)
    if IBlocks.providedBy(source):
        translation.blocks, translation.blocks_layout = built(
            source, translation, language, accepted, current, failed
        )
    _share_file(source, translation)
    _copy_fields(source, translation, language)
    record = _record(translation)
    first_title = "title" not in record and f"{PAGE_KEY}title" in accepted
    for key, translated in accepted.items():
        if not key.startswith(PAGE_KEY):
            continue
        name = key[len(PAGE_KEY) :]
        value = block_html.write_back({name: ""}, translated)[name]
        setattr(translation, name, value)
        record[name] = {
            "source": planned.fingerprints[key],
            "written": block_html.fingerprint(_field_html(name, value)),
            **({"failed": dict(failed)} if failed else {}),
        }
    # Its source, by uid: what tells a source that is gone from a group the
    # catalog has lost it from (follow.remove_orphans).
    record[SOURCE_UID] = IUUID(source)
    related.write(source, translation, language, record)
    setattr(translation, FIELD, record)
    if first_title:
        translation = _name(source, translation, language)
    translation.reindexObject()
    return _report(accepted, refused, failed)


def _report(accepted: dict, refused: list, failed: dict | None) -> dict:
    """What apply wrote: the keys translated, or given up (with the
    translator's error), and those refused (changed since they were sent)."""
    if failed:
        return {
            "given_up": sorted(accepted),
            "error": failed["error"],
            "refused": sorted(refused),
        }
    return {"translated": sorted(accepted), "refused": sorted(refused)}


def mark_current(source, language: str) -> bool:
    """Date `source`'s machine translation into `language` now, when writing
    it would change nothing (its source saved with no change to translate, or
    an item it links to translated with its link already right): a
    translation older than either is stale (sweep.stale_pages), so it would
    be found stale for ever. False for none, a person's, or one already
    newer than both."""
    translation = translation_of(source, language)
    if translation is None or made_by_hand(translation):
        return False
    # Current: newer than its source, and than the newest translation of an
    # item it links to (links.py), which the sweep also looks at it for.
    default = api.portal.get_registry_record("plone.default_language")
    linked = links.translated_since_for(
        api.portal.get(), source, default, [language]
    ).get(language)
    newest = source.modified() if linked is None else max(source.modified(), linked)
    if translation.modified() > newest:
        return False
    shared = _share_file(source, translation)
    shared = _copy_fields(source, translation, language) or shared
    translation.notifyModified()
    translation.reindexObject(**({} if shared else {"idxs": ["modified"]}))
    return True


def _copy_fields(source, translation, language: str) -> bool:
    """`translation`'s copied fields (fields.COPIED: a link's address) are
    `source`'s, a link to an item in the default language switched to that
    item's translation: set each time machine translation writes it or dates
    it current. One a person changed (not what machine translation last set)
    is theirs, and left alone. Whether any changed."""
    names = {name for schema in iterSchemata(source) for name in schema.names()}
    record = _record(translation)
    changed = False
    for name in COPIED:
        if name not in names:
            continue
        current = getattr(translation, name, None)
        written = (record.get(name) or {}).get("written")
        if current and current != written:
            continue
        value = _Links(language).switch(getattr(source, name, None))
        record[name] = {"source": getattr(source, name, None), "written": value}
        if current != value:
            setattr(translation, name, value)
            changed = True
    setattr(translation, FIELD, record)
    return changed


def _file_fingerprint(value) -> str:
    """Which stored file `value` is, without reading it (a PDF can be large,
    in remote storage, and the sweep looks at every one in every language):
    its name, its type, and the time its bytes were set, to the millisecond,
    which plone.namedfile stamps on each upload (`_modified`)."""
    return f"{value.filename}|{value.contentType}|{value._modified}"


def _share_file(source, translation) -> bool:
    """`translation`'s file is `source`'s, the same stored file, for an item
    whose primary field holds one (a File's `file`, an Image's `image`): set
    each time machine translation writes it or dates it current. One a person
    put there (not the file machine translation last set) is theirs, and left
    alone. Not plone.app.multilingual's language independent fields, which
    are kept the same from any translation to every other: a file put on a
    translation would replace its source's. Whether the file changed."""
    info = IPrimaryFieldInfo(source, None)
    if info is None or not INamedField.providedBy(info.field):
        return False
    name, value = info.fieldname, info.value
    current = getattr(translation, name, None)
    record = _record(translation)
    if current is not None and current is not value:
        written = record.get(name)
        if written is None or written["written"] != _file_fingerprint(current):
            return False
    if value is not None:
        fingerprint = _file_fingerprint(value)
        record[name] = {"source": fingerprint, "written": fingerprint}
    else:
        record.pop(name, None)
    setattr(translation, FIELD, record)
    if current is value:
        return False
    setattr(translation, name, value)
    return True


def _holds_items(translation) -> bool:
    """Whether `translation` is a folder with anything in it."""
    return hasattr(aq_base(translation), "objectIds") and bool(translation.objectIds())


def _name(source, translation, language: str):
    """`translation`, named from its title just translated, if its language's
    translations are (settings.translated_ids) and it still has the id it was
    made with. A name another item has takes a free one. A file or an image
    keeps its id (ids.named_by_its_file): it is its file's name, report.pdf,
    and one named from its translated title would lose its extension. A
    folder's translation with items in it keeps its id too: renaming it would
    move them all, in one transaction. A folder is translated before anything
    goes in it, so only one made empty on the way, before that rule, has any."""
    record = _record(translation)
    if (
        language not in translated_ids()
        or keeps_ids(source)
        or named_by_its_file(source)
        or record.get(ID) != translation.getId()
        or _holds_items(translation)
    ):
        return translation
    new_id = getUtility(IURLNormalizer).normalize(translation.title, locale=language)
    if new_id == translation.getId():
        return translation
    translation = api.content.rename(translation, new_id=new_id, safe_id=True)
    record[ID] = translation.getId()
    setattr(translation, FIELD, record)
    return translation


def translate_item(source, translator: Translator) -> dict[str, dict]:
    """Translate `source` into each of the site's machine-translated
    languages, sending only what changed, in one transaction
    (page_translation plans and applies in separate ones)."""
    language = ILanguage(source).get_language()
    reports = {}
    for target in machine_languages():
        if target == language:
            continue
        translation = _translation(source, target, create=False)
        if translation is not None and made_by_hand(translation):
            continue
        planned = plan(source, target)
        texts = [html for _, html in planned.texts]
        results = translator(texts, language, target) if texts else []
        reports[target] = apply(source, target, planned, results)
    return reports
