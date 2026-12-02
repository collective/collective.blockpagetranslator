"""The blocks' text for the SearchableText index, with a block's
`searchableText` read as HTML when it holds markup.

plone.restapi indexes a block's `searchableText` as it is (its
`extract_text`, with a TODO to pass it through an HTML-to-text transform).
This package's source format is HTML that marks each field
(`<div data-field="title">…</div>`), so its tags and attribute names would be
indexed as words. Here such a value is read as text first; plain text, and
every other block, is indexed as plone.restapi indexes it.

Read as a person reads it: a block element or a line break parts words, any
other element runs on with the text around it, so a bold syllable or a link
stays inside its word (`un<u>believ</u>able`). Plone's html_to_text transform
joins only em, i, strong, b and font, and parts words at every other tag.

Registered in overrides.zcml in place of plone.restapi's extender, under its
name, until plone.restapi does this itself.
"""

from html.parser import HTMLParser
from plone.restapi.blocks import visit_blocks
from plone.restapi.indexers import BlocksSearchableTextExtender
from plone.restapi.indexers import extract_text
from plone.restapi.indexers import text_strip
from zope.globalrequest import getRequest

import re


MARKUP = re.compile(r"<[a-zA-Z/!]")


# The elements that part words: HTML's block-level elements, and br.
WORD_BREAKS = frozenset({
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "details",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "summary",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "ul",
})


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in WORD_BREAKS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in WORD_BREAKS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(html: str) -> str:
    """The words of `html`, as a person reads them."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    return " ".join("".join(parser.parts).split())


def block_text(block: dict, obj, request) -> str:
    text = block.get("searchableText", "")
    if text and MARKUP.search(text):
        block = {**block, "searchableText": html_to_text(text)}
    return extract_text(block, obj, request)


class HTMLBlocksSearchableTextExtender(BlocksSearchableTextExtender):
    def __call__(self) -> str:
        request = getRequest()
        return text_strip([
            block_text(block, self.context, request)
            for block in visit_blocks(self.context, self.context.blocks)
        ])
