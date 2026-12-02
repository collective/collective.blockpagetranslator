"""Seed the local harness's site (zconsole, by `make dev-seed`).

A Plone site in English and French, machine-translated into French with the
stub translator, holding:

- 30 English pages under /en, each with a text block and a card whose
  searchableText is HTML that marks each field; every fifth page holds a
  section, a container block with a card of its own inside;
- one English page left at the site root, outside /en, which must never be
  translated.

Made with machine translation off, as an import makes them, so the sweep is
what finds them. Recreates the site each run.
"""

from AccessControl.SecurityManagement import newSecurityManager
from AccessControl.SpecialUsers import system as system_user
from plone import api
from plone.app.multilingual.browser.setup import SetupMultilingualSite
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.base.interfaces import ILanguage
from Products.CMFPlone.factory import addPloneSite
from Testing.makerequest import makerequest
from zope.component.hooks import setSite
from zope.globalrequest import setRequest
from zope.interface import alsoProvides

import transaction


SITE = "Plone"
PAGES = 30


def card(title):
    return {"@type": "teaser", "title": title, "searchableText": f'<div data-field="title">{title}</div>'}


def text(words):
    return {
        "@type": "slate",
        "value": [{"type": "p", "children": [{"text": words}]}],
        "searchableText": f'<div data-field="value" data-format="slate"><p data-slate="0">{words}</p></div>',
    }


app = makerequest(globals()["app"])
setRequest(app.REQUEST)
newSecurityManager(None, system_user)
if SITE in app.objectIds():
    app.manage_delObjects([SITE])
site = addPloneSite(
    app, SITE, title="Harness", setup_content=False, extension_ids=["plone.volto:default"]
)
setSite(site)
api.portal.set_registry_record("plone.available_languages", ["en", "fr"])
api.portal.set_registry_record("plone.default_language", "en")
site.portal_setup.runAllImportStepsFromProfile("profile-plone.app.multilingual:default")
SetupMultilingualSite().setupSite(site)
site.portal_setup.runAllImportStepsFromProfile("profile-collective.blockpagetranslator:default")
# As a browser request is: plone.app.multilingual gives new content its
# folder's language only for a request with its layer.
alsoProvides(app.REQUEST, IPloneAppMultilingualInstalled)
api.portal.set_registry_record("collective.blockpagetranslator.machine_languages", ["fr"])
# Off while the pages are made, as an import makes them: no save translates
# them, and the sweep is what finds them. On at the end.
api.portal.set_registry_record("collective.blockpagetranslator.translator", "")

for n in range(PAGES):
    page = api.content.create(site["en"], "Document", id=f"page-{n}", title=f"Page {n}")
    blocks = {"t": text(f"Words of page {n}"), "c": card(f"Card {n}")}
    layout = ["t", "c"]
    if n % 5 == 0:
        blocks["s"] = {
            "@type": "section",
            "searchableText": f'<div data-field="heading">Section {n}</div>',
            "heading": f"Section {n}",
            "blocks": {"i": card(f"Inner {n}")},
            "blocks_layout": {"items": ["i"]},
        }
        layout.append("s")
    page.blocks = blocks
    page.blocks_layout = {"items": layout}
    api.content.transition(page, to_state="published")
    page.reindexObject()

stray = api.content.create(site, "Document", id="stray", title="Stray")
ILanguage(stray).set_language("en")
stray.blocks = {"c": card("Stray")}
stray.blocks_layout = {"items": ["c"]}
stray.reindexObject()
api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
transaction.commit()
languages = {ILanguage(site["en"][f"page-{n}"]).get_language() for n in range(PAGES)}
assert languages == {"en"}, f"the pages' languages: {languages}"
print(f"SEEDED /{SITE}: {PAGES} pages in /en, /stray at the root")
