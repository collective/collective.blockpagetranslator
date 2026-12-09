"""A page's settings are the same in every language; only its words are
translated.

plone.app.multilingual makes a translation as a new item of the same type and
copies to it only the fields marked language independent, and keeps those the
same in every language when any of them changes (its own `dx/subscriber.py`).
Out of the box it marks an event's start and end and nothing else, so a
translation was made with none of its source's settings: no publishing dates,
shown in the navigation when its source is excluded, no subjects, table of
contents, lead image or authors.

Each field here is a setting, not words, marked as plone.app.multilingual marks
its own (`dx/languageindependent.py`). A site marks its own types' fields the
same way, beside the fields: plone.app.multilingual's `languageindependent`
schema directive, or `lingua:independent` in a model.

Related items are left out: a relation points at a page, which in another
language is that page's translation, not the same page.
"""

from plone.app.contenttypes.behaviors.leadimage import ILeadImageBehavior
from plone.app.contenttypes.behaviors.tableofcontents import ITableOfContents
from plone.app.dexterity.behaviors.exclfromnav import IExcludeFromNavigation
from plone.app.dexterity.behaviors.metadata import ICategorization
from plone.app.dexterity.behaviors.metadata import IOwnership
from plone.app.dexterity.behaviors.metadata import IPublication
from plone.app.dexterity.behaviors.nextprevious import INextPreviousToggle
from plone.app.multilingual.dx.interfaces import ILanguageIndependentField
from plone.app.versioningbehavior.behaviors import IVersionable
from zope.interface import alsoProvides

FIELDS = (
    (IPublication, "effective"),
    (IPublication, "expires"),
    (IExcludeFromNavigation, "exclude_from_nav"),
    (ICategorization, "subjects"),
    (ITableOfContents, "table_of_contents"),
    (ILeadImageBehavior, "image"),
    (INextPreviousToggle, "nextPreviousEnabled"),
    (IVersionable, "versioning_enabled"),
    (IOwnership, "creators"),
    (IOwnership, "contributors"),
)

for schema, name in FIELDS:
    alsoProvides(schema[name], ILanguageIndependentField)
