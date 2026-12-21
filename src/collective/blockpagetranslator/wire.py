"""What is sent to a translator that bills by the character, and its answer
made into a block's HTML again (block_html's format).

Google bills every character sent, markup included. Most of a block's markup
says where each translated piece goes back, which this package knows from the
block's own HTML, not the translator: so it stays here.

- A block's fields: with one field to translate, its contents alone; with
  more, each in `<div i=N>`, N its position among the block's fields. The
  field's own element (`data-field`, `data-format`) is put back from the
  block's HTML.
- A field marked translate="no" isn't sent (it would be billed, not
  translated): it is put back as it is. A block with none to translate sends
  nothing.
- In rich text, `data-slate="N"` is sent as `s=N` and `data-slate-leaf="N"` as
  `l=N`. A field's first element is always its value's element 0, so its
  marker isn't sent: the field's top element the answer leaves unmarked is
  given it back.

The elements that hold the words, and every other attribute, are sent as
they are: they are the translator's to keep. HTML already using `s`, `l` or
`i` is refused, as it would be taken for a marker.
"""

from collections.abc import Callable
from collective.blockpagetranslator import block_html
from html import escape
from lxml import html as lxml_html

import re


_SHORT = {"data-slate": "s", "data-slate-leaf": "l"}
_LONG = {short: name for name, short in _SHORT.items()}
_FIELD_NUMBER = "i"
_TAG = re.compile(r"<[^>]+>")
_QUOTED_NUMBER = re.compile(r'\s(s|l|i)="(\d+)"')


def _unquote(sent: str) -> str:
    """`s="1"` as `s=1`, inside tags only: words are left as they are."""
    return _TAG.sub(lambda tag: _QUOTED_NUMBER.sub(r" \1=\2", tag.group(0)), sent)


def _inner(element) -> str:
    text = escape(element.text, quote=False) if element.text else ""
    return text + "".join(
        lxml_html.tostring(child, encoding="unicode") for child in element
    )


def _to_send(pieces: list) -> list[int]:
    return [
        index
        for index, piece in enumerate(pieces)
        if piece.element.get("translate") != "no"
    ]


def _compact_field(piece) -> str:
    element = piece.element
    for node in element.iterdescendants():
        for short in (*_LONG, _FIELD_NUMBER):
            if short in node.attrib:
                raise ValueError(
                    f"{short}= in a field's HTML would be taken for a marker: "
                    f"{lxml_html.tostring(node, encoding='unicode')!r}"
                )
        for name, short in _SHORT.items():
            value = node.attrib.pop(name, None)
            if value is None:
                continue
            if not (name == "data-slate" and value == "0"):
                node.set(short, value)
    return _unquote(_inner(element))


def compact(html: str) -> str:
    """What to send for a block's HTML (block_html.fields_html)."""
    pieces = block_html.pieces(html)
    sent = _to_send(pieces)
    if len(sent) == 1:
        return _compact_field(pieces[sent[0]])
    return "".join(
        f"<div {_FIELD_NUMBER}={index}>{_compact_field(pieces[index])}</div>"
        for index in sent
    )


def size(html: str) -> int:
    """The characters sent for a block's HTML."""
    return len(compact(html))


def _answered(answer: str, sent: list[int]) -> dict[int, str]:
    """Each sent field's translated contents, by its position."""
    if len(sent) == 1:
        return {sent[0]: answer}
    found: dict[int, str] = {}
    for part in lxml_html.fragments_fromstring(answer) if answer.strip() else []:
        if isinstance(part, str):
            if part.strip():
                raise ValueError(f"words outside the fields of an answer: {part!r}")
            continue
        number = part.get(_FIELD_NUMBER)
        if part.tag != "div" or number is None or not number.isdigit():
            raise ValueError(
                f"an answer's part that is no field: "
                f"{lxml_html.tostring(part, encoding='unicode')!r}"
            )
        found[int(number)] = _inner(part)
        if part.tail and part.tail.strip():
            raise ValueError(f"words outside the fields of an answer: {part.tail!r}")
    if sorted(found) != sent:
        raise ValueError(f"an answer with fields {sorted(found)}, sent {sent}")
    return found


def _expand_field(piece, contents: str) -> str:
    holder = lxml_html.fragment_fromstring(contents, create_parent="div")
    for node in holder.iterdescendants():
        for short, name in _LONG.items():
            value = node.attrib.pop(short, None)
            if value is not None:
                node.set(name, value)
    if piece.format == "slate":
        unmarked = [child for child in holder if child.get("data-slate") is None]
        if len(unmarked) == 1:
            unmarked[0].set("data-slate", "0")
    holder.tag = piece.element.tag
    holder.attrib.update(piece.element.attrib)
    return lxml_html.tostring(holder, encoding="unicode")


def expand(answer: str, html: str) -> str:
    """The block's HTML, its fields' words `answer`'s: the translation of
    `compact(html)`. An answer whose fields aren't the ones sent raises."""
    pieces = block_html.pieces(html)
    sent = _to_send(pieces)
    answered = _answered(answer, sent) if sent else {}
    return "".join(
        _expand_field(piece, answered[index])
        if index in answered
        else lxml_html.tostring(piece.element, encoding="unicode", with_tail=False)
        for index, piece in enumerate(pieces)
    )


Translator = Callable[[list[str], str, str], list[str]]


def compacting(translator: Translator) -> Translator:
    """`translator`, sent each block's compact HTML (a block with nothing to
    translate isn't sent), answering each block's HTML."""

    def translate(htmls: list[str], source: str, target: str) -> list[str]:
        compacted = [compact(html) for html in htmls]
        to_send = [index for index, sent in enumerate(compacted) if sent]
        answers = dict(
            zip(
                to_send,
                translator([compacted[i] for i in to_send], source, target)
                if to_send
                else [],
                strict=True,
            )
        )
        return [
            expand(answers.get(index, ""), html) for index, html in enumerate(htmls)
        ]

    # A free translator (the stub) stays free: budget.is_free.
    translate.free = getattr(translator, "free", False)
    # And says which languages it knows (page_translation), if it can.
    translate.knows = getattr(translator, "knows", None)
    return translate
