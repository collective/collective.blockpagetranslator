"""The record machine translation keeps on a translation's own fields.

A translated block records where it came from on the block itself, as Inka
does (`@canonical`, and `@translation`: `{fingerprint, by}`; translate.py).
A page's own title and description aren't blocks, so their record is this
field: for each, the fingerprint of the source text it was translated from
and of the text written. It is hidden from the edit form, and goes wherever
the page goes (plone.restapi, an export and an import), so an import never
leaves a person's title to be overwritten.
"""

from plone.autoform import directives
from plone.autoform.interfaces import IFormFieldProvider
from plone.schema import JSONField
from plone.supermodel import model
from zope.interface import provider

import json


FIELD = "machine_translation"

# {"title": {"source": fingerprint, "written": fingerprint}, "description": …}
RECORD_SCHEMA = json.dumps({
    "type": "object",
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
            "What machine translation wrote into this page's own fields, and from what."
        ),
        schema=RECORD_SCHEMA,
        default={},
        required=False,
    )
