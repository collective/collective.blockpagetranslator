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
goes through every stale page (a pass), and then through those still stale
again for as long as a pass translates something: a page that fails, however
slowly, never keeps the others from being tried, and isn't tried for ever. It
ends when no page is stale, a pass translates nothing (what couldn't be
translated is logged), or the site is busy.

If a batch dies (a suspend, a restart), its claim is abandoned; if the request
for the next batch fails, the site's note that one is due (DUE) stays. A
watching server finds either once it is CLAIM_SECONDS old, and starts the
chain again. A chain that ended leaves neither.
"""

from collective.blockpagetranslator import sweep
from collective.blockpagetranslator.page_translation import in_site
from persistent.mapping import PersistentMapping
from Products.Five.browser import BrowserView
from typing import TypedDict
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
# next batch takes those without scanning, and once they are done a batch
# scans again, going on after them. Not all of them: on a big site the list
# is long.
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


class Step(TypedDict, total=False):
    """Where a chain is, passed from a batch to the next in its request. A
    chain starts with none of it."""

    # The (path, uid) the batch takes instead of scanning.
    pages: list
    # The position (sweep.batch) the next scan of this pass goes on after.
    after: list
    # Whether this pass has translated a page.
    progress: bool


def send(site_path: str, step: Step | None = None) -> None:
    """One batch's request to `site_path`, waited for. A request that fails
    is logged: the chain has stopped, until it is picked up (watch)."""
    url = f"{os.environ[URL].rstrip('/')}{site_path}/@@{VIEW}"
    body = json.dumps(step or {}).encode()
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
    if outcome.get("busy"):
        logger.info("%s: another batch is running; this chain ends", site_path)
        return
    if "error" in outcome:
        logger.error("a batch on %s failed: %s", site_path, outcome["error"])
        return
    pages = (step or {}).get("pages")
    logger.info(
        "batch on %s: %d translated, %d remaining%s",
        site_path,
        len(outcome["translated"]),
        len(outcome["remaining"]),
        "" if pages is None else f" of the {len(pages)} it was given",
    )


def start(
    site_path: str, delay: float = 0.0, step: Step | None = None
) -> threading.Thread | None:
    """Start a chain on `site_path` after `delay` seconds, from a thread of
    its own (with `step`, go on with one from there); None where the chain
    isn't configured."""
    if not configured():
        return None

    def run() -> None:
        time.sleep(delay)
        send(site_path, step)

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
        step = json.loads(body)
        response.setHeader("Content-Type", "application/json")
        return BatchStream(site_path, step)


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

    def __init__(self, site_path: str, step: Step):
        self.site_path = site_path
        self.step = step
        self.outcome: dict = {}
        self.next_step: Step | None = None
        self.done = threading.Event()
        self.finished = False
        threading.Thread(
            target=self._run, name="blockpagetranslator-batch", daemon=True
        ).start()

    def _run(self) -> None:
        try:
            self.outcome = sweep.batch(
                self.site_path,
                sweep.BATCH_SECONDS,
                pages=self.step.get("pages"),
                rescan=False,
                after=self.step.get("after"),
                passed_on=SLICE,
            )
            # A busy site's chain is another's: its note is left.
            if not self.outcome.get("busy"):
                next_step = _next(self.site_path, self.step, self.outcome)
                in_site(
                    self.site_path,
                    lambda site: _set_due(site, next_step is not None),
                    commit=True,
                )
                self.next_step = next_step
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
        if self.next_step is not None:
            start(self.site_path, step=self.next_step)
        return json.dumps(self.outcome).encode()


def _next(site_path: str, step: Step, outcome: dict) -> Step | None:
    """The chain's next step after a batch on `step`; None when it ends. A
    busy site never gets here (BatchStream).

    A pass goes through every stale page once: a batch takes the pages it was
    given, or scans and passes on the next SLICE; once those are done, a scan
    goes on after them (`after`), so pages that failed, which a scan finds
    again, never hide those behind them. After a pass that translated
    something, another one takes what is still stale; one that translated
    nothing would only fail again."""
    progress = step.get("progress", False) or bool(outcome["translated"])
    scanned = step.get("pages") is None
    after = outcome.get("after") if scanned else step.get("after")
    if outcome["left"]:
        going_on = Step(pages=outcome["left"][:SLICE], progress=progress)
        if after is not None:
            going_on["after"] = after
        return going_on
    if after is not None:
        return Step(after=after, progress=progress)
    undone = [
        path
        for key in ("failed", "conflicted", "unchanged")
        for path in outcome.get(key, [])
    ]
    if scanned and "after" not in step and not undone:
        return None  # one scan found every stale page, and they are done
    if progress:
        return Step()
    logger.warning(
        "%s: a pass over the stale pages translated none; the chain ends. The "
        "last batch's: %s",
        site_path,
        ", ".join(undone[:20]),
    )
    return None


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
