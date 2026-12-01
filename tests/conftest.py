"""A Plone site for the tests: plone.restapi (whose blocks indexer the package
overrides), plone.volto (pages with blocks) and the package, its overrides
loaded as Plone loads an add-on's."""

from plone.app.contenttypes.testing import PLONE_APP_CONTENTTYPES_FIXTURE
from plone.app.testing import applyProfile
from plone.app.testing import IntegrationTesting
from plone.app.testing import PloneSandboxLayer
from pytest_plone import fixtures_factory
from zope.configuration import xmlconfig


class Layer(PloneSandboxLayer):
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

INTEGRATION_TESTING = IntegrationTesting(
    bases=(FIXTURE,), name="BlockPageTranslator:IntegrationTesting"
)

pytest_plugins = ["pytest_plone"]

globals().update(fixtures_factory(((INTEGRATION_TESTING, "integration"),)))
