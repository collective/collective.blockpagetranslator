"""A site's settings, in its registry (profiles/default/registry.xml).

A site without the package's profile has none: machine translation is off
there. The environment holds only what is the process's: the sweep's token
(BLOCKPAGETRANSLATOR_SWEEP_TOKEN, sweep.py).
"""

from collective.blockpagetranslator.translators import TRANSLATORS
from plone.registry.interfaces import IRegistry
from zope.component import queryUtility


PREFIX = "collective.blockpagetranslator"
TRANSLATOR = f"{PREFIX}.translator"
MACHINE_LANGUAGES = f"{PREFIX}.machine_languages"
TRANSLATED_IDS = f"{PREFIX}.translated_ids"


def _registry():
    """The site's registry if the package is installed there. None where
    there is no site registry (a Plone site being created: its own added
    event comes before its registry) or no settings: machine translation is
    off there."""
    registry = queryUtility(IRegistry)
    if registry is None:
        return None
    return registry if TRANSLATOR in registry else None


def installed() -> bool:
    """The package's profile is installed on the current site."""
    return _registry() is not None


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


def translated_ids() -> list[str]:
    """The languages whose machine translations are named from their
    translated titles (translate.py); the others keep their source's id."""
    registry = _registry()
    return list(registry[TRANSLATED_IDS] or []) if registry is not None else []
