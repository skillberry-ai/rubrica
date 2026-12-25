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
    body: bytes | None = None  # a test's own reply body, else the default for the status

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
            default = b'{"ok": true}' if status == 200 else b'{"error": "nope"}'
            self._reply(status, type(self).body or default)

    do_POST = _handle
    do_GET = _handle

    def log_message(self, *args):  # keep pytest output clean
        pass


@pytest.fixture
def stub():
    _Stub.hits = []
    _Stub.status = 200
    _Stub.body = None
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


# -- the judge key never reaches an output, with sockets blocked ---------------------
#
# Each input below makes urllib or http.client raise an error whose own text quotes
# the key (measured: the review of this feature). These tests drive the real
# http_post and _OPENER -- not the fakes the scoring tests use -- with every socket
# refused, so nothing can leave the host, and check three layers separately:
# judge_config refuses the input; _call_failure never repeats the exception's text;
# and main() scrubs the key from everything it writes even if both were bypassed.

SECRET = "sk-live-0123456789abcdefSECRET"  # pragma: allowlist secret


@pytest.fixture
def _sockets_blocked(monkeypatch):
    import socket

    def refuse(*args, **kwargs):
        raise OSError("sockets are blocked in this test")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


# (environment, the exception the raw input makes http_post raise)
LEAKY_INPUTS = {
    "key-with-newline": (
        {"RUBRICA_JUDGE_API_KEY": SECRET + "\n", "RUBRICA_JUDGE_FORMAT": "openai"},
        ValueError,
    ),
    "key-with-cr": (
        {"RUBRICA_JUDGE_API_KEY": SECRET + "\rX", "RUBRICA_JUDGE_FORMAT": "openai"},
        ValueError,
    ),
    "userinfo-no-port": (
        {
            "RUBRICA_JUDGE_API_KEY": "k-ok-1",  # pragma: allowlist secret
            "RUBRICA_JUDGE_URL": f"https://user:{SECRET}@judge.example/v1",
        },
        http.client.InvalidURL,
    ),
    "query-key-and-space": (
        {
            "RUBRICA_JUDGE_API_KEY": "k-ok-1",  # pragma: allowlist secret
            "RUBRICA_JUDGE_URL": f"https://judge.example/v1?key={SECRET} x",
        },
        http.client.InvalidURL,
    ),
}


def _raw_cfg(environ):
    """The config judge_config would build if it did not refuse the input."""
    return {
        "key": environ["RUBRICA_JUDGE_API_KEY"],
        "url": environ.get("RUBRICA_JUDGE_URL") or verify.JUDGE_DEFAULT_URL,
        "format": environ.get("RUBRICA_JUDGE_FORMAT") or "anthropic",
        "model": "m",
        "structured": True,
    }


@pytest.mark.parametrize("case", sorted(LEAKY_INPUTS))
def test_judge_config_refuses_a_leaky_input_without_echoing_it(case):
    environ, _ = LEAKY_INPUTS[case]
    cfg, problem = verify.judge_config(environ)
    assert cfg is None
    assert "RUBRICA_JUDGE_" in problem
    assert SECRET not in problem


@pytest.mark.parametrize("case", sorted(LEAKY_INPUTS))
def test_the_raw_error_quotes_the_key_and_the_reported_one_does_not(case, _sockets_blocked):
    environ, expected_type = LEAKY_INPUTS[case]
    cfg = _raw_cfg(environ)
    url, headers, body = verify.judge_request(cfg, "s", "u")
    with pytest.raises(expected_type) as caught:
        http_post(url, headers, body, 1)
    # The leak is real: this is the text str(exc) used to copy into the refusal.
    assert SECRET in str(caught.value)
    assert SECRET not in verify._call_failure(caught.value)


@pytest.mark.parametrize("case", sorted(LEAKY_INPUTS))
def test_main_writes_no_key_even_past_judge_config(
    case, tmp_path, monkeypatch, capsys, _sockets_blocked
):
    """judge_config bypassed on purpose: the fixed messages and the scrub must hold alone."""
    from tests.unit.test_verify_judge import _contract, _write_package

    environ, _ = LEAKY_INPUTS[case]
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(verify, "judge_config", lambda env: (_raw_cfg(environ), None))
    argv, out = _write_package(tmp_path, _contract())
    assert verify.main(argv) == 2
    written = (out / "reward-detail.json").read_text()
    assert SECRET not in written
    assert SECRET not in capsys.readouterr().err


def test_an_unexpected_error_quoting_the_key_is_scrubbed(tmp_path, monkeypatch, capsys):
    """The safety net's traceback and message are scrubbed too."""
    from tests.unit.test_verify_judge import _contract, _write_package

    monkeypatch.setenv("RUBRICA_JUDGE_API_KEY", SECRET)

    def explode(*args, **kwargs):
        raise RuntimeError(f"something quoted {SECRET}")

    monkeypatch.setattr(verify, "http_post", explode)
    argv, out = _write_package(tmp_path, _contract())
    assert verify.main(argv) == 2
    detail = (out / "reward-detail.json").read_text()
    assert "internal error" in detail and SECRET not in detail
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "key", "expected"),
    [
        ("a sk-abcdef b sk-abcdef", "sk-abcdef", "a <redacted> b <redacted>"),
        ("Bearer sk-abcdef\n end", "sk-abcdef\n", "Bearer <redacted> end"),
        ("sk-abcdefsk-abcdef", "sk-abcdef", "<redacted><redacted>"),
        ("nothing to hide", "sk-abcdef", "nothing to hide"),
        ("abc stays", "abc", "abc stays"),
        ("no key set", "", "no key set"),
    ],
)
def test_redaction_cuts_out_every_occurrence_of_the_key(text, key, expected):
    """The last guard removes the key wherever it appears, and its stripped form
    too, which is how a key with a trailing newline reaches a header. A key under
    eight characters is left alone."""
    from rubrica.suite.verify import redact_judge_output

    assert (
        redact_judge_output(text, {"RUBRICA_JUDGE_API_KEY": key}) == expected
    )  # pragma: allowlist secret


# -- redaction happens before a text is cut, and never breaks the JSON ---------------

LONG_KEY = "sk-live-" + "k" * 42  # pragma: allowlist secret


@pytest.mark.parametrize(
    ("status", "prefix"),
    [(401, b'{"error": "'), (200, b'{"not_the_format": "')],
    ids=["error-body", "reply-not-in-the-format"],
)
def test_a_key_echoed_across_a_cut_leaves_no_prefix_behind(stub, status, prefix):
    """A body that echoes the key across the point where it is cut for display used
    to keep the key's first part: the text was cut first and redacted only later,
    when the cut-off key no longer matched. Through the real http_post and a stub."""
    base, handler = stub
    handler.status = status
    handler.body = prefix + b"x" * (466 - len(prefix)) + LONG_KEY.encode() + b' end"}'
    env = {
        "RUBRICA_JUDGE_API_KEY": LONG_KEY,
        "RUBRICA_JUDGE_URL": f"{base}/judge",
        "RUBRICA_JUDGE_STRUCTURED": "off",
    }
    from tests.unit.test_verify_judge import ANSWER, _contract

    _, problems = verify.run_judges(_contract(), ANSWER, env, post=http_post)
    assert problems
    assert LONG_KEY[:12] not in "; ".join(problems)


@pytest.mark.parametrize("key", ["true", "satisfied", "trajectory"])
def test_a_placeholder_key_that_is_a_common_word_keeps_reward_detail_valid_json(
    tmp_path, monkeypatch, key
):
    from tests.unit.test_verify_judge import SATISFIED, FakePost, _contract, _write_package

    monkeypatch.setattr(verify, "http_post", FakePost(SATISFIED))
    monkeypatch.setenv("RUBRICA_JUDGE_API_KEY", key)
    argv, out = _write_package(tmp_path, _contract())
    assert verify.main(argv) == 0
    detail = json.loads((out / "reward-detail.json").read_text())
    assert detail["judgements"]["a1"]["satisfied"] is True


def test_a_package_without_a_judge_writes_the_same_detail_whatever_the_key(tmp_path, monkeypatch):
    """Under smoke every verifier inherits the key, so a judge-free package must not
    have its reward-detail.json rewritten by redaction."""
    from tests.builders import minimal_suite_expected
    from tests.unit.test_verify_judge import _write_package

    written = []
    for i, key in enumerate([None, "trajectory"]):
        if key is None:
            monkeypatch.delenv("RUBRICA_JUDGE_API_KEY", raising=False)
        else:
            monkeypatch.setenv("RUBRICA_JUDGE_API_KEY", key)
        (tmp_path / str(i)).mkdir()
        argv, out = _write_package(tmp_path / str(i), minimal_suite_expected())
        assert verify.main(argv) == 0
        written.append((out / "reward-detail.json").read_text())
    assert written[0] == written[1]


# -- the key echoed in an escaped form, or as a field name the agent wrote -----------

ESCAPABLE_KEY = "AKfake/0123+abcd/XYZ9876"  # pragma: allowlist secret


@pytest.mark.parametrize(
    "echo",
    [
        b'{"error": "invalid x-api-key AKfake\\/0123+abcd\\/XYZ9876"}',
        b'{"error": "invalid key AKfake%2F0123%2Babcd%2FXYZ9876"}',
    ],
    ids=["json-slash-escaped", "percent-encoded"],
)
def test_a_key_echoed_escaped_is_redacted(stub, echo):
    """A gateway that echoes the key JSON-escaped (PHP writes / as \\/) or
    percent-encoded put the whole key in the output: only its literal form was
    matched. Through the real http_post and a stub answering 401."""
    base, handler = stub
    handler.status = 401
    handler.body = echo
    env = {"RUBRICA_JUDGE_API_KEY": ESCAPABLE_KEY, "RUBRICA_JUDGE_URL": f"{base}/judge"}
    from tests.unit.test_verify_judge import ANSWER, _contract

    _, problems = verify.run_judges(_contract(), ANSWER, env, post=http_post)
    text = "; ".join(problems)
    assert problems and "<redacted>" in text
    assert "XYZ9876" not in text


# More echoed forms of a key holding "/" and "+": lower-hex percent-encoding, "/"
# escaped as / or /, every character \u-escaped, and form encoding
# that keeps "+". Each stayed whole in the output.
_ALL_U_ESCAPED = "".join(f"\\u{ord(c):04x}" for c in ESCAPABLE_KEY)


@pytest.mark.parametrize(
    "form",
    [
        "AKfake%2f0123%2babcd%2fXYZ9876",
        "AKfake\\u002f0123+abcd\\u002fXYZ9876",
        "AKfake\\u002F0123+abcd\\u002FXYZ9876",
        _ALL_U_ESCAPED,
        "AKfake%2F0123+abcd%2FXYZ9876",
    ],
    ids=["lower-hex-percent", "u002f", "u002F", "all-u-escaped", "form-keeps-plus"],
)
def test_a_key_echoed_in_another_encoded_form_is_redacted(stub, form):
    base, handler = stub
    handler.status = 401
    handler.body = ('{"error": "invalid key ' + form + '"}').encode()
    env = {"RUBRICA_JUDGE_API_KEY": ESCAPABLE_KEY, "RUBRICA_JUDGE_URL": f"{base}/judge"}
    from tests.unit.test_verify_judge import ANSWER, _contract

    _, problems = verify.run_judges(_contract(), ANSWER, env, post=http_post)
    text = "; ".join(problems)
    assert problems and "<redacted>" in text
    assert form not in text


def test_a_key_as_a_field_name_of_an_object_valued_tool_name_is_redacted(tmp_path, monkeypatch):
    """A transcript's tool name can be an object, and it is copied into
    trajectory.actual as it came."""
    from tests.unit.test_verify_judge import SATISFIED, FakePost, _contract, _write_package

    monkeypatch.setattr(verify, "http_post", FakePost(SATISFIED))
    monkeypatch.setenv("RUBRICA_JUDGE_API_KEY", SECRET)
    argv, out = _write_package(tmp_path, _contract())
    logs = tmp_path / "agent" / "t.jsonl"
    lines = [json.loads(line) for line in logs.read_text().splitlines()]
    lines[0]["message"]["content"][0]["name"] = {SECRET: "x"}
    logs.write_text("\n".join(json.dumps(line) for line in lines), "utf-8")
    verify.main(argv)
    assert SECRET not in (out / "reward-detail.json").read_text()


def test_two_field_names_that_redact_alike_keep_both_values(tmp_path, monkeypatch):
    """Two arg names that both become <redacted> used to keep only one value."""
    from tests.unit.test_verify_judge import SATISFIED, FakePost, _contract, _write_package

    monkeypatch.setattr(verify, "http_post", FakePost(SATISFIED))
    monkeypatch.setenv("RUBRICA_JUDGE_API_KEY", ESCAPABLE_KEY)
    argv, out = _write_package(tmp_path, _contract())
    logs = tmp_path / "agent" / "t.jsonl"
    lines = [json.loads(line) for line in logs.read_text().splitlines()]
    escaped = ESCAPABLE_KEY.replace("/", "\\/")
    lines[0]["message"]["content"][0]["input"] = {ESCAPABLE_KEY: "first", escaped: "second"}
    logs.write_text("\n".join(json.dumps(line) for line in lines), "utf-8")
    assert verify.main(argv) == 0
    detail = json.loads((out / "reward-detail.json").read_text())
    args = detail["trajectory"]["actual"][0]["args"]
    assert sorted(args.values()) == ["first", "second"]
    assert "XYZ9876" not in json.dumps(args)


def test_a_key_used_as_a_field_name_in_the_agents_tool_args_is_redacted(tmp_path, monkeypatch):
    """trajectory.actual copies the agent's own arg objects, keys included, so an
    agent holding the key could write it as a field name, which value redaction
    never reached."""
    from tests.unit.test_verify_judge import SATISFIED, FakePost, _contract, _write_package

    monkeypatch.setattr(verify, "http_post", FakePost(SATISFIED))
    monkeypatch.setenv("RUBRICA_JUDGE_API_KEY", SECRET)
    argv, out = _write_package(tmp_path, _contract())
    logs = tmp_path / "agent" / "t.jsonl"
    lines = [json.loads(line) for line in logs.read_text().splitlines()]
    lines[0]["message"]["content"][0]["input"] = {SECRET: SECRET, "nested": {SECRET: 1}}
    logs.write_text("\n".join(json.dumps(line) for line in lines), "utf-8")
    assert verify.main(argv) == 0
    assert SECRET not in (out / "reward-detail.json").read_text()
