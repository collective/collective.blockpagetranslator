"""Which of a type's fields hold words to translate.

A type's fields come from its schema and its behaviors (`iterSchemata`). A
plain text field, a `TextLine` or a `Text`, holds words: it is translated as
the title and description are (translate.py). A field marked language
independent is plone.app.multilingual's, copied the same into every language,
and never sent.

Some text fields aren't words: an identifier, an address, a rule. They are
marked `INotWords`, here for the ones Plone's own types have, and by a site for
its own, beside the field:

    alsoProvides(IMySchema["code"], INotWords)

A field of any other kind (a `URI`, an `ASCIILine`, a date, a choice, a
relation, a file) is never sent: only those two exact text types are words.

A link's address is text that isn't words, on a type whose schema is made from
a model file (plone.app.contenttypes' Link), so its field can't be marked
beside it: it is named in COPIED. It is copied into the translation, a link to
an item in the default language switched to that item's translation
(translate._copy_fields).
"""

from plone.app.event.dx.behaviors import IEventBasic
from plone.app.event.dx.behaviors import IEventContact
from plone.app.event.dx.behaviors import IEventRecurrence
from plone.app.multilingual.dx.interfaces import ILanguageIndependentField
from plone.app.versioningbehavior.behaviors import IVersionable
from plone.dexterity.utils import iterSchemata
from zope.interface import alsoProvides
from zope.interface import Interface
from zope.schema import Text
from zope.schema import TextLine


class INotWords(Interface):
    """A text field whose value isn't words to translate."""


# The text fields of Plone's own types that aren't words. An event's are its
# settings, the same in every language, so they're also marked language
# independent (copied). A save's change note and an event's calendar uid
# belong to the item they're on: neither sent nor copied.
NOT_WORDS = (
    (IEventRecurrence, "recurrence"),
    (IEventContact, "contact_email"),
    (IEventContact, "contact_phone"),
    (IEventContact, "event_url"),
    (IEventBasic, "sync_uid"),
    (IVersionable, "changeNote"),
)
SETTINGS = (
    (IEventRecurrence, "recurrence"),
    (IEventContact, "contact_email"),
    (IEventContact, "contact_phone"),
    (IEventContact, "event_url"),
)

for schema, name in NOT_WORDS:
    alsoProvides(schema[name], INotWords)
for schema, name in SETTINGS:
    alsoProvides(schema[name], ILanguageIndependentField)

# Fields copied into a translation, by name: a link's address.
COPIED = ("remoteUrl",)

WORDS = (TextLine, Text)
# Always first, and always words: the page's own title and description, which
# a type may have without a schema field (a site's own base class).
FIRST = ("title", "description")


def words(field) -> bool:
    """Whether `field` holds words to translate."""
    return (
        type(field) in WORDS
        and not field.readonly
        and not ILanguageIndependentField.providedBy(field)
        and not INotWords.providedBy(field)
    )


def text_fields(obj) -> list[str]:
    """The names of `obj`'s fields of words, the title and description
    first, then the rest in schema order."""
    names = list(FIRST)
    for schema in iterSchemata(obj):
        for name in schema.names():
            if name not in names and name not in COPIED and words(schema[name]):
                names.append(name)
    return names
