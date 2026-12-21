"""A site's settings, in its registry (profiles/default/registry.xml).

A site without the package's profile has none: machine translation is off
there. Google's key is plone.app.multilingual's own record ("Google
Translation API Key" in its control panel), so a site has one place for it.
The environment holds only what is the process's: the sweep's chain
(chain.py) and Google's URL for tests (translators.py).
"""

from collective.blockpagetranslator import wire
from collective.blockpagetranslator.translators import KEYED
from collective.blockpagetranslator.translators import MODELS
from collective.blockpagetranslator.translators import TRANSLATORS
from functools import partial
from importlib.metadata import version
from plone.registry.interfaces import IRegistry
from zope.component import queryUtility

import logging


logger = logging.getLogger("collective.blockpagetranslator")

PREFIX = "collective.blockpagetranslator"
TRANSLATOR = f"{PREFIX}.translator"
MACHINE_LANGUAGES = f"{PREFIX}.machine_languages"
TRANSLATED_IDS = f"{PREFIX}.translated_ids"
SIMULTANEOUS_CALLS = f"{PREFIX}.simultaneous_calls"
GOOGLE_KEY = "plone.google_translation_key"
# This package's release: part of translator_id, so a new one tries again what
# the last couldn't translate.
VERSION = version("collective.blockpagetranslator")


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


class NoKey(LookupError):
    """The translator needs the site's key, and the site has none."""


def by_name(name: str):
    """The translator `name`, with the site's key if it needs one, sent
    only what translating needs (wire.py). A name that
    is no translator raises KeyError; Google with no key, NoKey. Read in the
    site (a translator runs in a thread without one)."""
    if name not in TRANSLATORS:
        raise KeyError(f"{name!r} is not one of {sorted(TRANSLATORS)}")
    if name in KEYED:
        registry = queryUtility(IRegistry)
        key = (
            (registry.get(GOOGLE_KEY) if registry is not None else None) or ""
        ).strip()
        if not key:
            raise NoKey(f"{GOOGLE_KEY} is empty")
        keyed = partial(TRANSLATORS[name], key=key)
        # A partial keeps none of its function's attributes (knows, free).
        keyed.knows = getattr(TRANSLATORS[name], "knows", None)
        keyed.free = getattr(TRANSLATORS[name], "free", False)
        chosen = wire.compacting(keyed)
    else:
        chosen = wire.compacting(TRANSLATORS[name])
    # What it gives up a translation as (translate.apply's `failed`).
    chosen.id = translator_id(name)
    return chosen


def translator():
    """The site's translator, or None when machine translation is off there.
    A name that is no translator raises. Google with no key is off, and says
    so: a key pasted later turns it on, with nothing else to change."""
    registry = _registry()
    name = registry[TRANSLATOR] if registry is not None else None
    if not name:
        return None
    try:
        return by_name(name)
    except KeyError as error:
        raise KeyError(f"{TRANSLATOR}: {error.args[0]}") from None
    except NoKey:
        logger.warning(
            "%s is google, but %s is empty: machine translation is off",
            TRANSLATOR,
            GOOGLE_KEY,
        )
        return None


def machine_languages() -> list[str]:
    """The languages pages are machine-translated into."""
    registry = _registry()
    return list(registry[MACHINE_LANGUAGES] or []) if registry is not None else []


def simultaneous_calls() -> int | None:
    """How many translator calls a process runs at once, every page and
    language together (page_translation); None, no limit. Read in the site."""
    registry = _registry()
    return (registry[SIMULTANEOUS_CALLS] or None) if registry is not None else None


def translated_ids() -> list[str]:
    """The languages whose machine translations are named from their
    translated titles (translate.py); the others keep their source's id."""
    registry = _registry()
    return list(registry[TRANSLATED_IDS] or []) if registry is not None else []


def translator_id(name: str | None = None) -> str:
    """Who machine-translates: the translator `name` (the site's unless
    given), the model it asks for, and this package's release. A translation
    it couldn't make is given up (translate.apply's `failed`) by this id, and
    tried again once the site's is another. Google gives no version of its
    models, only their names: a model improved behind the same name is tried
    again with translate_pages."""
    if name is None:
        registry = _registry()
        name = registry[TRANSLATOR] if registry is not None else None
        if not name:
            raise LookupError(f"{TRANSLATOR} is empty: no translator, so no id")
    return f"{name} {MODELS[name]} {VERSION}"
