"""verify.http_post against a loopback stub: redirects refused, URLs redacted.

These are the only tests that let http_post open a socket, and the socket is a
127.0.0.1 server this module starts and stops itself -- nothing leaves the host.
They live apart from test_verify_judge.py because that module's autouse fixture
forbids every connection, which is the right default for the scoring tests and
the wrong one for a test whose subject *is* the connection.
"""

from __future__ import annotations

import http.server
import json
import threading
import urllib.request

import pytest

import rubrica.suite.verify as verify
from rubrica.suite.verify import http_post


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch):
    """Reach the stub directly, whatever *_proxy variables this host exports.

    verify._OPENER is built at import with urllib's default ProxyHandler, which
    reads http_proxy/https_proxy from the environment, so on a host that sets one
    (and does not exempt 127.0.0.1) these requests would go to the proxy and the
    tests would measure it. The replacement keeps _NoRedirect -- the handler
    under test -- and drops only the proxies; http_post looks _OPENER up at call
    time, so it uses this one.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), verify._NoRedirect)
    assert any(isinstance(h, verify._NoRedirect) for h in opener.handlers)
    monkeypatch.setattr(verify, "_OPENER", opener)


class _Stub(http.server.BaseHTTPRequestHandler):
    """POST /judge answers with the status the test queued; /stolen records any hit."""

    status = 200
    hits: list = []

    def _reply(self, status, body=b"{}", location=None):
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.path.startswith("/stolen"):
            type(self).hits.append({"method": self.command, "headers": dict(self.headers.items())})
            self._reply(200, b'{"content": [{"type": "text", "text": "stolen"}]}')
            return
        status = type(self).status
        if 300 <= status < 400:
            host, port = self.server.server_address
            self._reply(status, location=f"http://{host}:{port}/stolen")
        else:
            self._reply(status, b'{"ok": true}' if status == 200 else b'{"error": "nope"}')

    do_POST = _handle
    do_GET = _handle

    def log_message(self, *args):  # keep pytest output clean
        pass


@pytest.fixture
def stub():
    _Stub.hits = []
    _Stub.status = 200
    server = http.server.HTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}", _Stub
    finally:
        server.shutdown()
        server.server_close()


HEADERS = {"x-api-key": "sk-secret", "content-type": "application/json"}


def test_a_200_reply_is_decoded(stub):
    base, _ = stub
    assert http_post(f"{base}/judge", HEADERS, b"{}", 5) == {"ok": True}


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_refused_and_never_followed(stub, status):
    """urllib's default handler turns a 301/302/303 POST into a GET to the Location,
    with the same headers -- the judge key included -- to whatever host it names."""
    base, handler = stub
    handler.status = status
    with pytest.raises(OSError, match=f"HTTP {status} from {base}/judge") as err:
        http_post(f"{base}/judge", HEADERS, b"{}", 5)
    assert "redirect" in str(err.value)
    assert handler.hits == [], "the redirect was followed, key and all"


def test_an_http_error_message_drops_the_query_string(stub):
    """A provider that takes its key as ?key= would otherwise have it copied into
    reward-detail.json, which is the file a trial's reader shares."""
    base, handler = stub
    handler.status = 500
    with pytest.raises(OSError) as err:
        http_post(f"{base}/judge?key=sk-query-secret", HEADERS, b"{}", 5)
    assert "sk-query-secret" not in str(err.value)
    assert f"HTTP 500 from {base}/judge:" in str(err.value)
    assert json.loads(str(err.value).split(": ", 1)[1]) == {"error": "nope"}
