"""The blocks' text for the SearchableText index, with a block's
`searchableText` read as HTML when it holds markup.

plone.restapi indexes a block's `searchableText` as it is (its
`extract_text`, with a TODO to pass it through an HTML-to-text transform).
This package's source format is HTML that marks each field
(`<div data-field="title">…</div>`), so its tags and attribute names would be
indexed as words. Here such a value goes through Plone's html_to_text
transform first; plain text, and every other block, is indexed as
plone.restapi indexes it.

Registered in overrides.zcml in place of plone.restapi's extender, under its
name, until plone.restapi does this itself.
"""

from plone import api
from plone.restapi.blocks import visit_blocks
from plone.restapi.indexers import BlocksSearchableTextExtender
from plone.restapi.indexers import extract_text
from plone.restapi.indexers import text_strip
from zope.globalrequest import getRequest

import re


MARKUP = re.compile(r"<[a-zA-Z/!]")


def html_to_text(html: str) -> str:
    transforms = api.portal.get_tool("portal_transforms")
    return transforms.convertTo("text/plain", html, mimetype="text/html").getData()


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
