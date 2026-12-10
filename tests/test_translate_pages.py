"""Translating named pages from a shell (`translate-pages`): a few pages with
a real translator while the site's stays the stub, to check it on real
content before paying for a whole site.

The named pages are translated with the named translator, whatever the
site's setting, the machine-written blocks again too (a stub's French is
up to date by its fingerprints); a person's blocks are still theirs. The
characters are counted before anything is sent, and a run over the cap
sends nothing.
"""

from collective.blockpagetranslator import keepalive
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate_pages
from collective.blockpagetranslator import translators
from collective.blockpagetranslator.fake_google import FakeGoogle
from collective.blockpagetranslator.page_translation import in_site
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from zope.interface import alsoProvides

import pytest
import threading
import time
import transaction
import translated


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


class Recording:
    """A translator that records what it is sent: `<target>~` before each
    field's words."""

    def __init__(self):
        self.calls = []

    def __call__(self, htmls, source, target):
        self.calls.append((list(htmls), source, target))
        return translators.mark(htmls, f"{target}~")

    def texts(self):
        return [html for htmls, _, _ in self.calls for html in htmls]


@pytest.fixture
def recording(monkeypatch):
    fake = Recording()
    monkeypatch.setitem(translators.TRANSLATORS, "recording", fake)
    return fake


@pytest.fixture
def site(multilingual_functional, monkeypatch):
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)
    portal = multilingual_functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    # Made with machine translation off, as an import makes them; the site's
    # translator is the stub after.
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    for n in range(3):
        page = api.content.create(
            portal["en"], "Document", id=f"page-{n}", title=f"Page {n}"
        )
        page.blocks = {"a": card(f"Card {n}")}
        page.blocks_layout = {"items": ["a"]}
        page.reindexObject()
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()
    return portal


def path(portal):
    return "/".join(portal.getPhysicalPath())


def french(portal, n):
    transaction.begin()  # see what was committed
    return ITranslationManager(portal["en"][f"page-{n}"]).get_translation("fr")


def run(portal, pages, **options):
    return translate_pages.translate_pages(
        path(portal), pages, **{"translator": "recording", **options}
    )


def test_only_the_named_pages_are_translated(site, recording):
    outcome = run(site, ["/en/page-0"])
    assert outcome["translated"] == {"/en/page-0": ["fr"]}
    assert translated.block(french(site, 0), "a")["title"] == "fr~Card 0"
    assert french(site, 1) is None  # stale, and left for the sweep
    assert all("Card 1" not in text for text in recording.texts())


def test_the_named_translator_is_used_not_the_site_s(site, recording):
    run(site, ["/en/page-0"])
    assert recording.calls
    assert (
        api.portal.get_registry_record("collective.blockpagetranslator.translator")
        == "stub"
    )
    fr = french(site, 0)
    assert fr.title == "fr~Page 0"
    assert translated.block(fr, "a")["@translation"]["by"] == "machine"


def test_a_page_the_stub_translated_is_translated_again(site, recording):
    sweep.sweep(path(site))
    assert translated.block(french(site, 0), "a")["title"] == "[fr] Card 0"
    run(site, ["/en/page-0"])
    assert translated.block(french(site, 0), "a")["title"] == "fr~Card 0"


def test_the_stub_s_sweep_leaves_the_result_alone(site, recording):
    run(site, ["/en/page-0"])
    sweep.sweep(path(site))
    assert translated.block(french(site, 0), "a")["title"] == "fr~Card 0"


def test_a_block_a_person_rewrote_is_still_theirs(site, recording):
    sweep.sweep(path(site))
    fr = french(site, 0)
    mine = translated.block(fr, "a")
    mine.update(
        title="Ma carte",
        searchableText='<div data-field="title">Ma carte</div>',
    )
    mine["@translation"] = {**mine["@translation"], "by": "manual"}
    fr.blocks = dict(fr.blocks)
    transaction.commit()
    run(site, ["/en/page-0"])
    assert translated.block(french(site, 0), "a")["title"] == "Ma carte"
    assert all("Card 0" not in text for text in recording.texts())


def test_over_the_cap_nothing_is_sent(site, recording):
    with pytest.raises(translate_pages.Refused, match="characters"):
        run(site, ["/en/page-0", "/en/page-1"], max_characters=10)
    assert recording.calls == []
    assert french(site, 0) is None


def test_the_characters_sent_and_their_cost_are_reported(site, recording):
    outcome = run(site, ["/en/page-0", "/en/page-1"])
    sent = sum(len(text) for text in recording.texts())
    assert outcome["characters"] == sent > 0
    assert outcome["cost"] == pytest.approx(
        sent * translate_pages.COST_PER_MILLION_CHARACTERS / 1_000_000
    )


def test_one_language_can_be_named(site, recording):
    api.portal.set_registry_record(
        "collective.blockpagetranslator.machine_languages", ["fr", "de"]
    )
    transaction.commit()
    outcome = run(site, ["/en/page-0"], language="fr")
    assert outcome["translated"] == {"/en/page-0": ["fr"]}
    assert {target for _, _, target in recording.calls} == {"fr"}
    transaction.begin()
    assert not ITranslationManager(site["en"]["page-0"]).has_translation("de")


def test_a_language_people_translate_is_refused(site, recording):
    # German is translated by people on this site (conftest).
    with pytest.raises(translate_pages.Refused, match="de"):
        run(site, ["/en/page-0"], language="de")
    assert recording.calls == []


def test_a_page_that_is_not_a_source_is_refused_before_anything_is_sent(
    site, recording
):
    for wrong in ("/en/no-such-page", "/fr"):
        with pytest.raises(translate_pages.Refused, match=wrong):
            run(site, ["/en/page-0", wrong])
    assert recording.calls == []
    assert french(site, 0) is None


def test_an_unknown_translator_is_refused(site):
    with pytest.raises(translate_pages.Refused, match="nonesuch"):
        run(site, ["/en/page-0"], translator="nonesuch")


def test_a_language_that_fails_is_reported_and_the_rest_written(site, monkeypatch):
    def failing(htmls, source, target):
        if any("Card 1" in html for html in htmls):
            raise translators.TranslatorError("refused")
        return translators.mark(htmls, f"{target}~")

    monkeypatch.setitem(translators.TRANSLATORS, "recording", failing)
    outcome = run(site, ["/en/page-0", "/en/page-1"])
    assert outcome["translated"] == {"/en/page-0": ["fr"]}
    assert outcome["failed"] == {"/en/page-1": ["fr"]}
    assert french(site, 1) is None


def test_not_while_a_sweep_holds_the_site(site, recording):
    # The site's stub sweep could write over the result.
    sweep.claim(site, now=time.time())
    transaction.commit()
    with pytest.raises(translate_pages.Refused, match="sweep"):
        run(site, ["/en/page-0"])
    assert recording.calls == []


def test_the_site_is_free_for_the_sweep_after(site, recording):
    run(site, ["/en/page-0"])
    assert sweep.batch(path(site), seconds=10)["remaining"] == []


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def a_sweep_could_claim(portal):
    return in_site(
        path(portal), lambda site: sweep.claim(site, time.time(), "timer"), commit=True
    )


def test_a_run_longer_than_a_claim_keeps_it(site, monkeypatch):
    # Seven long pages into Google take longer than a claim lasts: a sweep
    # mustn't take the site over half-way and write over the result.
    monkeypatch.setattr(sweep, "CLAIM_SECONDS", 0.6)
    claimed_during = []

    def slow(htmls, source, target):
        time.sleep(1.0)
        claimed_during.append(a_sweep_could_claim(site))
        return translators.mark(htmls, f"{target}~")

    monkeypatch.setitem(translators.TRANSLATORS, "recording", slow)
    outcome = run(site, ["/en/page-0", "/en/page-1"])
    assert outcome["translated"] == {"/en/page-0": ["fr"], "/en/page-1": ["fr"]}
    assert claimed_during == [False, False]


@pytest.fixture
def kept_up(monkeypatch):
    """A web server for the keep-alive to request: the paths it was asked."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv(
        keepalive.URL, f"http://127.0.0.1:{httpd.server_address[1]}/ping"
    )
    monkeypatch.setenv(keepalive.SECONDS, "0.1")
    yield seen
    httpd.shutdown()
    thread.join()


def test_the_web_server_is_kept_up_while_it_runs(site, monkeypatch, kept_up):
    # Fly stops an idle API machine: the run is a shell, not a request.
    requested_during = []

    def waiting(htmls, source, target):
        wait_for(lambda: len(kept_up) >= 2)
        requested_during.append(len(kept_up))
        return translators.mark(htmls, f"{target}~")

    monkeypatch.setitem(translators.TRANSLATORS, "recording", waiting)
    run(site, ["/en/page-0"])
    assert requested_during and requested_during[0] >= 2
    after = len(kept_up)
    time.sleep(0.3)
    assert len(kept_up) == after


def test_a_dry_run_keeps_nothing_up(site, recording, kept_up):
    run(site, ["/en/page-0"], dry_run=True)
    time.sleep(0.3)
    assert kept_up == []


@pytest.fixture
def google(monkeypatch):
    monkeypatch.delenv(translators.GOOGLE_URL_SETTING, raising=False)
    monkeypatch.setattr(translators, "wait", lambda seconds: None)
    with FakeGoogle() as fake:
        monkeypatch.setattr(translators, "GOOGLE_URL", fake.url)
        yield fake


def test_google_uses_the_site_s_key(site, google):
    api.portal.set_registry_record("plone.google_translation_key", "site-key")
    transaction.commit()
    run(site, ["/en/page-0"], translator="google")
    assert google.requests
    assert {r["headers"]["X-Goog-Api-Key"] for r in google.requests} == {"site-key"}
    assert translated.block(french(site, 0), "a")["title"] == "fr:Card 0"


def test_google_with_no_key_is_refused_before_anything_is_sent(site, google):
    with pytest.raises(translate_pages.Refused, match=r"plone\.google_translation_key"):
        run(site, ["/en/page-0"], translator="google")
    assert google.requests == []


def test_the_command_s_options():
    options = translate_pages.parse([
        "zope.conf",
        "/Plone",
        "/en/a",
        "/en/b",
        "--translator",
        "google",
    ])
    assert options.zope_conf == "zope.conf"
    assert options.site == "/Plone"
    assert options.pages == ["/en/a", "/en/b"]
    assert options.translator == "google"
    assert options.language is None
    assert options.max_characters == translate_pages.MAX_CHARACTERS


def test_a_dry_run_sends_and_writes_nothing_and_says_what_it_would(site, recording):
    pages = ["/en/page-0", "/en/page-1"]
    dry = run(site, pages, dry_run=True)
    assert recording.calls == []
    assert french(site, 0) is None
    assert set(dry["pages"]) == set(pages)
    assert sum(dry["pages"].values()) == dry["characters"] > 0
    real = run(site, pages)
    assert real["characters"] == dry["characters"]
    assert dry["cost"] == real["cost"]


def test_a_dry_run_over_the_cap_says_so_instead_of_refusing(site, recording):
    outcome = run(site, ["/en/page-0"], dry_run=True, max_characters=10)
    assert outcome["over_cap"] is True
    assert run(site, ["/en/page-0"], dry_run=True)["over_cap"] is False


def test_a_dry_run_needs_no_key(site, google):
    outcome = run(site, ["/en/page-0"], translator="google", dry_run=True)
    assert outcome["characters"] > 0
    assert google.requests == []


def test_a_dry_run_reads_while_a_sweep_holds_the_site(site, recording):
    sweep.claim(site, now=time.time())
    transaction.commit()
    assert run(site, ["/en/page-0"], dry_run=True)["characters"] > 0


def test_a_dry_run_still_refuses_what_could_never_run(site, recording):
    with pytest.raises(translate_pages.Refused, match="no-such-page"):
        run(site, ["/en/no-such-page"], dry_run=True)
    with pytest.raises(translate_pages.Refused, match="nonesuch"):
        run(site, ["/en/page-0"], translator="nonesuch", dry_run=True)


def test_the_dry_run_option():
    argv = ["zope.conf", "/Plone", "/en/a", "--translator", "google"]
    assert translate_pages.parse(argv).dry_run is False
    assert translate_pages.parse([*argv, "--dry-run"]).dry_run is True
