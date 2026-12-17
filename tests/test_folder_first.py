"""What is in a folder is translated only into the folder's translation once
that is written: never into one made empty on the way, with its source's id.
Naming that folder later (translated_ids) would move everything in it, in one
transaction, in every language at once. The sweep goes breadth first, so a
folder comes before what is in it; one whose translation failed holds back
what is in it, which stays stale until the folder is done."""

from collective.blockpagetranslator import page_translation
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator import translators
from collective.blockpagetranslator.settings import TRANSLATED_IDS
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import time
import transaction


@pytest.fixture
def site(multilingual_functional, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    # Made as an import makes them: no save translates them.
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    api.portal.set_registry_record(TRANSLATED_IDS, ["fr"])
    folder = api.content.create(portal["en"], "Document", id="reports", title="Reports")
    for n in range(3):
        api.content.create(folder, "Document", id=f"report-{n}", title=f"Report {n}")
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()
    return portal


def site_path(portal) -> str:
    return "/".join(portal.getPhysicalPath())


def fr(obj):
    transaction.begin()  # see what was committed
    return translate.translation_of(obj, "fr")


def where(obj) -> str:
    return "/".join(obj.getPhysicalPath()[2:])


def test_a_page_waits_for_its_folder(site):
    report = site["en"]["reports"]["report-0"]
    reports = page_translation.translate_page(
        site_path(site), report.UID(), deadline=time.monotonic() + 30, retry=False
    )
    assert reports == {}
    assert fr(site["en"]["reports"]) is None
    assert fr(report) is None
    assert report.UID() in [uid for _, uid in sweep.stale_pages(site)]


def test_the_sweep_names_the_folder_before_anything_goes_in_it(site):
    sweep.batch(site_path(site), seconds=30)
    folder = fr(site["en"]["reports"])
    assert where(folder) == "fr/fr-reports"
    assert where(fr(site["en"]["reports"]["report-0"])) == ("fr/fr-reports/fr-report-0")


def test_a_folder_that_failed_holds_back_what_is_in_it(site, monkeypatch):
    def refusing(htmls, source, target):
        if any("Reports" in html for html in htmls):
            raise RuntimeError("refused")
        return translators.stub(htmls, source, target)

    refusing.free = True
    monkeypatch.setitem(translators.TRANSLATORS, "stub", refusing)
    sweep.batch(site_path(site), seconds=30)
    assert fr(site["en"]["reports"]) is None
    assert all(fr(site["en"]["reports"][f"report-{n}"]) is None for n in range(3))

    monkeypatch.setitem(translators.TRANSLATORS, "stub", translators.stub)
    sweep.batch(site_path(site), seconds=30)
    assert where(fr(site["en"]["reports"])) == "fr/fr-reports"
    assert where(fr(site["en"]["reports"]["report-2"])) == ("fr/fr-reports/fr-report-2")
