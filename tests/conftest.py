"""A Plone site for the tests: plone.restapi (whose blocks indexer the package
overrides), plone.volto (pages with blocks) and the package, its overrides
loaded as Plone loads an add-on's."""

from plone.app.contenttypes.testing import PLONE_APP_CONTENTTYPES_FIXTURE
from plone.app.testing import applyProfile
from plone.app.testing import IntegrationTesting
from plone.app.testing import PloneSandboxLayer
from plone.app.testing import FunctionalTesting
from plone.testing.zope import WSGI_SERVER_FIXTURE
from pytest_plone import fixtures_factory
from zope.configuration import xmlconfig

import building


class SiteLayer(PloneSandboxLayer):
    def setUp(self):
        with building.a_site():
            super().setUp()


class Layer(SiteLayer):
    defaultBases = (PLONE_APP_CONTENTTYPES_FIXTURE,)

    def setUpZope(self, app, configurationContext):
        import collective.blockpagetranslator
        import plone.restapi
        import plone.volto

        self.loadZCML(package=plone.restapi)
        self.loadZCML(package=plone.volto)
        self.loadZCML(package=collective.blockpagetranslator)
        xmlconfig.includeOverrides(
            configurationContext,
            "overrides.zcml",
            package=collective.blockpagetranslator,
        )
        configurationContext.execute_actions()

    def setUpPloneSite(self, portal):
        applyProfile(portal, "plone.volto:default")


FIXTURE = Layer()


class MultilingualLayer(SiteLayer):
    """The site in English and French, with plone.app.multilingual's setup."""

    defaultBases = (FIXTURE,)

    def setUpZope(self, app, configurationContext):
        import plone.app.multilingual

        self.loadZCML(package=plone.app.multilingual)

    def setUpPloneSite(self, portal):
        from plone import api
        from plone.app.multilingual.browser.setup import SetupMultilingualSite

        api.portal.set_registry_record("plone.available_languages", ["en", "fr", "de"])
        api.portal.set_registry_record("plone.default_language", "en")
        applyProfile(portal, "plone.app.multilingual:default")
        SetupMultilingualSite().setupSite(portal)
        applyProfile(portal, "collective.blockpagetranslator:default")
        # Machine-translated into French; German is translated by people.
        api.portal.set_registry_record(
            "collective.blockpagetranslator.machine_languages", ["fr"]
        )
        api.portal.set_registry_record(
            "collective.blockpagetranslator.translator", "stub"
        )


MULTILINGUAL = MultilingualLayer()

INTEGRATION_TESTING = IntegrationTesting(
    bases=(FIXTURE,), name="BlockPageTranslator:IntegrationTesting"
)

pytest_plugins = ["pytest_plone"]

MULTILINGUAL_TESTING = IntegrationTesting(
    bases=(MULTILINGUAL,), name="BlockPageTranslator:MultilingualTesting"
)

MULTILINGUAL_FUNCTIONAL = FunctionalTesting(
    bases=(MULTILINGUAL,), name="BlockPageTranslator:MultilingualFunctional"
)

# The site over HTTP, on a server the tests run (the sweep's chain of
# requests, chain.py).
MULTILINGUAL_SERVER = FunctionalTesting(
    bases=(MULTILINGUAL, WSGI_SERVER_FIXTURE),
    name="BlockPageTranslator:MultilingualServer",
)

globals().update(
    fixtures_factory((
        (INTEGRATION_TESTING, "integration"),
        (MULTILINGUAL_TESTING, "multilingual"),
        (MULTILINGUAL_FUNCTIONAL, "multilingual_functional"),
        (MULTILINGUAL_SERVER, "multilingual_server"),
    ))
)
