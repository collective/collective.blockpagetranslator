"""Taking a machine translation over, and handing it back.

- **Take over:** the translation becomes manual. Machine translation never
  writes to it again, and it leaves the review list.
- **Hand back:** it is machine-translated again, its review flags cleared: the
  next run translates every block afresh, over the editor's wording.
- **Hand back one block:** that block is translated afresh on the next run;
  the others stay as they are.

`@machine-translation` on any page of a translation group gives each
language's status, and takes POSTs to change one (`take-over`, `hand-back`,
`hand-back-block`).
"""

from collective.blockpagetranslator import translate
from collective.blockpagetranslator.settings import machine_languages
from persistent.list import PersistentList
from persistent.mapping import PersistentMapping
from plone import api
from plone.app.multilingual.interfaces import ITranslationManager
from plone.restapi.deserializer import json_body
from plone.restapi.services import Service
from zope.annotation.interfaces import IAnnotations
from zope.interface import alsoProvides

import plone.protect.interfaces


MISSING = "missing"


def take_over(translation) -> None:
    """Machine translation never writes to `translation` again."""
    if translate.mode(translation) == translate.MANUAL:
        return  # a person's already
    # A language folder has no record until machine translation writes it.
    state = translate._state(translation)
    state["mode"] = translate.MANUAL
    state["review"] = PersistentList()


def hand_back(translation) -> None:
    """Machine-translate `translation` again, every block afresh."""
    IAnnotations(translation)[translate.ANNOTATION] = PersistentMapping(
        mode=translate.MACHINE, records=PersistentMapping(), review=PersistentList()
    )


def hand_back_block(translation, key: str) -> None:
    """Translate the block `key` afresh on the next run; the rest stay."""
    if translate.mode(translation) != translate.MACHINE:
        raise ValueError("a manual translation: hand it back first")
    state = IAnnotations(translation)[translate.ANNOTATION]
    if key in state["review"]:
        state["review"].remove(key)
    state["records"].pop(key, None)


def _source(page):
    """The page of `page`'s translation group in the site's default language."""
    default = api.portal.get_registry_record("plone.default_language")
    manager = ITranslationManager(page)
    if not manager.has_translation(default):
        raise LookupError(f"{page.absolute_url_path()} has no {default!r} page")
    return manager.get_translation(default)


def status(page) -> dict[str, dict]:
    """Each language of `page`'s group but the default: whether it is
    machine-translated, `manual`, or `missing`; the blocks an editor corrected;
    whether machine translation has changes to make."""
    source = _source(page)
    manager = ITranslationManager(source)
    default = api.portal.get_registry_record("plone.default_language")
    machine = set(machine_languages())
    out = {}
    for language in api.portal.get_registry_record("plone.available_languages"):
        if language == default:
            continue
        if not manager.has_translation(language):
            out[language] = {"status": MISSING, "machine": language in machine}
            continue
        translation = manager.get_translation(language)
        current = translate.mode(translation)
        out[language] = {
            "status": current,
            "machine": language in machine,
            "review": translate.needs_review(translation)
            if current == translate.MACHINE
            else [],
            "stale": current == translate.MACHINE
            and bool(translate.plan(source, language).texts),
            "@id": translation.absolute_url(),
        }
    return out


class Get(Service):
    def reply(self):
        return {"languages": status(self.context)}


class Post(Service):
    ACTIONS = ("take-over", "hand-back", "hand-back-block")

    def reply(self):
        data = json_body(self.request)
        action, language = data.get("action"), data.get("language")
        if action not in self.ACTIONS:
            self.request.response.setStatus(400)
            return {"error": f"action: one of {', '.join(self.ACTIONS)}"}
        manager = ITranslationManager(_source(self.context))
        if not language or not manager.has_translation(language):
            self.request.response.setStatus(400)
            return {"error": f"no {language!r} translation"}
        alsoProvides(self.request, plone.protect.interfaces.IDisableCSRFProtection)
        translation = manager.get_translation(language)
        if action == "take-over":
            take_over(translation)
        elif action == "hand-back":
            hand_back(translation)
        else:
            block = data.get("block")
            if not block:
                self.request.response.setStatus(400)
                return {"error": "hand-back-block needs the block"}
            hand_back_block(translation, block)
        return {"languages": status(self.context)}
