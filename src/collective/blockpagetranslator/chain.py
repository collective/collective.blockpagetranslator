"""The sweep as a chain of requests: each batch (sweep.batch) is a request to
the site's batch view, which responds once its batch is done and then, while
pages are stale, sends the next batch's request to the site's address.

For a host that suspends web servers its proxy sees no requests for: a thread's
work is invisible to it, and with several servers it may stop any one whose
load is low. Here the chain goes on from whichever server did the last batch:
the one that sent the request may be suspended while it waits. An open request
doesn't protect the server doing the batch, though: a host with a server too
many may suspend that one in the middle of it. So every server also watches
(watch): a chain that was interrupted is picked up by any server still running.

Settings, in the web server's environment only (never a script's: the release,
an import and every zconsole script start Zope too):

- BLOCKPAGETRANSLATOR_CHAIN_URL: the site's address through the host's proxy,
  without the site's path (`http://app.internal`). Unset: no chain, and
  nothing is translated on save either.
- BLOCKPAGETRANSLATOR_CHAIN_SECRET: what a batch's request must carry
  (HEADER), so nothing else can start batches. Required with the URL.

A chain starts when the server starts (for every site), when a save's
translation isn't done in its time (on_save.py), and from a shell once a
script (an import) has changed the site: `python -m
collective.blockpagetranslator.chain <site path>`, with the same settings in
its environment, waits for the first batch. The site's claim lets one
batch at a time run, so a chain started beside another ends at once. A chain
ends when no page is stale, the site is busy, or a batch makes no progress
(what is left is logged). If a batch dies (a suspend, a restart), its claim is
abandoned; if the request for the next batch fails, the site's note that one is
due (DUE) stays. A watching server finds either once it is CLAIM_SECONDS old,
and starts the chain again. A chain that ended leaves neither.
"""

from collective.blockpagetranslator import sweep
from collective.blockpagetranslator.page_translation import in_site
from persistent.mapping import PersistentMapping
from Products.Five.browser import BrowserView
from zope.annotation.interfaces import IAnnotations
from zope.component.hooks import getSite
from zope.interface import implementer
from ZPublisher.Iterators import IUnboundStreamIterator

import hmac
import json
import logging
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import Zope2


logger = logging.getLogger("collective.blockpagetranslator")

URL = "BLOCKPAGETRANSLATOR_CHAIN_URL"
SECRET = "BLOCKPAGETRANSLATOR_CHAIN_SECRET"  # noqa: S105 - the setting's name
HEADER = "X-Blockpagetranslator-Chain"
VIEW = "blockpagetranslator-batch"
# How many of the pages a batch didn't reach it passes on to the next: the
# next batch takes those without scanning, and scans again once they are
# done. Not all of them: on a big site the list is long.
SLICE = 50
# How often a batch's response sends a space while the batch runs.
TICK_SECONDS = 10.0
# How long a request waits for its batch: a batch has BATCH_SECONDS, and the
# page it is on has up to PAGE_SECONDS of its own, beside two scans.
TIMEOUT_SECONDS = 300.0
# On the site, while its chain goes on: since when its next batch is due.
DUE = "collective.blockpagetranslator.chain.due"
# How often a server looks for an interrupted chain. Seldom: it is the
# exception, and what it left can wait. Looking reads the site's two notes
# from the database; a request is sent only when a chain is picked up.
WATCH_SECONDS = 900.0
# Set to stop the watch (tests; a server's ends with its process).
WATCH_STOPPED = threading.Event()


def configured() -> bool:
    """Whether this process runs the chain: its URL is set (and with it, the
    secret)."""
    url = os.environ.get(URL)
    if not url:
        return False
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"{URL} must be an http or https URL, got {url!r}")
    if not os.environ.get(SECRET):
        raise ValueError(f"{SECRET} must be set with {URL}")
    return True


def send(site_path: str, pages: list | None = None) -> None:
    """One batch's request to `site_path`, waited for: with `pages`, the
    (path, uid) it takes instead of scanning. A request that fails is logged:
    the chain has stopped, until the next start."""
    url = f"{os.environ[URL].rstrip('/')}{site_path}/@@{VIEW}"
    body = json.dumps({"pages": pages}).encode()
    # configured() allows only http and https URLs.
    request = urllib.request.Request(  # noqa: S310
        url,
        data=body,
        method="POST",
        headers={HEADER: os.environ[SECRET], "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            outcome = json.load(response)
    except (urllib.error.URLError, TimeoutError) as error:
        # URLError covers HTTPError and a refused connection.
        logger.error("the sweep's chain stopped: %s failed: %s", url, error)
        return
    logger.info(
        "batch on %s: %d translated, %d remaining%s",
        site_path,
        len(outcome.get("translated", [])),
        len(outcome.get("remaining", [])),
        "" if pages is None else f" of the {len(pages)} it was given",
    )


def start(
    site_path: str, delay: float = 0.0, pages: list | None = None
) -> threading.Thread | None:
    """Start a chain on `site_path` after `delay` seconds, from a thread of
    its own (with `pages`, its first batch takes those: send); None where the
    chain isn't configured."""
    if not configured():
        return None

    def run() -> None:
        time.sleep(delay)
        send(site_path, pages)

    thread = threading.Thread(target=run, name="blockpagetranslator-chain", daemon=True)
    thread.start()
    return thread


def _sites_in(container) -> list[str]:
    """The Plone sites in `container` and in its folders, at any depth: a
    hosting setup may keep its sites in folders (a database mounted at
    /<slot>/mnt) rather than at the Zope root. A site's own content is never
    looked into."""
    found = []
    for obj in container.objectValues():
        if getattr(obj, "portal_type", None) == "Plone Site":
            found.append("/".join(obj.getPhysicalPath()))
        elif obj.meta_type == "Folder":
            found += _sites_in(obj)
    return found


def _sites() -> list[str]:
    app = Zope2.app()
    try:
        return _sites_in(app)
    finally:
        app._p_jar.close()


def on_server_start(event) -> None:
    """On the process starting (zope.processlifetime): a chain for every site,
    for what was left stale while no server ran."""
    if not configured():
        return
    for site_path in _sites():
        start(site_path)
    threading.Thread(
        target=watch,
        args=(WATCH_STOPPED,),
        name="blockpagetranslator-watch",
        daemon=True,
    ).start()
    logger.info("the sweep's chain is on: %s", os.environ[URL])


def _set_due(site, going_on: bool) -> None:
    """Note on the site that its chain's next batch is due now, or that the
    chain has ended."""
    annotations = IAnnotations(site)
    due = annotations.get(DUE)
    if not going_on:
        if due is not None:
            annotations.pop(DUE)
    elif due is None:
        annotations[DUE] = PersistentMapping(at=time.time())
    else:
        # Only the note itself changes, never the site's annotations.
        due["at"] = time.time()


def _interrupted(site) -> bool:
    """Whether the site's chain (or whatever held its claim) stopped without
    ending: its claim is abandoned, or nobody holds one and a batch has been
    due for as long."""
    annotations = IAnnotations(site)
    left = annotations.get(sweep.CLAIM)
    if left is None:
        left = annotations.get(DUE)
    return left is not None and time.time() - left["at"] >= sweep.CLAIM_SECONDS


def pick_up(site_path: str) -> None:
    """Start the site's chain again if it was interrupted. Several servers may
    at once: the claim lets one go on."""
    if in_site(site_path, _interrupted, commit=False):
        logger.warning("%s: the sweep's chain was interrupted; going on", site_path)
        start(site_path)


def watch(stopped: threading.Event) -> None:
    """Every WATCH_SECONDS, pick up the chains that were interrupted, on every
    site. A round that fails is logged, and the next one goes on: the database
    can be out of reach for a while (a suspended server's connections are dead
    when it resumes), and this thread is what recovers from that."""
    while not stopped.wait(WATCH_SECONDS):
        try:
            for site_path in _sites():
                pick_up(site_path)
        except Exception:
            logger.exception("looking for interrupted chains failed")


class BatchView(BrowserView):
    """One batch on this site, for the chain: POST, with the chain's secret.
    The response starts at once and sends a space every TICK_SECONDS while
    the batch runs (BatchStream), then the batch's outcome as JSON; then,
    while pages are stale, the next batch's request is sent."""

    def __call__(self):
        response = self.request.response
        if self.request.method != "POST":
            response.setStatus(405)
            response.setHeader("Allow", "POST")
            return ""
        given = self.request.getHeader(HEADER) or ""
        if not configured() or not hmac.compare_digest(
            given.encode(), os.environ[SECRET].encode()
        ):
            response.setStatus(403)
            return ""
        site_path = "/".join(getSite().getPhysicalPath())
        body = self.request.get("BODY") or b"{}"
        pages = json.loads(body).get("pages")
        response.setHeader("Content-Type", "application/json")
        return BatchStream(site_path, pages)


@implementer(IUnboundStreamIterator)
class BatchStream:
    """A batch's response, sent as the batch runs: a proxy closes a request
    that sends nothing for a while (Fly's: half a minute to a minute), and a
    batch on a page with files takes longer. Spaces (which JSON ignores)
    every TICK_SECONDS, then the outcome.

    The batch runs in a thread of its own with no transaction of its own (as
    it must), started at once. The stream is sent after the request's
    transaction has ended, and reads nothing of its database. A batch that
    fails is logged with its error, and its outcome says so: the status has
    gone out already; the chain ends there, until its next start."""

    def __init__(self, site_path: str, pages: list | None):
        self.site_path = site_path
        self.pages = pages
        self.outcome: dict = {}
        self.going_on = False
        self.next_pages: list | None = None
        self.done = threading.Event()
        self.finished = False
        threading.Thread(
            target=self._run, name="blockpagetranslator-batch", daemon=True
        ).start()

    def _run(self) -> None:
        try:
            self.outcome = sweep.batch(
                self.site_path, sweep.BATCH_SECONDS, pages=self.pages, rescan=False
            )
            # A busy site's chain is another's: its note is left.
            if not self.outcome.get("busy"):
                self.going_on, self.next_pages = _next(
                    self.site_path, self.pages, self.outcome
                )
                in_site(
                    self.site_path,
                    lambda site: _set_due(site, self.going_on),
                    commit=True,
                )
        except BaseException as error:
            logger.exception("a batch on %s failed", self.site_path)
            self.outcome = {"error": repr(error)}
        finally:
            self.done.set()

    def __iter__(self):
        return self

    def __next__(self) -> bytes:
        if self.finished:
            raise StopIteration
        if not self.done.wait(TICK_SECONDS):
            return b" "
        self.finished = True
        if self.going_on and "error" not in self.outcome:
            start(self.site_path, pages=self.next_pages)
        return json.dumps(self.outcome).encode()


def _next(
    site_path: str, pages: list | None, outcome: dict
) -> tuple[bool, list | None]:
    """Whether the chain goes on, and the pages its next batch takes (None:
    it scans). A batch that had a list goes on with the rest of it, or scans
    once it is done; a batch that scanned goes on with a slice of what it
    didn't reach. It ends when a scan finds nothing left, or a batch makes no
    progress (what's left is logged). A busy site never gets here
    (BatchStream)."""
    left = outcome["left"]
    if pages is not None:
        if len(left) >= len(pages):
            return _stuck(site_path, left)
        return True, left[:SLICE] or None
    if not left:
        return False, None
    if not outcome["translated"]:
        return _stuck(site_path, left)
    return True, left[:SLICE]


def _stuck(site_path: str, left: list) -> tuple[bool, None]:
    logger.warning(
        "%s: a batch made no progress; the chain stops with %d page(s) stale: %s",
        site_path,
        len(left),
        ", ".join(path for path, _ in left[:20]),
    )
    return False, None


def main(argv: list[str] = sys.argv) -> int:
    """Start a chain on a site from a shell, once a script has changed it:
    the first batch's request, waited for."""
    if len(argv) != 2:
        print(f"usage: {argv[0]} <site path>", file=sys.stderr)
        return 2
    if not configured():
        print(f"{URL} isn't set", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO)
    send("/" + argv[1].strip("/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
