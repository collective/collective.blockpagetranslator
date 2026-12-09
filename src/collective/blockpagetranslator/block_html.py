"""A block's searchableText HTML: read into pieces, and a translation of it
written back into a block.

The HTML is the format Inka writes when a frontend asks for it (Inka's
frontend guide, "Search text as HTML, for translation"):

- each field is a top-level element whose `data-field` is the field's path in
  the block, as a JSON Pointer writes it without its leading slash: object
  keys and list positions, `~1` for `/` and `~0` for `~` in a key;
- plain text is the element's text;
- `data-format="slate"` is rich text: each slate element is marked with its
  position in the value in document order (`data-slate`), a text leaf with
  marks of its own with its position among the leaves (`data-slate-leaf`).
  What an element holds besides its words (a link's address) is not in the
  HTML: it is taken from the slate being written into;
- `data-format="reference"` is a picked item's title, the item's own: it is
  never written back;
- an empty element that names a container is a guide to the block's ids
  (`guide`): it has no words, is never sent to a translator, and is not a
  field;
- `data-labels`, an additional attribute of a field that is an item of a
  list of words, says the words are values: a translation keeps them, and
  puts `{label, value}` at the item's position in the object list at that
  path, the translated words the label; `data-switch` names a field turned on
  to use them. Neither is sent to a translator.

So writing back needs no block schema: the paths and positions say where each
piece goes.
"""

from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from lxml import html as lxml_html
from typing import Any

import re


_FIELD = re.compile(r"<[a-zA-Z][^>]*\sdata-field=")


def marked(html: str) -> bool:
    """Does `html` mark its fields? Search text written as plain words
    doesn't, and nothing in it says where a translation would go."""
    return bool(_FIELD.search(html))


@dataclass
class Piece:
    path: list[str]
    format: str  # "text", "slate" or "reference"
    element: Any  # the lxml element holding it
    labels: list[str] | None = None  # data-labels: where its labels go
    switch: list[str] | None = None  # data-switch: turned on to use them


def fingerprint(html: str) -> str:
    """What a translation was made from: a hash of the source's search text,
    as Inka computes it for the blocks it translates (sourceFingerprint, in
    @volto-hydra/helpers), so both record the same value: two 32-bit FNV-style
    hashes over the text's UTF-16 code units, 16 hex characters."""
    data = html.encode("utf-16-le")
    a, b = 0x811C9DC5, 0x01000193
    for i in range(0, len(data), 2):
        code = data[i] | (data[i + 1] << 8)
        a = ((a ^ code) * 0x01000193) & 0xFFFFFFFF
        b = ((b ^ code) * 0x811C9DC5) & 0xFFFFFFFF
    return f"{a:08x}{b:08x}"


def _path(pointer: str) -> list[str]:
    if pointer == "":
        return []
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")]


@dataclass
class Container:
    """A container in a block whose items have ids, at `path` in the block:
    `regions`, an object holding `blocks`, every list in its `blocks_layout`
    naming keys of them; or `list`, an object list, its items keyed by
    `id_field`."""

    kind: str  # "regions" or "list"
    path: list[str]
    id_field: str | None = None


def _guide_entry(element) -> Container | None:
    if element.get("data-regions") is not None:
        return Container("regions", _path(element.get("data-regions")))
    if element.get("data-list") is not None:
        id_field = element.get("data-id-field")
        if not id_field:
            raise ValueError(
                f"an object list with no data-id-field: {lxml_html.tostring(element)!r}"
            )
        return Container("list", _path(element.get("data-list")), id_field)
    return None


def _elements(html: str) -> list:
    if not html.strip():
        return []
    found = []
    for element in lxml_html.fragments_fromstring(html):
        if isinstance(element, str):
            if element.strip():
                raise ValueError(f"text outside any field: {element!r}")
            continue
        found.append(element)
    return found


_GUIDE_ELEMENT = re.compile(r"<[a-zA-Z][^>]*\sdata-(?:regions|list)=")


def guide(html: str) -> list[Container]:
    """The containers `html` names: Inka's guide to a block's ids, in a
    block's search text whether it has words or not. Search text written as
    plain words names none."""
    if not (marked(html) or _GUIDE_ELEMENT.search(html)):
        return []
    return [c for el in _elements(html) if (c := _guide_entry(el)) is not None]


_GUIDE = re.compile(
    r'<div data-(?:regions|list)="[^"]*"(?: data-id-field="[^"]*")?></div>'
)


_ADDITIONAL = re.compile(r' data-(?:labels|switch)="[^"]*"')


def fields_html(html: str) -> str:
    """`html` without its guide or its fields' additional attributes, its
    fields' words as they were written: what a translator is sent."""
    out = _ADDITIONAL.sub("", _GUIDE.sub("", html))
    if guide(out):
        raise ValueError(f"a guide element not written as Inka writes one: {html!r}")
    return out


def pieces(html: str) -> list[Piece]:
    """Each field in `html`, with its path and format."""
    found = []
    for element in _elements(html):
        if _guide_entry(element) is not None:
            continue
        pointer = element.get("data-field")
        if pointer is None:
            raise ValueError(
                f"an element with no data-field: {lxml_html.tostring(element)!r}"
            )
        labels, switch = element.get("data-labels"), element.get("data-switch")
        if switch is not None and labels is None:
            raise ValueError(f"{pointer}: data-switch with no data-labels to switch on")
        found.append(
            Piece(
                _path(pointer),
                element.get("data-format", "text"),
                element,
                None if labels is None else _path(labels),
                None if switch is None else _path(switch),
            )
        )
    return found


def _parent_and_key(block: dict, path: list[str]) -> tuple[Any, Any]:
    node: Any = block
    for part in path[:-1]:
        node = node[int(part)] if isinstance(node, list) else node[part]
    last = path[-1]
    if isinstance(node, list):
        return node, int(last)
    if last not in node:
        raise KeyError(f"{'/'.join(path)}: the block has no {last!r}")
    return node, last


def _walk(nodes: list) -> Iterator[dict]:
    """Slate's nodes in document order."""
    for node in nodes:
        yield node
        if "children" in node:
            yield from _walk(node["children"])


def _at(items: list, position: str, what: str) -> dict:
    index = int(position)
    if index >= len(items):
        raise ValueError(f"{what} {index}: the source has {len(items)}")
    return items[index]


def _slate(element, source: list) -> list:
    """Slate rebuilt from a translated slate element: each element and marked
    leaf takes what it holds besides its words from `source` by position."""
    elements = [n for n in _walk(source) if "children" in n]
    leaves = [n for n in _walk(source) if "children" not in n]

    def node(child) -> dict:
        if child.get("data-slate-leaf") is not None:
            leaf = _at(leaves, child.get("data-slate-leaf"), "leaf")
            return {**deepcopy(leaf), "text": child.text_content()}
        if child.get("data-slate") is None:
            raise ValueError(f"an element the source does not have: <{child.tag}>")
        source_element = _at(elements, child.get("data-slate"), "element")
        kept = {k: deepcopy(v) for k, v in source_element.items() if k != "children"}
        return {**kept, "children": children(child) or [{"text": ""}]}

    def children(parent) -> list:
        out = []
        if parent.text:
            out.append({"text": parent.text})
        for child in parent:
            out.append(node(child))
            if child.tail:
                out.append({"text": child.tail})
        return out

    value = children(element)
    stray = [n["text"] for n in value if "children" not in n and n["text"].strip()]
    if stray:
        raise ValueError(f"text outside any slate element: {stray!r}")
    return [n for n in value if "children" in n]


def _set(block: dict, path: list[str], value) -> None:
    node: Any = block
    for part in path[:-1]:
        node = node[int(part)] if isinstance(node, list) else node[part]
    node[path[-1]] = value


def labelled(block: dict, source: dict, html: str) -> dict:
    """`block`, a translation written back from the source block `source`,
    with the words `html` (the source's search text) marks as values put back:
    the source's words where they were, and each list of labels
    (`data-labels`) made afresh, `{label, value}` in the words' order, the
    translated words the labels; `data-switch` on."""
    out = deepcopy(block)
    made: dict[tuple, list] = {}
    for piece in pieces(html):
        if piece.labels is None:
            continue
        parent, key = _parent_and_key(out, piece.path)
        if not isinstance(key, int):
            raise ValueError(
                f"{'/'.join(piece.path)}: data-labels on a field that isn't a list item"
            )
        source_parent, _ = _parent_and_key(source, piece.path)
        label, value = parent[key], source_parent[key]
        parent[key] = value
        labels = made.setdefault(tuple(piece.labels), [])
        labels.append({"label": label, "value": value})
        if piece.switch is not None:
            _set(out, piece.switch, True)
    for path, labels in made.items():
        _set(out, list(path), labels)
    return out


def write_back(block: dict, html: str) -> dict:
    """A copy of `block` with each field in `html` written where its path
    says. `block` is the one being translated into: its slate gives each
    element what it holds besides its words. A path it lacks, or a slate
    element it doesn't have, raises."""
    out = deepcopy(block)
    for piece in pieces(html):
        if piece.format == "reference":
            continue
        parent, key = _parent_and_key(out, piece.path)
        if piece.format == "slate":
            parent[key] = _slate(piece.element, parent[key])
        elif piece.format == "text":
            parent[key] = piece.element.text_content()
        else:
            raise ValueError(f"{'/'.join(piece.path)}: format {piece.format!r}")
    return out
