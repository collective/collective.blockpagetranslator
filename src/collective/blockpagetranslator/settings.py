"""A site's settings, in its registry (profiles/default/registry.xml).

A site without the package's profile has none: machine translation is off
there. Google's key is plone.app.multilingual's own record ("Google
Translation API Key" in its control panel), so a site has one place for it.
The environment holds only what is the process's: the sweep's timer
(timer.py) and Google's URL for tests (translators.py).
"""

from collective.blockpagetranslator.translators import TRANSLATORS
from functools import partial
from plone.registry.interfaces import IRegistry
from zope.component import queryUtility

import logging


logger = logging.getLogger("collective.blockpagetranslator")

PREFIX = "collective.blockpagetranslator"
TRANSLATOR = f"{PREFIX}.translator"
MACHINE_LANGUAGES = f"{PREFIX}.machine_languages"
GOOGLE_KEY = "plone.google_translation_key"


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
    A name that is no translator raises. Google with no key is off, and says
    so: a key pasted later turns it on, with nothing else to change. Read in
    the site (a translator runs in a thread without one)."""
    registry = _registry()
    name = registry[TRANSLATOR] if registry is not None else None
    if not name:
        return None
    if name not in TRANSLATORS:
        raise KeyError(f"{TRANSLATOR}={name!r}: not one of {sorted(TRANSLATORS)}")
    if name == "google":
        key = (registry.get(GOOGLE_KEY) or "").strip()
        if not key:
            logger.warning(
                "%s is google, but %s is empty: machine translation is off",
                TRANSLATOR,
                GOOGLE_KEY,
            )
            return None
        return partial(TRANSLATORS[name], key=key)
    return TRANSLATORS[name]


def machine_languages() -> list[str]:
    """The languages pages are machine-translated into."""
    registry = _registry()
    return list(registry[MACHINE_LANGUAGES] or []) if registry is not None else []
