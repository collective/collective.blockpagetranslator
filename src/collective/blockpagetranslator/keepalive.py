"""Keeping the web server up while it translates.

A host that stops an idle web server (one that has had no requests for a
while) can stop it in the middle of a sweep's batch: the work is a thread in
the server, not a request. While the site's claim is held (sweep.Lease: a
batch, or a script holding the site), a URL the site names is requested every
BLOCKPAGETRANSLATOR_KEEPALIVE_SECONDS (60 by default), with the headers it
names, which the host counts as traffic. The headers are for reaching this
very server where several serve the site behind one address.

Nothing is requested without BLOCKPAGETRANSLATOR_KEEPALIVE_URL. A setting
that can't be used fails when the claim is taken. A request that fails is
logged as an error and the next one is made on time: the work goes on, and
the log says the server may be stopped under it.
"""

from dataclasses import dataclass
from dataclasses import field

import json
import logging
import os
import threading
import urllib.error
import urllib.request


logger = logging.getLogger("collective.blockpagetranslator")

URL = "BLOCKPAGETRANSLATOR_KEEPALIVE_URL"
HEADERS = "BLOCKPAGETRANSLATOR_KEEPALIVE_HEADERS"
SECONDS = "BLOCKPAGETRANSLATOR_KEEPALIVE_SECONDS"
DEFAULT_SECONDS = 60.0
# A request takes at most this long, so one that hangs never delays the next.
TIMEOUT_SECONDS = 10.0


@dataclass
class KeepAlive:
    url: str
    headers: dict[str, str]
    every: float
    _stopping: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="blockpagetranslator-keepalive", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._thread is not None:
            self._thread.join()

    def _run(self) -> None:
        while True:
            self._request()
            if self._stopping.wait(self.every):
                return

    def _request(self) -> None:
        # from_environ allows only http and https URLs.
        request = urllib.request.Request(self.url, headers=self.headers)  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):  # noqa: S310
                pass
        except (urllib.error.URLError, TimeoutError) as error:
            # URLError covers HTTPError and a refused connection.
            logger.error("keep-alive request to %s failed: %s", self.url, error)


def _headers(value: str) -> dict[str, str]:
    try:
        headers = json.loads(value)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"{HEADERS} must be a JSON object of header names and values: {error}"
        ) from error
    if not isinstance(headers, dict):
        raise ValueError(f"{HEADERS} must be a JSON object, got {value!r}")
    for name, header in headers.items():
        if not isinstance(header, str):
            raise ValueError(f"{HEADERS}: {name!r} must be a string, got {header!r}")
    return headers


def _seconds(value: str) -> float:
    try:
        every = float(value)
    except ValueError as error:
        raise ValueError(f"{SECONDS} must be a number, got {value!r}") from error
    if every <= 0:
        raise ValueError(f"{SECONDS} must be more than 0, got {value!r}")
    return every


def from_environ() -> KeepAlive | None:
    """The keep-alive the settings ask for, not yet started; None without
    BLOCKPAGETRANSLATOR_KEEPALIVE_URL."""
    url = os.environ.get(URL)
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"{URL} must be an http or https URL, got {url!r}")
    headers = _headers(os.environ[HEADERS]) if os.environ.get(HEADERS) else {}
    every = (
        _seconds(os.environ[SECONDS]) if os.environ.get(SECONDS) else DEFAULT_SECONDS
    )
    return KeepAlive(url, headers, every)
