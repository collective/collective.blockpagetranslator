"""The record of a translation's own fields (behaviors.py) goes on every type
whose pages have blocks: a translation is of its source's type, and machine
translation writes the record into it."""

from plone import api


BEHAVIOR = "collective.blockpagetranslator.machine_translation"
BLOCKS = "volto.blocks"


def add_record_behavior(context) -> None:
    """On install (the profile's post handler) and as the 1000 → 1001 upgrade.
    A type added later with blocks needs the behavior too; machine translation
    refuses to write into one without it."""
    for fti in api.portal.get_tool("portal_types").listTypeInfo():
        behaviors = list(getattr(fti, "behaviors", ()) or ())
        if BLOCKS in behaviors and BEHAVIOR not in behaviors:
            # As the types control panel changes it, so the type's schema
            # is read again.
            fti.manage_changeProperties(behaviors=(*behaviors, BEHAVIOR))
