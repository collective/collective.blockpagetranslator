"""When the items a page links to were last translated: the sweep's reason to
look at a translation whose source never changed.

Machine translation switches each link as it writes a translation
(translate._Links): to the item's translation in its language, or to the uid
that translation will have. An item it didn't translate then (a file before
files were translated, an item outside the language folders) keeps its link
to the default language's. The page linking to it never changes, so its
dates say its translation is current; but once the item is translated,
writing the translation now would switch the link. So a translation older
than the newest translation of an item its source links to is looked at
again (sweep._is_stale): follow.out_of_date compares what writing it now
would make, the links included, and the sweep writes it, or dates it
current when it is right.

The items a page links to are plone.app.linkintegrity's relations
(isReferencing), which an editor's save and an import record for the page.
"""

from DateTime import DateTime
from plone.app.multilingual.interfaces import ITranslatable
from plone.app.multilingual.interfaces import ITranslationManager
from plone.base.interfaces import ILanguage
from plone.uuid.interfaces import IUUID
from zc.relation.interfaces import ICatalog
from zope.component import getUtility
from zope.intid.interfaces import IIntIds


def _group(relation, default: str) -> str | None:
    """The translation group of the item `relation` links to, when it and
    the page linking are in the default language."""
    page, item = relation.from_object, relation.to_object
    if page is None or item is None or not ITranslatable.providedBy(item):
        return None
    if (
        ILanguage(page).get_language() != default
        or ILanguage(item).get_language() != default
    ):
        return None
    return ITranslationManager(item).tg


def _newest(site, groups_by_page: dict[str, set[str]], languages: list[str]) -> dict:
    """{page uid: {language: when an item it links to was last translated
    into it}}, from the catalog."""
    groups = sorted({group for found in groups_by_page.values() for group in found})
    made: dict[tuple[str, str], DateTime] = {}
    if groups:
        for brain in site.portal_catalog.unrestrictedSearchResults(
            TranslationGroup=groups, Language=languages
        ):
            made[(brain.TranslationGroup, brain.Language)] = brain.created
    newest = {}
    for uid, found in groups_by_page.items():
        for language in languages:
            dates = [
                made[(group, language)] for group in found if (group, language) in made
            ]
            if dates:
                newest.setdefault(uid, {})[language] = max(dates)
    return newest


def translated_since(site, default: str, languages: list[str]) -> dict:
    """{source uid: {language: when an item it links to was last translated
    into that language}}, for every source on the site that links to one."""
    groups_by_page: dict[str, set[str]] = {}
    for relation in getUtility(ICatalog).findRelations({
        "from_attribute": "isReferencing"
    }):
        group = _group(relation, default)
        if group is not None:
            groups_by_page.setdefault(IUUID(relation.from_object), set()).add(group)
    return _newest(site, groups_by_page, languages)


def translated_since_for(site, source, default: str, languages: list[str]) -> dict:
    """{language: when an item `source` links to was last translated into
    it}."""
    source_id = getUtility(IIntIds).queryId(source)
    if source_id is None:
        return {}
    groups = {
        group
        for relation in getUtility(ICatalog).findRelations({
            "from_id": source_id,
            "from_attribute": "isReferencing",
        })
        if (group := _group(relation, default)) is not None
    }
    return _newest(site, {IUUID(source): groups}, languages).get(IUUID(source), {})
