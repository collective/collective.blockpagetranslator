"""The sweep as a chain of requests: each batch (sweep.batch) is a request to
the site's batch view, which responds once its batch is done and then, while
pages are stale, sends the next batch's request to the site's address.

For a host that suspends web servers its proxy sees no requests for: a thread's
work is invisible to it, and with several servers it may stop any one whose
load is low. Here the server doing a batch always has a request open, and the
chain goes on from whichever server did the last batch: the one that sent the
request may be suspended while it waits.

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
(what is left is logged); if a batch dies (a restart, a host event), its claim
expires and the next start goes on.
"""

from collective.blockpagetranslator import sweep
from Products.Five.browser import BrowserView
from zope.component.hooks import getSite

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
# How long a request waits for its batch: a batch has BATCH_SECONDS, and the
# page it is on has up to PAGE_SECONDS of its own, beside two scans.
TIMEOUT_SECONDS = 300.0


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
        "batch on %s: %d translated, %d remaining",
        site_path,
        len(outcome.get("translated", [])),
        len(outcome.get("remaining", [])),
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
    logger.info("the sweep's chain is on: %s", os.environ[URL])


class BatchView(BrowserView):
    """One batch on this site, for the chain: POST, with the chain's secret.
    Responds with the batch's outcome once it is done; then, while pages are
    stale, sends the next batch's request."""

    def __call__(self) -> str:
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
        outcome = _batch_in_its_thread(site_path, pages)
        going_on, next_pages = _next(site_path, pages, outcome)
        if going_on:
            start(site_path, pages=next_pages)
        response.setHeader("Content-Type", "application/json")
        return json.dumps(outcome)


def _batch_in_its_thread(site_path: str, pages: list | None) -> dict:
    """sweep.batch, in a thread with no transaction of its own (as it must
    run), waited for."""
    result: dict = {}
    failure: list[BaseException] = []

    def run() -> None:
        try:
            result.update(
                sweep.batch(site_path, sweep.BATCH_SECONDS, pages=pages, rescan=False)
            )
        except BaseException as error:
            failure.append(error)

    worker = threading.Thread(target=run, name="blockpagetranslator-batch")
    worker.start()
    worker.join()
    if failure:
        raise failure[0]
    return result


def _next(
    site_path: str, pages: list | None, outcome: dict
) -> tuple[bool, list | None]:
    """Whether the chain goes on, and the pages its next batch takes (None:
    it scans). A batch that had a list goes on with the rest of it, or scans
    once it is done; a batch that scanned goes on with a slice of what it
    didn't reach. It ends when the site is busy, a scan finds nothing left,
    or a batch makes no progress (what's left is logged)."""
    if outcome.get("busy"):
        return False, None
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
