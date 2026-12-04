"""Translating a page into its translations, block by block.

Each block's `searchableText` HTML is the source (block_html). A translation
keeps a record per block, in an annotation: the fingerprint of the source HTML
it was made from, the fingerprint of the HTML it wrote, and that HTML. So:

- **Only what changed is sent.** A block whose source fingerprint is the
  record's is not sent again.
- **The translation follows the source's structure,** its layout and its
  blocks, at any depth (`blocks` and `data.blocks`, as plone.restapi's indexer
  visits them). Each block is the source's, with its translation written over
  it, so a field the HTML doesn't hold (a link's address, an image) follows
  the source. A block with no text is copied; a block the source no longer
  has goes.
- **A block corrected by hand is left alone,** and flagged for review: its
  HTML is no longer what was written.
- **A result is written only for the source it was made from.** `plan` reads
  what to send, `apply` writes the results; a block whose source changed in
  between is refused, so a long job never writes over an edit made meanwhile.

The page's own title and description are translated with the blocks, under
the key "".

**Only machine translations are written to.** A translation this step makes
is marked machine. One without the mark (a person's) is manual, and so is one
an editor took over (mode.py): plan sends nothing for it, and apply refuses.
Only the site's machine-translated languages are made (settings.py).
"""

from Acquisition import aq_chain
from Acquisition import aq_inner
from collective.blockpagetranslator import block_html
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.uids import translation_uid
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import field
from html import escape
from persistent.list import PersistentList
from persistent.mapping import PersistentMapping
from plone import api
from plone.app.multilingual.interfaces import ILanguageRootFolder
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.uuid.utils import uuidToObject
from plone.base.interfaces import ILanguage
from plone.restapi.behaviors import IBlocks
from plone.uuid.interfaces import IUUID
from zope.annotation.interfaces import IAnnotations

import re


ANNOTATION = "collective.blockpagetranslator"
PAGE = ""  # the key of the page's own fields

# What a translator is: the HTML of each block, the source language and the
# target language, to the translated HTML of each, in the same order.
Translator = Callable[[list[str], str, str], list[str]]


def is_source(obj) -> bool:
    """A page translation starts from: one in the site's default language,
    inside that language's folder (plone.app.multilingual makes a translation
    in the translated parent, so one of a page outside every language folder
    would be made beside it). The default language's folder is one too: it
    holds the home page's blocks, and its translations are the other
    language folders (translate.py leaves their titles alone)."""
    if not (IBlocks.providedBy(obj) and ITranslatable.providedBy(obj)):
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
    language (#688): a link to a page in the default language goes to that
    page's translation, the one it has, or the one machine translation will
    make (its uid is known before it exists, uids.py). A link to anything
    else (a file with no translation, an item outside the language folders,
    a page translated by people and not yet) is kept."""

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


MACHINE = "machine"
MANUAL = "manual"


def _state(translation) -> PersistentMapping:
    """The step's record on a translation it made. One it didn't make has
    none: see mode()."""
    annotations = IAnnotations(translation)
    if ANNOTATION not in annotations:
        annotations[ANNOTATION] = PersistentMapping(
            mode=MACHINE, records=PersistentMapping(), review=PersistentList()
        )
    return annotations[ANNOTATION]


def mode(translation) -> str:
    """MACHINE for a translation this step writes; MANUAL for one a person
    made, or an editor took over. A language folder plone.app.multilingual
    made (the home page in another language) is MACHINE until taken over."""
    state = IAnnotations(translation).get(ANNOTATION)
    if state is not None:
        return state["mode"]
    return MACHINE if ILanguageRootFolder.providedBy(translation) else MANUAL


def needs_review(translation) -> list[str]:
    """The blocks an editor corrected on `translation`, which translation no
    longer writes over."""
    return sorted(_state(translation)["review"])


def _source_html(block: dict) -> str:
    """A block's search text, if it marks its fields; otherwise none, and the
    block is copied as it is."""
    html = block.get("searchableText") or ""
    return html if block_html.marked(html) else ""


def _page_html(obj) -> str:
    """The page's own title and description, to translate. None for a
    language folder: its title is its language's name."""
    if obj is None or ILanguageRootFolder.providedBy(obj):
        return ""
    return "".join(
        f'<div data-field="{name}">{escape(value, quote=False)}</div>'
        for name in ("title", "description")
        if (value := getattr(obj, name, "") or "")
    )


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


def _texts(blocks: dict, prefix: str = ""):
    """(key, block) for every block at any depth, with its key: its id, under
    its container's key."""
    for block_id, block in blocks.items():
        key = f"{prefix}{block_id}"
        yield key, block
        for _, holder in _containers(block):
            yield from _texts(holder["blocks"], f"{key}/")


def _find(blocks: dict, key: str) -> dict | None:
    node: dict | None = None
    current = blocks
    for part in key.split("/"):
        node = current.get(part) if isinstance(current, dict) else None
        if node is None:
            return None
        nested = [holder["blocks"] for _, holder in _containers(node)]
        current = nested[0] if nested else {}
    return node


def _corrected(record, current_html: str) -> bool:
    return (
        record is not None and block_html.fingerprint(current_html) != record["written"]
    )


def has_translation(source, language: str) -> bool:
    return ITranslationManager(source).has_translation(language)


def translation_of(source, language: str):
    return ITranslationManager(source).get_translation(language)


def _translation(source, language: str, create: bool):
    """`source`'s translation into `language`. One made here takes the
    source's workflow state."""
    manager = ITranslationManager(source)
    if manager.has_translation(language):
        return manager.get_translation(language)
    if not create:
        return None
    translation = manager.add_translation(language)
    state = api.content.get_state(source, default=None)
    if state is not None and api.content.get_state(translation, default=None) != state:
        api.content.transition(translation, to_state=state)
    return translation


def plan(source, language: str) -> Plan:
    """What to send to translate `source` into `language`: each block whose
    source changed since its translation was made, unless an editor corrected
    its translation."""
    translation = _translation(source, language, create=False)
    stored = (
        IAnnotations(translation).get(ANNOTATION) if translation is not None else None
    )
    records = stored["records"] if stored is not None else {}
    target_blocks = getattr(translation, "blocks", None) or {}
    planned = Plan()
    candidates = [(PAGE, _page_html(source), _page_html(translation))]
    for key, block in _texts(source.blocks or {}):
        current = _find(target_blocks, key)
        candidates.append((
            key,
            _source_html(block),
            (current or {}).get("searchableText") or "",
        ))
    for key, html, current in candidates:
        if not html:
            continue
        record = records.get(key)
        fingerprint = block_html.fingerprint(html)
        if record is not None and (
            record["source"] == fingerprint or _corrected(record, current)
        ):
            continue
        planned.texts.append((key, html))
        planned.fingerprints[key] = fingerprint
    return planned


class _Builder:
    """The translation's blocks, from the source's, the records and the new
    results."""

    def __init__(self, state, results: dict[str, str], fingerprints: dict[str, str]):
        self.records = state["records"]
        self.review = state["review"]
        self.results = results
        self.fingerprints = fingerprints

    def blocks(
        self, source_blocks: dict, target_blocks: dict, prefix: str = ""
    ) -> dict:
        return {
            block_id: self.block(
                block, target_blocks.get(block_id), f"{prefix}{block_id}"
            )
            for block_id, block in source_blocks.items()
        }

    def block(self, source: dict, target: dict | None, key: str) -> dict:
        html = _source_html(source)
        record = self.records.get(key)
        if (
            html
            and target is not None
            and _corrected(record, target.get("searchableText") or "")
        ):
            if key not in self.review:
                self.review.append(key)
            return deepcopy(target)
        if html and key in self.results:
            translated = self.results[key]
            self.records[key] = PersistentMapping(
                source=self.fingerprints[key],
                written=block_html.fingerprint(translated),
                translated=translated,
            )
            out = {
                **block_html.write_back(source, translated),
                "searchableText": translated,
            }
        elif (
            html
            and record is not None
            and record["source"] == block_html.fingerprint(html)
        ):
            out = {
                **block_html.write_back(source, record["translated"]),
                "searchableText": record["translated"],
            }
        elif html and target is not None:
            out = deepcopy(target)  # not translated yet: the last translation stays
        else:
            out = deepcopy(source)
        for path, holder in _containers(source):
            target_holder = target or {}
            for part in path[:-1]:
                target_holder = target_holder.get(part) or {}
            nested = self.blocks(
                holder["blocks"], target_holder.get("blocks") or {}, f"{key}/"
            )
            out_holder = out
            for part in path[:-1]:
                out_holder = out_holder[part]
            out_holder["blocks"] = nested
            out_holder["blocks_layout"] = deepcopy(holder.get("blocks_layout"))
        return out


def apply(source, language: str, planned: Plan, results: list[str]) -> dict:
    """Write `results` (the translations of `planned.texts`, in order) into
    `source`'s translation into `language`, made if it has none. A result
    whose source changed since `planned` is refused."""
    if len(results) != len(planned.texts):
        raise ValueError(f"{len(results)} results for {len(planned.texts)} texts")
    current = {PAGE: _page_html(source)}
    current.update({
        key: _source_html(block) for key, block in _texts(source.blocks or {})
    })
    accepted, refused = {}, []
    for (key, _), translated in zip(planned.texts, results, strict=True):
        if block_html.fingerprint(current.get(key, "")) != planned.fingerprints[key]:
            refused.append(key)
        else:
            accepted[key] = translated
    existing = _translation(source, language, create=False)
    if existing is not None and mode(existing) != MACHINE:
        raise ValueError(
            f"{'/'.join(existing.getPhysicalPath())} is manual: not written"
        )
    translation = _translation(source, language, create=True)
    state = _state(translation)
    builder = _Builder(state, accepted, planned.fingerprints)
    translation.blocks = _Links(language).switch(
        builder.blocks(source.blocks or {}, getattr(translation, "blocks", None) or {})
    )
    translation.blocks_layout = deepcopy(source.blocks_layout)
    if PAGE in accepted:
        page = block_html.write_back({"title": "", "description": ""}, accepted[PAGE])
        translation.title = page["title"]
        translation.description = page["description"]
        state["records"][PAGE] = PersistentMapping(
            source=planned.fingerprints[PAGE],
            written=block_html.fingerprint(_page_html(translation)),
            translated=accepted[PAGE],
        )
    translation.reindexObject()
    return {"translated": sorted(accepted), "refused": sorted(refused)}


def translate_item(source, translator: Translator) -> dict[str, dict]:
    """Translate `source` into each of the site's machine-translated languages
    whose translation is not manual, sending only what changed. In one
    transaction: the background job (queue.py) plans and applies in separate
    ones."""
    language = ILanguage(source).get_language()
    reports = {}
    for target in machine_languages():
        if target == language:
            continue
        existing = _translation(source, target, create=False)
        if existing is not None and mode(existing) != MACHINE:
            continue
        planned = plan(source, target)
        texts = [html for _, html in planned.texts]
        results = translator(texts, language, target) if texts else []
        reports[target] = apply(source, target, planned, results)
    return reports
