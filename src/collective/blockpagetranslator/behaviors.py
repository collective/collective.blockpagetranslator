"""The record machine translation keeps on a translation's own fields.

A translated block records where it came from on the block itself, as an
editor's Translate can (`@canonical`, and `@translation`: `{fingerprint,
by}`; translate.py).
A page's own title and description aren't blocks, so their record is this
field: for each, the fingerprint of the source text it was translated from
and of the text written. It is hidden from the edit form, and goes wherever
the page goes (plone.restapi, an export and an import), so an import never
leaves a person's title to be overwritten.

A translation's record also holds its source's uid (`source_uid`): the
translation group says which page a translation is of, but the group is the
catalog's, and an import can leave it wrong (follow.remove_orphans).

A translation's record also holds the id machine translation gave it (`id`):
one still with that id when its title is first translated is named from it,
if the site asks (settings.translated_ids); one a person renamed is not.

A folder's record can also hold a setting for its contents: `keep_ids`, so
every translation of an item in it has the item's id (ids.py).
"""

from plone.autoform import directives
from plone.autoform.interfaces import IFormFieldProvider
from plone.schema import JSONField
from plone.supermodel import model
from zope.interface import provider

import json


FIELD = "machine_translation"

# {"title": {"source": fingerprint, "written": fingerprint}, "description": …,
#  "source_uid": "…", "id": "…", "keep_ids": true}
KEEP_IDS = "keep_ids"
SOURCE_UID = "source_uid"
ID = "id"
RECORD_SCHEMA = json.dumps({
    "type": "object",
    "properties": {
        KEEP_IDS: {"type": "boolean"},
        SOURCE_UID: {"type": "string"},
        ID: {"type": "string"},
        # What machine translation last wrote as related items (intids):
        # related.py.
        "related_items": {"type": "array", "items": {"type": "integer"}},
    },
    "additionalProperties": {
        "type": "object",
        "properties": {
            "source": {"type": "string"},
            "written": {"type": "string"},
        },
        "required": ["source", "written"],
        "additionalProperties": False,
    },
})


@provider(IFormFieldProvider)
class IMachineTranslation(model.Schema):
    """Machine translation's record of a translation's own fields."""

    directives.omitted(FIELD)
    machine_translation = JSONField(
        title="Machine translation",
        description=(
            "What machine translation wrote into this page's own fields, and "
            "from what; the page it translates; the id it gave the page; "
            "and whether translations of "
            "the items in it keep their ids."
        ),
        schema=RECORD_SCHEMA,
        default={},
        required=False,
    )
