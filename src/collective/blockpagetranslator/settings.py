"""A site's settings, in its registry (profiles/default/registry.xml).

A site without the package's profile has none: machine translation is off
there. The environment holds only what is the process's: the queue
(HUEY_TASKQUEUE_URL) and its worker threads (HUEY_CONSUMER, HUEY_WORKERS).
"""

from collective.blockpagetranslator.translators import TRANSLATORS
from plone.registry.interfaces import IRegistry
from zope.component import getUtility


PREFIX = "collective.blockpagetranslator"
TRANSLATOR = f"{PREFIX}.translator"
MACHINE_LANGUAGES = f"{PREFIX}.machine_languages"


def _registry():
    registry = getUtility(IRegistry)
    # Not installed on this site: no settings, and so no machine translation.
    return registry if TRANSLATOR in registry else None


def translator():
    """The site's translator, or None when machine translation is off there.
    A name that is no translator raises."""
    registry = _registry()
    name = registry[TRANSLATOR] if registry is not None else None
    if not name:
        return None
    if name not in TRANSLATORS:
        raise KeyError(f"{TRANSLATOR}={name!r}: not one of {sorted(TRANSLATORS)}")
    return TRANSLATORS[name]


def machine_languages() -> list[str]:
    """The languages pages are machine-translated into."""
    registry = _registry()
    return list(registry[MACHINE_LANGUAGES] or []) if registry is not None else []
