"""A language is shown when it is ready.

Each language's folder (plone.app.multilingual's LRF) follows the language
workflow (profiles/default/workflows): translating, published or private.
Visitors see only a published one, so a frontend that lists the languages
whose folders a visitor sees lists only those.

A language added to the site starts translating: plone.app.multilingual
publishes a new language's folder only by a transition called `publish`, and
this workflow has none. The sweep shows a translating machine language once
every source page has a translation in it (show_ready); a language people
translate, an editor shows. A private language, one an editor hid, is never
shown by the sweep. "Translate again" puts a shown language back to
translating, as when its translations are to be made again.
"""

from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import translator
from DateTime import DateTime
from plone import api
from plone.app.multilingual.interfaces import ITranslatable
from plone.base.interfaces import ILanguage
from plone.restapi.behaviors import IBlocks

import logging


logger = logging.getLogger(__name__)

PROFILE = "profile-collective.blockpagetranslator:default"
WORKFLOW = "blockpagetranslator_language_workflow"
LANGUAGE_ROOT = "LRF"
TRANSLATING = "translating"
STATES = ("translating", "published", "private")


def _language_folders(site) -> list:
    return [
        brain._unrestrictedGetObject()
        for brain in site.portal_catalog.unrestrictedSearchResults(
            portal_type=LANGUAGE_ROOT
        )
    ]


def _last_state(folder) -> str:
    """The folder's state under whichever workflow last moved it: published
    stays published, any state of ours stays, any other (an editor's
    retract, a review) is private. A folder no workflow ever moved was seen
    by visitors: published."""
    entries = [
        entry
        for history in (getattr(folder, "workflow_history", None) or {}).values()
        for entry in history
        if entry.get("review_state")
    ]
    if not entries:
        return "published"
    state = max(entries, key=lambda entry: entry["time"])["review_state"]
    return state if state in STATES else "private"


def use_language_workflow(context) -> None:
    """On install (after the profile binds the workflow) and as the
    1004 → 1005 upgrade: each language's folder follows the language
    workflow, in the state it had, so a shown language stays shown."""
    site = api.portal.get()
    setup = api.portal.get_tool("portal_setup")
    setup.runImportStepFromProfile(PROFILE, "workflow")
    wftool = api.portal.get_tool("portal_workflow")
    workflow = wftool[WORKFLOW]
    for folder in _language_folders(site):
        state = _last_state(folder)
        wftool.setStatusOf(
            WORKFLOW,
            folder,
            {
                "review_state": state,
                "action": None,
                "actor": "",
                "comments": "Follows the language workflow",
                "time": DateTime(),
            },
        )
        workflow.updateRoleMappingsFor(folder)
        folder.reindexObject(idxs=["review_state", "allowedRolesAndUsers"])
        logger.info("/%s: language folder %s", folder.getId(), state)


def _complete(site, default: str, language: str) -> bool:
    """Whether every source page (blocks, translatable, in the default
    language's folder) has a translation in `language`, by search."""
    catalog = site.portal_catalog
    groups = {
        brain.TranslationGroup
        for brain in catalog.unrestrictedSearchResults(
            path="/".join(site[default].getPhysicalPath()),
            Language=default,
            object_provides={
                "query": [IBlocks.__identifier__, ITranslatable.__identifier__],
                "operator": "and",
            },
        )
        if brain.portal_type != LANGUAGE_ROOT
    }
    if not groups:
        return True
    translated = {
        brain.TranslationGroup
        for brain in catalog.unrestrictedSearchResults(
            TranslationGroup=sorted(groups), Language=language
        )
    }
    return groups <= translated


def show_ready(site) -> list[str]:
    """Shows each translating language that is ready: the default language
    (its pages are the sources), and a machine language every source page
    has a translation in. Returns their codes. A language people translate
    waits for an editor; a private one is never shown here."""
    default = api.portal.get_registry_record("plone.default_language")
    machine = machine_languages() if translator() is not None else []
    wftool = api.portal.get_tool("portal_workflow")
    shown = []
    for folder in _language_folders(site):
        if wftool.getInfoFor(folder, "review_state", None) != TRANSLATING:
            continue
        code = ILanguage(folder).get_language()
        if code == default or (code in machine and _complete(site, default, code)):
            wftool.doActionFor(folder, "show")
            shown.append(code)
            logger.info("language %s is translated: shown", code)
    return shown
