"""The sweep as a chain of requests (chain.py): each batch is a request to the
site's batch view, which responds once its batch is done and then, while pages
are stale, sends the next one to the site's address. On a host that suspends
web servers its proxy sees no requests for, the server doing a batch always
has one open, and the chain goes on from whichever server did the last batch.
"""

from collective.blockpagetranslator import chain
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator.page_translation import in_site
from OFS.Folder import manage_addFolder
from plone import api
from plone.app.multilingual.interfaces import IPloneAppMultilingualInstalled
from plone.app.multilingual.interfaces import ITranslationManager
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from Products.CMFPlone.factory import addPloneSite
from zope.interface import alsoProvides
from zope.interface import noLongerProvides

import json
import pytest
import requests
import threading
import time
import transaction
import translated


SECRET = "chain-secret"  # noqa: S105 - a test's


def card(title):
    return {
        "@type": "card",
        "title": title,
        "searchableText": f'<div data-field="title">{title}</div>',
    }


def stale_pages(portal, titles):
    """Pages in English with no translation yet, made as an import makes them
    (no translation on save)."""
    setRoles(portal, TEST_USER_ID, ["Manager"])
    alsoProvides(portal.REQUEST, IPloneAppMultilingualInstalled)
    # No translator while they're made: not translated on save.
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "")
    pages = []
    for title in titles:
        page = api.content.create(portal["en"], "Document", title=title)
        page.blocks = {"a": card(title)}
        page.blocks_layout = {"items": ["a"]}
        page.reindexObject()
        pages.append(page.getId())
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")
    transaction.commit()
    return pages


def has_french(portal, page_id) -> bool:
    transaction.begin()
    return ITranslationManager(portal["en"][page_id]).has_translation("fr")


@pytest.fixture
def server(multilingual_server, monkeypatch):
    """The site's address (the host's proxy in production) and its secret."""
    monkeypatch.setattr(sweep, "GRACE_SECONDS", 0)  # pages are made just before
    url = f"http://{multilingual_server['host']}:{multilingual_server['port']}"
    monkeypatch.setenv(chain.URL, url)
    monkeypatch.setenv(chain.SECRET, SECRET)
    return {"url": url, "portal": multilingual_server["portal"]}


def batch_url(server) -> str:
    return f"{server['url']}/{server['portal'].getId()}/@@{chain.VIEW}"


@pytest.mark.parametrize(
    "headers", [{}, {chain.HEADER: "wrong"}], ids=["none", "wrong"]
)
def test_a_batch_needs_the_chains_secret(server, headers):
    (page,) = stale_pages(server["portal"], ["Imported"])

    response = requests.post(batch_url(server), headers=headers, timeout=30)

    assert response.status_code == 403
    assert not has_french(server["portal"], page)


def test_a_batch_is_a_post(server):
    response = requests.get(
        batch_url(server), headers={chain.HEADER: SECRET}, timeout=30
    )
    assert response.status_code == 405


def test_a_chain_translates_every_stale_page_one_batch_after_another(
    server, monkeypatch
):
    portal = server["portal"]
    pages = stale_pages(portal, ["One", "Two", "Three"])
    # One page a batch: the batch's time runs out during its first page.
    monkeypatch.setattr(sweep, "BATCH_SECONDS", 0.2)
    translate_page = sweep.translate_page

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return translate_page(*args, **kwargs)

    monkeypatch.setattr(sweep, "translate_page", slow)
    batches = []
    batch = sweep.batch

    def counted(*args, **kwargs):
        outcome = batch(*args, **kwargs)
        batches.append(outcome)
        return outcome

    monkeypatch.setattr(sweep, "batch", counted)

    chain.start("/" + portal.getId())

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and len(batches) < 4:
        time.sleep(0.2)
    time.sleep(1)  # no fifth
    # Three batches, a page each, the last two from the list the first
    # passed on; then one that scans, finds nothing, and ends the chain.
    assert [len(b["translated"]) for b in batches] == [1, 1, 1, 0]
    assert [len(b["left"]) for b in batches] == [2, 1, 0, 0]
    for page in pages:
        assert has_french(portal, page)
    fr = ITranslationManager(portal["en"][pages[0]]).get_translation("fr")
    assert translated.block(fr, "a")["title"] == "[fr] One"


def test_a_chain_ends_when_a_batch_makes_no_progress(server, monkeypatch):
    """A page that can't be translated is left; the chain doesn't send batch
    after batch for it."""
    portal = server["portal"]
    stale_pages(portal, ["Stuck"])
    monkeypatch.setattr(sweep, "translate_page", lambda *args, **kwargs: {})
    sent = []
    send = chain.send
    monkeypatch.setattr(
        chain, "send", lambda site_path: sent.append(site_path) or send(site_path)
    )

    response = requests.post(
        batch_url(server), headers={chain.HEADER: SECRET}, timeout=60
    )

    assert response.status_code == 200
    assert response.json()["translated"] == []
    assert sent == []


def test_without_the_settings_nothing_is_sent(monkeypatch):
    monkeypatch.delenv(chain.URL, raising=False)
    monkeypatch.delenv(chain.SECRET, raising=False)
    assert not chain.configured()
    assert chain.start("/plone") is None


def test_an_address_without_a_secret_is_refused(monkeypatch):
    monkeypatch.setenv(chain.URL, "http://localhost:8080")
    monkeypatch.delenv(chain.SECRET, raising=False)
    with pytest.raises(ValueError, match=chain.SECRET):
        chain.configured()


def test_the_server_starting_starts_a_chain_for_every_site(
    multilingual_functional, monkeypatch
):
    monkeypatch.setenv(chain.URL, "http://localhost:8080")
    monkeypatch.setenv(chain.SECRET, SECRET)
    started = []
    monkeypatch.setattr(chain, "start", started.append)

    chain.on_server_start(None)

    assert started == ["/" + multilingual_functional["portal"].getId()]


def test_sites_kept_in_folders_get_a_chain_too(multilingual_functional):
    """A hosting setup may keep its sites in folders (a database mounted at
    /<slot>/mnt), not at the Zope root."""
    app = multilingual_functional["app"]
    manage_addFolder(app, "slot")
    manage_addFolder(app["slot"], "mnt")
    # A plain site: the layer's request asks plone.app.multilingual to set up
    # every site whose languages change.
    noLongerProvides(app.REQUEST, IPloneAppMultilingualInstalled)
    addPloneSite(app["slot"]["mnt"], "nested")
    transaction.commit()

    found = chain._sites()

    assert "/slot/mnt/nested" in found
    assert "/" + multilingual_functional["portal"].getId() in found


def test_a_chain_is_started_from_a_shell_after_an_import(server, monkeypatch):
    """A script's saves (an import) aren't translated on save: once it is
    done, a chain is started from a shell."""
    portal = server["portal"]
    (page,) = stale_pages(portal, ["Imported"])

    assert chain.main(["chain", portal.getId()]) == 0

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not has_french(portal, page):
        time.sleep(0.2)
    assert has_french(portal, page)


def test_a_chain_from_a_shell_needs_the_settings(monkeypatch):
    monkeypatch.delenv(chain.URL, raising=False)
    assert chain.main(["chain", "plone"]) == 2


def in_its_thread(work):
    """`work()` in a thread of its own, as a batch's request runs it."""
    result = {}
    running = threading.Thread(target=lambda: result.update(value=work()))
    running.start()
    running.join()
    return result["value"]


def test_a_batch_given_pages_translates_them_without_a_scan(server, monkeypatch):
    portal = server["portal"]
    pages = stale_pages(portal, ["One", "Two"])
    site_path = "/" + portal.getId()
    found = in_its_thread(lambda: in_site(site_path, sweep.stale_pages, commit=False))

    def no_scan(site):
        raise AssertionError("scanned")

    monkeypatch.setattr(sweep, "stale_pages", no_scan)
    outcome = in_its_thread(
        lambda: sweep.batch(site_path, 10, pages=found, rescan=False)
    )

    assert len(outcome["translated"]) == 2
    assert outcome["left"] == []
    for page in pages:
        assert has_french(portal, page)


def test_a_page_on_the_list_that_is_no_longer_stale_is_passed_over(server):
    portal = server["portal"]
    stale_pages(portal, ["Done", "Waiting"])
    site_path = "/" + portal.getId()
    found = in_its_thread(lambda: in_site(site_path, sweep.stale_pages, commit=False))
    in_its_thread(lambda: sweep.batch(site_path, 10, pages=found[:1]))

    outcome = in_its_thread(
        lambda: sweep.batch(site_path, 10, pages=found, rescan=False)
    )

    assert outcome["translated"] == [found[1][0]]


def test_a_chain_passes_on_a_slice_of_what_is_left_and_scans_when_it_runs_out(
    server, monkeypatch
):
    portal = server["portal"]
    pages = stale_pages(portal, ["One", "Two", "Three"])
    monkeypatch.setattr(chain, "SLICE", 1)
    # One page a batch: the batch's time runs out during its first page.
    monkeypatch.setattr(sweep, "BATCH_SECONDS", 0.2)
    translate_page = sweep.translate_page

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return translate_page(*args, **kwargs)

    monkeypatch.setattr(sweep, "translate_page", slow)
    scans = []
    stale = sweep.stale_pages

    def counted(site):
        found = stale(site)
        scans.append(len(found))
        return found

    monkeypatch.setattr(sweep, "stale_pages", counted)

    chain.start("/" + portal.getId())

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not all(
        has_french(portal, page) for page in pages
    ):
        time.sleep(0.2)
    for page in pages:
        assert has_french(portal, page)
    # The first batch scans and passes on one of the two pages left; the
    # second has its list; the third scans again, for the last page.
    assert scans[:2] == [3, 1]


def test_a_batch_s_response_sends_a_byte_now_and_then_while_it_works(
    server, monkeypatch
):
    """A proxy closes a request that sends nothing for a while (Fly's: half
    a minute to a minute), and a batch on a page with files takes longer:
    its response starts at once, and a space goes out every so often until
    the batch's outcome."""
    portal = server["portal"]
    stale_pages(portal, ["Slow"])
    monkeypatch.setattr(chain, "TICK_SECONDS", 0.2)
    batch = sweep.batch

    def slow(*args, **kwargs):
        time.sleep(1.5)
        return batch(*args, **kwargs)

    monkeypatch.setattr(sweep, "batch", slow)
    monkeypatch.setattr(chain, "start", lambda *args, **kwargs: None)

    started = time.monotonic()
    response = requests.post(
        batch_url(server), headers={chain.HEADER: SECRET}, timeout=60, stream=True
    )
    chunks = [
        (time.monotonic() - started, chunk) for chunk in response.iter_content(None)
    ]

    assert response.status_code == 200
    first_at, first = chunks[0]
    assert first.strip() == b"" and first_at < 1.0  # before the batch is done
    body = b"".join(chunk for _, chunk in chunks)
    assert json.loads(body)["translated"]  # its outcome, after the spaces


def test_a_page_that_fails_is_logged_and_the_batch_goes_on(server, monkeypatch, caplog):
    """A bug in one page's translation doesn't stop the site's: the page is
    logged with its error and left stale, the batch goes on with the next,
    and the next scan finds it again."""
    portal = server["portal"]
    broken, fine = stale_pages(portal, ["Broken", "Fine"])
    broken_uid = portal["en"][broken].UID()
    translate_page = sweep.translate_page

    def failing(site_path, uid, *args, **kwargs):
        if uid == broken_uid:
            raise ValueError("Disallowed subobject type: Folder")
        return translate_page(site_path, uid, *args, **kwargs)

    monkeypatch.setattr(sweep, "translate_page", failing)
    site_path = "/" + portal.getId()

    outcome = in_its_thread(lambda: sweep.batch(site_path, 10, rescan=False))

    assert outcome["failed"] == [f"{site_path}/en/{broken}"]
    assert outcome["translated"] == [f"{site_path}/en/{fine}"]
    assert has_french(portal, fine) and not has_french(portal, broken)
    assert "Disallowed subobject type: Folder" in caplog.text


def test_a_chain_whose_only_stale_pages_fail_ends(server, monkeypatch):
    portal = server["portal"]
    stale_pages(portal, ["Broken"])

    def failing(*args, **kwargs):
        raise ValueError("Disallowed subobject type: Folder")

    monkeypatch.setattr(sweep, "translate_page", failing)
    sent = []
    monkeypatch.setattr(chain, "start", lambda *args, **kwargs: sent.append(args))

    response = requests.post(
        batch_url(server), headers={chain.HEADER: SECRET}, timeout=60
    )

    assert response.json()["failed"]
    assert sent == []
