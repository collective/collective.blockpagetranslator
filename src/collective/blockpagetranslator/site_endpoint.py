"""The site's machine languages, in plone.restapi's `@site`.

An editor's admin offers to create a translation only in a language people
translate, since the package makes a machine language's itself; it reads
which they are from `@site` as it starts. The registry record is
Manager-only (`@registry`), and `@site` is public: which languages are
machine-translated is no secret.

As the package itself reads them (languages.py, sweep.py): none while machine
translation is off, and never the default language. `@site` is read on every
page, so a translator setting that can't be read is logged and gives none.
"""

from collective.blockpagetranslator.settings import MACHINE_LANGUAGES
from collective.blockpagetranslator.settings import installed
from collective.blockpagetranslator.settings import machine_languages
from collective.blockpagetranslator.settings import translator
from plone import api
from plone.restapi.interfaces import ISiteEndpointExpander
from zope.component import adapter
from zope.interface import implementer
from zope.interface import Interface

import logging


logger = logging.getLogger("collective.blockpagetranslator")


@adapter(Interface, Interface)
@implementer(ISiteEndpointExpander)
class MachineLanguages:
    def __init__(self, context, request):
        self.context = context
        self.request = request

    def __call__(self, data):
        if installed():
            data[MACHINE_LANGUAGES] = _machine_languages()


def _machine_languages() -> list[str]:
    try:
        if translator() is None:
            return []
    except KeyError:
        logger.exception("@site: machine translation is off")
        return []
    default = api.portal.get_registry_record("plone.default_language")
    return [code for code in machine_languages() if code != default]
