"""Makes a translation of an item whatever types may be added.

plone.app.multilingual makes a translation as an editor adds an item, so a
type its container doesn't offer is refused: a Folder on a site made for Volto
(plone.volto turns the type off), where an import made the folders the site
has. The item is in the default language all the same, so it, and everything
in it, belongs in each language.
"""

from collective.blockpagetranslator.settings import installed
from plone import api
from plone.app.multilingual.factory import DefaultTranslationFactory
from plone.app.multilingual.interfaces import ITranslationCloner
from plone.app.multilingual.interfaces import ITranslationIdChooser
from plone.app.multilingual.interfaces import ITranslationLocator


class TranslationFactory(DefaultTranslationFactory):
    """plone.app.multilingual's, without asking whether the container offers
    the type. Whether the user may add one is still asked."""

    def __call__(self, language: str):
        if not installed():
            return super().__call__(language)
        parent = ITranslationLocator(self.context)(language)
        fti = api.portal.get_tool("portal_types")[self.context.portal_type]
        translation = fti.constructInstance(
            parent,
            ITranslationIdChooser(self.context)(parent, language),
            language=language,
        )
        ITranslationCloner(self.context)(translation)
        return translation
