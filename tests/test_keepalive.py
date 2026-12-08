"""While a sweep's batch, or a script holding the site, runs, a host that
stops an idle web server (one that sees no requests) must not stop it: the
work isn't a request. So, while the site's claim is held, a URL the site
names is requested every so often, with headers it names (to reach this very
server behind a load balancer, say). Nothing is requested without the
setting, and a setting that can't be used fails when the claim is taken."""

from collective.blockpagetranslator import keepalive
from collective.blockpagetranslator import sweep
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer

import json
import pytest
import threading
import time


@pytest.fixture
def server():
    """A web server that notes each request's path and headers."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", seen
    httpd.shutdown()
    thread.join()


@pytest.fixture
def configured(server, monkeypatch):
    url, seen = server
    monkeypatch.setenv(keepalive.URL, f"{url}/ping")
    monkeypatch.setenv(keepalive.HEADERS, json.dumps({"X-Server": "this-one"}))
    monkeypatch.setenv(keepalive.SECONDS, "0.1")
    return seen


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_without_the_setting_nothing_is_requested(monkeypatch):
    monkeypatch.delenv(keepalive.URL, raising=False)
    assert keepalive.from_environ() is None


def test_the_url_is_requested_with_its_headers_until_stopped(configured):
    alive = keepalive.from_environ()
    alive.start()
    wait_for(lambda: len(configured) >= 3)
    alive.stop()
    after = len(configured)
    time.sleep(0.3)
    assert len(configured) == after
    path, headers = configured[0]
    assert path == "/ping"
    assert headers["X-Server"] == "this-one"


def test_a_request_that_fails_is_logged_and_the_next_one_is_made(monkeypatch, caplog):
    # Nothing listens there: each request fails.
    monkeypatch.setenv(keepalive.URL, "http://127.0.0.1:9/ping")
    monkeypatch.setenv(keepalive.SECONDS, "0.1")
    alive = keepalive.from_environ()
    alive.start()
    wait_for(lambda: len([r for r in caplog.records if "keep-alive" in r.message]) >= 2)
    alive.stop()
    assert all(
        r.levelname == "ERROR" for r in caplog.records if "keep-alive" in r.message
    )


@pytest.mark.parametrize(
    "name,value,error",
    [
        ("URL", "not-a-url", "http"),
        ("HEADERS", "X-Server: this-one", "JSON"),
        ("HEADERS", '["X-Server"]', "object"),
        ("HEADERS", '{"X-Server": 1}', "string"),
        ("SECONDS", "0", "more than 0"),
        ("SECONDS", "soon", "number"),
    ],
)
def test_a_setting_that_cannot_be_used_fails(monkeypatch, name, value, error):
    monkeypatch.setenv(keepalive.URL, "http://127.0.0.1:9/ping")
    monkeypatch.setenv(getattr(keepalive, name), value)
    with pytest.raises(ValueError, match=error):
        keepalive.from_environ()


def test_while_a_script_holds_the_site_the_url_is_requested(
    multilingual_functional, configured
):
    site_path = "/".join(multilingual_functional["portal"].getPhysicalPath())
    with sweep.held(site_path):
        wait_for(lambda: len(configured) >= 2)
    after = len(configured)
    time.sleep(0.3)
    assert len(configured) == after


def test_a_batch_requests_the_url_while_it_runs(
    multilingual_functional, configured, monkeypatch
):
    site_path = "/".join(multilingual_functional["portal"].getPhysicalPath())
    requested_during = []

    def finding(site):
        # The batch is under way: give the keep-alive time to be heard.
        wait_for(lambda: len(configured) >= 2)
        requested_during.append(len(configured))
        return []

    monkeypatch.setattr(sweep, "stale_pages", finding)
    sweep.batch(site_path)
    assert requested_during and requested_during[0] >= 2
    after = len(configured)
    time.sleep(0.3)
    assert len(configured) == after
