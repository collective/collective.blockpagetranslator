"""A batch's answer cut short (its server suspended mid-batch: Fly's
autostop) or not JSON ends the chain as any failed request does: logged,
for the watch to pick up. It raised out of the chain's thread instead, with
a traceback and no "chain stopped" line."""

from collective.blockpagetranslator import chain

import logging
import pytest
import re
import socket
import threading


SECRET = "chain-secret"  # noqa: S105 - a test's


def serve_once(answer: bytes) -> tuple[str, threading.Thread]:
    """A server on localhost that reads one request, writes `answer` and
    closes the connection."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def serve():
        connection, _ = listener.accept()
        with connection:
            received = b""
            while b"\r\n\r\n" not in received:
                received += connection.recv(65536)
            head, body = received.split(b"\r\n\r\n", 1)
            length = int(re.search(rb"Content-Length: (\d+)", head, re.I).group(1))
            while len(body) < length:
                body += connection.recv(65536)
            connection.sendall(answer)
        listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    host, port = listener.getsockname()
    return f"http://{host}:{port}", thread


@pytest.mark.parametrize(
    "answer",
    [
        # Two bytes of the hundred it promised (http.client.IncompleteRead).
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
        b"Content-Length: 100\r\n\r\n{}",
        # Not JSON: a proxy's page.
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
        b"Content-Length: 13\r\n\r\n<html></html>",
    ],
    ids=["cut-short", "not-json"],
)
def test_a_broken_answer_ends_the_chain_logged(answer, monkeypatch, caplog):
    url, thread = serve_once(answer)
    monkeypatch.setenv(chain.URL, url)
    monkeypatch.setenv(chain.SECRET, SECRET)

    with caplog.at_level(logging.ERROR, logger="collective.blockpagetranslator"):
        chain.send("/plone")

    thread.join(timeout=5)
    assert "the sweep's chain stopped" in caplog.text


def test_a_connection_reset_while_the_answer_is_read_ends_the_chain_logged(
    monkeypatch, caplog
):
    """A server suspended while the chain reads its answer resets it."""

    def reset(*args, **kwargs):
        raise ConnectionResetError(54, "Connection reset by peer")

    monkeypatch.setenv(chain.URL, "http://127.0.0.1:9")
    monkeypatch.setenv(chain.SECRET, SECRET)
    monkeypatch.setattr(chain.urllib.request, "urlopen", reset)

    with caplog.at_level(logging.ERROR, logger="collective.blockpagetranslator"):
        chain.send("/plone")

    assert "the sweep's chain stopped" in caplog.text
