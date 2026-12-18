"""A stand-in for Google's Cloud Translation Basic (v2) endpoint, for tests:
this package's, and any suite that runs a Plone with the package installed
(a CI's end-to-end tests), so nothing calls Google or needs a key.

Each text comes back with the target language and a colon before each
field's words (`<p>fr:One</p>`), markup and translate="no" kept, as Google
keeps them, so a Plone can write it back; unless a reply is queued (`reply`,
`error`), which is used once. Every request is kept (`requests`).

In a test: `with FakeGoogle() as google:` and point the translator at
`google.url`. From a shell, for a Plone started beside it:

    python -m collective.blockpagetranslator.fake_google [port]

prints its URL; set BLOCKPAGETRANSLATOR_GOOGLE_URL (translators.py) to it in
that Plone's environment.
"""

from collective.blockpagetranslator.translators import mark
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer

import json
import re
import sys
import threading


PATH = "/language/translate/v2"
# A model as Google takes it: its path names a project (any id; "-" is
# refused, as Google refused it, with 400 Invalid Value).
MODEL = re.compile(r"projects/[a-z0-9][a-z0-9-]*/locations/[a-z0-9-]+/models/.+")


class FakeGoogle:
    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.requests: list[dict] = []
        self.replies: list[tuple[int, dict, dict]] = []
        self.lock = threading.Lock()
        self.server = ThreadingHTTPServer((host, port), self._handler())
        self.url = f"http://{host}:{self.server.server_port}{PATH}"
        self.thread: threading.Thread | None = None

    def reply(self, status: int, payload: dict, headers: dict | None = None) -> None:
        """Answer the next request with `payload` and `status`, and `headers`."""
        with self.lock:
            self.replies.append((status, payload, headers or {}))

    def error(
        self, code: int, message: str, headers: dict | None = None, **more
    ) -> None:
        """Answer the next request with an error, as Google writes one; `more`,
        the error's other fields (status, errors, details)."""
        self.reply(code, {"error": {"code": code, "message": message, **more}}, headers)

    def reply_raw(self, status: int, body: bytes) -> None:
        """Answer the next request with `body` as it is, not as JSON: what a
        proxy in front of Google may send."""
        with self.lock:
            self.replies.append((status, body, {}))

    def start(self) -> "FakeGoogle":
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self) -> "FakeGoogle":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    def _answer(self, body: dict) -> tuple[int, dict, dict]:
        with self.lock:
            if self.replies:
                return self.replies.pop(0)
        if "model" in body and not MODEL.fullmatch(body["model"]):
            return 400, {"error": {"code": 400, "message": "Invalid Value"}}, {}
        return (
            200,
            {
                "data": {
                    "translations": [
                        {"translatedText": text}
                        for text in mark(body["q"], f"{body['target']}:")
                    ]
                }
            },
            {},
        )

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                with fake.lock:
                    fake.requests.append({
                        "path": self.path,
                        "headers": dict(self.headers),
                        "body": body,
                    })
                if self.path.split("?")[0] != PATH:
                    status, payload, headers = (
                        404,
                        {"error": {"code": 404, "message": "Not Found"}},
                        {},
                    )
                else:
                    status, payload, headers = fake._answer(body)
                raw = isinstance(payload, bytes)
                data = payload if raw else json.dumps(payload).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header(
                    "Content-Type", "text/html" if raw else "application/json"
                )
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        return Handler


def main(argv: list[str] = sys.argv) -> int:
    port = int(argv[1]) if len(argv) > 1 else 0
    fake = FakeGoogle(port=port)
    print(fake.url, flush=True)
    try:
        fake.server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        fake.server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
