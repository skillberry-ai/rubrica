"""The console's HTTP server: a JSON API, the single-page UI, and the report pages.

It binds to 127.0.0.1 by default, and that matters more now than when this was a
viewer: the server can start model dispatches, which spend money, and the run
directories hold copies of the target's corpus in `00-inputs/`.

Two checks stand between a web page and a dispatch, because being on loopback is
not enough on its own -- any page open in the same browser can send requests to
127.0.0.1:

- **A per-process token on every POST**, in the `X-Rubrica-Token` header. The
  token is written into the UI page this server serves; another site's script can
  send a request here but cannot read that page, so it cannot learn the token.
- **The `Host` header must name this server**, on every request and on every
  bind: a loopback name (`127.0.0.1`, `localhost`, `[::1]`), the bound address
  when it is a specific one, or a name the operator listed with `--allow-host`,
  each with the bound port. That closes DNS rebinding, where a hostile domain
  re-points itself at this machine so the browser treats this server as
  same-origin with it. An `Origin` header, when present, must match too.

Nothing here writes a run artifact: every action is a `jobs.Console` call, which
runs the `rubrica` CLI or `scripts/dispatch-stage.sh` as a subprocess.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import math
import mimetypes
import os
import re
import secrets
import socket
import sys
import time
import traceback
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from rubrica import brief, summary, survey, target_brief, validate, waivers
from rubrica.artifacts import NOT_JSON_ERRORS, NotRegularFile
from rubrica.paths import RunPaths
from rubrica_console import credentials, pipeline
from rubrica_console.credentials import json_type_words
from rubrica_console.jobs import Console, ConsoleError, Options, expand_path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
# bandit B105 -- not a credential. B105 matches on the *name*; this is the name of
# the header the per-launch token travels in, and the token itself is minted at start.
TOKEN_HEADER = "X-Rubrica-Token"  # nosec B105
_MAX_BODY = 1 << 20
# The names a Host header may carry on every bind, as they appear in that header
# (an IPv6 literal in brackets), without the port.
_LOOPBACK_HOST_NAMES = ("127.0.0.1", "localhost", "[::1]")
# Binds that mean "every interface": not a name any client could put in Host.
_WILDCARD_BINDS = {"", "0.0.0.0", "::"}  # nosec B104 -- matched against, never bound here
# What an --allow-host name may be made of: a DNS name or IPv4 address, or an
# IPv6 literal in brackets. No scheme, path, port, user or whitespace.
_HOST_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?|\[[0-9A-Fa-f:.]+\]")


def check_allow_host(name: str) -> str:
    """One `--allow-host` value, lowercased, or ValueError naming what is wrong.

    Refused rather than tidied: `http://box` or `box:8765` would otherwise become a
    name no Host header ever carries, and the operator would see a 403 with no hint.
    """
    if not isinstance(name, str) or not name:
        raise ValueError("--allow-host needs a host name, got an empty value")
    if "://" in name or "/" in name:
        raise ValueError(f"--allow-host takes a bare host name, not a URL or path: {name!r}")
    if _HOST_NAME.fullmatch(name) is None:
        # A ":" outside brackets is a port (or an unbracketed IPv6 address).
        raise ValueError(
            f"--allow-host takes a bare host name with no port "
            f"(an IPv6 address in brackets): {name!r}"
        )
    return name.lower()


def check_port(port: int) -> int:
    """A port number, or ValueError if it is outside 0-65535.

    socket.bind raises OverflowError for such a port, which no caller catches as
    an operator's mistake; a ValueError naming `--port` is.
    """
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError(f"--port must be between 0 and 65535, got {port!r}")
    return port


def _allowed_host_names(bound: str, allow_hosts) -> frozenset[str]:
    if isinstance(allow_hosts, str):
        # A bare string would iterate as its letters, allowing "b", "o", "x" for "box".
        raise ValueError(f"--allow-host names must be a list, got the string {allow_hosts!r}")
    names = set(_LOOPBACK_HOST_NAMES)
    if bound not in _WILDCARD_BINDS:
        names.add(f"[{bound}]" if ":" in bound else bound)
    names.update(check_allow_host(h) for h in allow_hosts)
    return frozenset(n.lower() for n in names)


# A client that went away mid-request. Not ConnectionError as a whole: a refused
# outbound connection is a different thing and should still be reported.
_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
# How long one read or write on a request socket may wait. Without it, a valid
# Content-Length whose body never arrives held its handler thread until the client
# hung up. Every page and API call sends its whole body at once and gets a quick
# answer (the log view polls, it does not hold a request open), so ten seconds of
# silence on loopback means a stalled client, not a slow one.
_SOCKET_TIMEOUT = 10.0
# How much of a log one poll returns. A dispatch log is a stream-json transcript
# and can run to megabytes; the UI asks for the tail and then follows it.
_LOG_CHUNK = 256 * 1024
# The most file paths one expansion returns. The picker only shows a count, so
# this bounds the response, not what a run may read.
_EXPAND_CAP = 5000
# How long and how far one count may walk before it answers "at least N".
_EXPAND_SECONDS = 3.0
_EXPAND_WALK_CAP = 50_000


def _static(name: str) -> bytes:
    return resources.files("rubrica_console").joinpath("static", name).read_bytes()


def _report_nav(name: str, current: str) -> str:
    base = f"/runs/{escape(name)}"
    links = [("/#/run/" + escape(name), "← Console"), (f"{base}/", "Run summary")]
    links += [(f"{base}/gate/{g}", f"Gate {g}") for g in brief.GATES]
    links += [(f"{base}/target-brief.html", "Target brief")]
    items = " ".join(
        f'<a href="{href}"{" aria-current=page" if href == current else ""}>{escape(label)}</a>'
        for href, label in links
    )
    return (
        '<nav id="rubrica-console-nav" style="position:sticky;top:0;z-index:10;display:flex;'
        "flex-wrap:wrap;gap:12px;align-items:center;padding:8px 16px;margin:-8px -8px 16px;"
        "background:Canvas;color:CanvasText;border-bottom:1px solid GrayText;"
        f'font:14px system-ui,sans-serif"><strong>{escape(name)}</strong> {items}</nav>'
        "<style>#rubrica-console-nav a{color:LinkText}"
        "#rubrica-console-nav a[aria-current]{font-weight:700;text-decoration:none}</style>"
    )


def decorate(page: str, nav: str) -> str:
    """`page` with a navigation bar added after `<body>`; nothing else changes.

    Inserted around the renderer's markup rather than threaded into it, so
    `run-summary` and `target-brief` write byte-for-byte the pages they always
    have, and this view cannot drift from them.
    """
    if "<body>" in page:
        return page.replace("<body>", "<body>" + nav, 1)
    return nav + page


def _text_page(title: str, body: str) -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title></head>"
        '<body style="font:15px system-ui,sans-serif;margin:8px 24px">'
        f"<h1>{escape(title)}</h1>{body}</body></html>"
    )


_NOT_REGULAR = "not a regular file: "


def _gate_text(run: RunPaths, gate: int) -> str:
    """The gate brief, or a short line when an artifact it reads is a FIFO or device.

    brief re-raises NotRegularFile for the CLI (exit 2 naming the file); the
    console is a report, so it answers 200 naming the file relative to the run
    folder -- never the absolute path.
    """
    try:
        return brief.gate_brief(run, gate)
    except NotRegularFile as err:
        name = "an artifact"
        text = str(err)
        if text.startswith(_NOT_REGULAR):
            with contextlib.suppress(ValueError):
                name = Path(text[len(_NOT_REGULAR) :]).relative_to(run.root).as_posix()
        return f"{name} is not a regular file"


def _gate_page(run: RunPaths, gate: int) -> str:
    text = _gate_text(run, gate)
    return _text_page(
        f"{run.root.name} — gate {gate}",
        f'<pre style="white-space:pre-wrap;font:13px ui-monospace,monospace">{escape(text)}</pre>',
    )


def _whole(query: dict[str, str], name: str, default: int) -> int:
    """A query parameter as an int, or a 409 that names it.

    A bare `int()` here let `?offset=undefined` -- a front-end bug, not a server
    fault -- reach `_handle`'s catch-all as a 500 with a traceback.
    """
    raw = query.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConsoleError(f"{name} must be a whole number") from None


def _budget(raw: object) -> str | None:
    """A request's budget as the clean number `claude --max-budget-usd` gets, or None.

    Parsed once and checked with `isfinite`: the old `float(raw) <= 0` test let
    "nan", "inf" and "1e999" through (every comparison with nan is False, and inf
    is not <= 0), so a run the human thought was capped could have no ceiling. The
    parsed value is what is forwarded, not the raw text, so " 5 " becomes "5". A
    JSON `true` is refused rather than read as one dollar.
    """
    if raw is None or raw == "":
        return None
    try:
        if isinstance(raw, bool):
            raise TypeError
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ConsoleError("a budget is a positive number of dollars") from None
    if not (math.isfinite(value) and value > 0):
        raise ConsoleError("a budget is a positive number of dollars")
    text = repr(value)
    return text[:-2] if text.endswith(".0") else text


def _text(body: dict, name: str) -> str:
    """A request field that must be a string, as given; missing or null is "".

    Checked by name because the page always sends strings but a scripted call need
    not: a list note reached `" ".join(note.split())` as an AttributeError, so a 500
    with a traceback, and a list `check` reached the `waive` argv. Not trimmed here:
    each consumer already decides what whitespace means for its own field.
    """
    raw = body.get(name)
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ConsoleError(f"{name} is {json_type_words(raw)}, not a string")
    if "\0" in raw:
        # Notes, waive fields and reasons go into a `rubrica` argv, where a NUL
        # raises ValueError in the job's thread after the request was accepted.
        raise ConsoleError(f"{name} holds a NUL character")
    return raw


def _choice(body: dict, name: str) -> str | None:
    """A trimmed string field, or None when it is blank.

    Only a missing key, null, or a string that trims to nothing counts as blank.
    `body.get(name) or default` also read `0`, `false` and `[]` as blank, so a
    wrong-typed model silently dispatched with the default one; and `.strip()` on
    a list or a number raised, which answered 500. Refused by type instead, as
    `_budget` does.
    """
    text = _text(body, name).strip()
    return text or None


def _opts(console: Console, body: dict) -> Options:
    effort = _choice(body, "effort") or console.defaults.effort
    if effort not in validate.manifest_stage_efforts():
        raise ConsoleError(f"effort must be one of {validate.manifest_stage_efforts()}")
    budget = _budget(body.get("budget"))
    model = _choice(body, "model") or console.defaults.model.strip()
    if not model or any(c.isspace() for c in model):
        raise ConsoleError("a model id has no spaces")
    # Checked here too: `jobs` hands `str(opts.agents)` to `rubrica smoke`, so a
    # list became the roster path "['a']" and failed later as "no such file".
    return Options(model=model, effort=effort, budget=budget, agents=_choice(body, "agents"))


def _is_continuation(byte: int) -> bool:
    return byte & 0b1100_0000 == 0b1000_0000


def _char_start(data: bytes, pos: int) -> int:
    """Move `pos` forward past at most three UTF-8 continuation bytes, the most a
    character can carry, so a run of stray ones in a broken file is not skipped."""
    for _ in range(3):
        if pos < len(data) and _is_continuation(data[pos]):
            pos += 1
    return pos


def _char_end(data: bytes, start: int, end: int) -> int:
    """Pull `end` back to just before a character the cut leaves incomplete.

    Only a valid lead byte followed by fewer continuation bytes than it needs
    counts as cut; anything else is left for the decoder to replace. When pulling
    back would leave nothing although the rest of the character is in `data`
    (a chunk smaller than one character), `end` is pushed forward over it
    instead, so the reader always makes progress."""
    for back in range(1, 4):
        lead = end - back
        if lead < start:
            break
        byte = data[lead]
        if _is_continuation(byte):
            continue
        if 0xC2 <= byte <= 0xDF:
            need = 2
        elif 0xE0 <= byte <= 0xEF:
            need = 3
        elif 0xF0 <= byte <= 0xF4:
            need = 4
        else:
            break
        if back >= need:
            break
        if lead > start:
            return lead
        full = lead + need
        if full <= len(data) and all(_is_continuation(b) for b in data[end:full]):
            return full
        return lead
    return end


# Types served as what they are, because no browser runs script in them. Everything
# else -- text/html, image/svg+xml, application/xhtml+xml, any XML (which can pull in
# XHTML or an XSLT), and anything unknown -- goes out as plain text or raw bytes.
# An allow-list, not a deny-list: a corpus file is copied into the run as-is, and the
# run summary links straight to it, so one missed scripting type is script on the
# console's own origin. Measured before this list: an .svg came back image/svg+xml.
_INERT_TYPES = {
    "text/plain": "text/plain; charset=utf-8",
    "application/json": "application/json; charset=utf-8",
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/gif": "image/gif",
    "image/webp": "image/webp",
}


def _inert_content_type(name: str, body: bytes) -> str:
    """The Content-Type a run file is served with: its own if inert, else text or bytes."""
    guessed = mimetypes.guess_type(name)[0]
    if guessed in _INERT_TYPES:
        return _INERT_TYPES[guessed]
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        return "application/octet-stream"
    return "text/plain; charset=utf-8"


class _Stalled(Exception):
    """The client stopped sending mid-body: drop the connection, answer nothing."""


class Handler(BaseHTTPRequestHandler):
    console: Console
    token: str
    root: Path  # the file picker's root
    bound_host: str
    # Host names (no port) a request's Host header may carry: see _host_ok.
    allowed_host_names: frozenset[str]

    server_version = "rubrica-console"
    # StreamRequestHandler.setup applies this to the connection's socket. A timed
    # out request line is already handled by the stdlib (it closes the connection);
    # a timed out body read is turned into _Stalled in _body, and a timed out
    # write is caught in _send.
    timeout = _SOCKET_TIMEOUT

    def log_message(self, format, *args):
        # Quiet: the UI polls every two seconds per open tab, and one line per
        # poll would drown the URL line an operator needs. Errors still reach
        # stderr through the traceback in _dispatch.
        return

    # -- plumbing ------------------------------------------------------------

    def _send(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        head: bool = False,
        extra_headers: dict[str, str] | None = None,
    ):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if not head:
                self.wfile.write(body)
        except (*_GONE, TimeoutError):
            # The browser stopped waiting (or stopped reading, until the socket
            # timeout ran out) -- a closed picker, a page left, a newer
            # count superseding this one. Normal, not an error: there is nobody to
            # answer, so stop. Measured before this catch: the write raised
            # BrokenPipeError, _handle's catch-all then tried to send a 500 down the
            # same dead socket, and each dropped request printed two tracebacks.
            self.close_connection = True

    def _json(self, status: HTTPStatus, data, head: bool = False):
        body = json.dumps(data, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", head)

    def _html(self, status: HTTPStatus, page: str, head: bool = False):
        self._send(status, page.encode("utf-8"), "text/html; charset=utf-8", head)

    def _host_ok(self) -> bool:
        # Checked on every bind, not only on loopback. `--host 0.0.0.0` also
        # listens on 127.0.0.1, so a DNS-rebinding page in the operator's own
        # browser reaches it exactly as it would a loopback bind -- and `GET /`
        # hands whoever it serves the token, so skipping the check there let any
        # Host read the token and start paid dispatches. Being reachable from
        # another machine by name is what `--allow-host` is for: a name nobody
        # listed is refused, the token page included.
        port = self.server.server_address[1]
        allowed = {f"{name}:{port}" for name in self.allowed_host_names}
        # Host names are case-insensitive; the allow-list is stored lowercased.
        host = self.headers.get("Host", "").lower()
        if host not in allowed:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in {f"http://{h}" for h in allowed}

    def _segments(self) -> list[str]:
        # Split before unquoting, so a step id carrying an encoded "/" (round-1/propose)
        # stays one segment.
        raw = urlsplit(self.path).path
        # `surrogateescape`, not unquote's default `replace`: a folder listing links
        # a non-UTF-8 file name by its raw bytes, and decoding them this way gives
        # back the very string `iterdir` returned (`os.fsdecode`), so `_file` opens
        # that file. `replace` turned the byte into U+FFFD, a name nothing has.
        return [unquote(s, errors="surrogateescape") for s in raw.split("/") if s]

    def _query(self) -> dict[str, str]:
        return {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def _body(self) -> dict:
        raw_length = (self.headers.get("Content-Length") or "0").strip()
        # ASCII digits only. A bare `int()` turned "abc" into a 500 with a
        # traceback, and let "-5" past the size check into `rfile.read(-5)`,
        # which reads until the client hangs up and so held the handler thread.
        # `int()` also takes "+5", "1_0" and non-ASCII digits, none of which is
        # a Content-Length a well-behaved client sends.
        if not (raw_length.isascii() and raw_length.isdigit()):
            # The body's extent is unknown, so the connection cannot be reused.
            self.close_connection = True
            raise ConsoleError("Content-Length must be a non-negative whole number")
        length = int(raw_length)
        if length > _MAX_BODY:
            # The unread body would be parsed as the next request on this connection.
            self.close_connection = True
            raise ConsoleError("request body too large")
        try:
            raw = self.rfile.read(length) if length else b"{}"
        except TimeoutError:
            # A valid length whose body never (fully) arrived. Only the read is
            # caught, so a timeout raised by anything else stays a reported 500.
            self.close_connection = True
            raise _Stalled from None
        try:
            data = json.loads(raw or b"{}")
        except NOT_JSON_ERRORS:
            raise ConsoleError("the request body is not JSON") from None
        if not isinstance(data, dict):
            raise ConsoleError("the request body must be a JSON object")
        return data

    # -- verbs ---------------------------------------------------------------

    def do_HEAD(self):
        self._handle("GET", head=True)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method: str, head: bool = False):
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "unexpected Host or Origin"}, head)
        if method == "POST" and not secrets.compare_digest(
            self.headers.get(TOKEN_HEADER, ""), self.token
        ):
            return self._json(HTTPStatus.FORBIDDEN, {"error": "missing or wrong console token"})
        try:
            if method == "GET":
                return self._get(head)
            return self._post()
        except (*_GONE, _Stalled):
            # Raised while reading the request body, before any reply: same case.
            # A stalled body gets no reply either: the client is not reading one.
            self.close_connection = True
            return None
        except ConsoleError as exc:
            return self._json(HTTPStatus.CONFLICT, {"error": str(exc)}, head)
        except Exception as exc:
            traceback.print_exc()
            return self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": f"{type(exc).__name__}: {exc}"},
                head,
            )

    # -- GET -----------------------------------------------------------------

    def _get(self, head: bool):
        seg = self._segments()
        if not seg or seg == ["index.html"]:
            page = _static("index.html").decode("utf-8").replace("__RUBRICA_TOKEN__", self.token)
            return self._html(HTTPStatus.OK, page, head)
        if seg[0] == "static" and len(seg) == 2 and seg[1] in ("app.js", "app.css"):
            kind = "text/javascript" if seg[1].endswith(".js") else "text/css"
            return self._send(HTTPStatus.OK, _static(seg[1]), f"{kind}; charset=utf-8", head)
        if seg[0] == "api":
            return self._json(HTTPStatus.OK, self._api_get(seg[1:]), head)
        if seg[0] == "runs" and len(seg) >= 2:
            return self._report(seg[1], seg[2:], head)
        return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"}, head)

    def _api_get(self, seg: list[str]):
        c = self.console
        if seg == ["state"]:
            return {
                "runs_dir": str(c.runs_dir),
                "lab": str(c.lab),
                "root": str(self.root),
                "runs": [self._run_row(n) for n in c.list_runs()],
                "defaults": {"model": c.defaults.model, "effort": c.defaults.effort},
                "efforts": list(validate.manifest_stage_efforts()),
                "max_parallel": c.max_parallel,
                "prompt_ready": c.prompt_ready(),
                "prompt_reason": "" if c.prompt_ready() else c.prompt_unavailable_reason(),
                "waivable_checks": list(waivers.WAIVABLE_CHECKS),
                "remedies": list(waivers.remedy_choices()),
            }
        if len(seg) == 2 and seg[0] == "runs":
            return self._run_detail(seg[1])
        if seg == ["credentials"]:
            return self._credentials_view()
        if len(seg) == 3 and seg[0] == "runs" and seg[2] == "spec":
            return c.run_spec(seg[1])
        if len(seg) == 3 and seg[0] == "runs" and seg[2] == "preview":
            return {"steps": [s.as_dict() for s in c.preview_to_gate(seg[1])]}
        if len(seg) == 4 and seg[0] == "runs" and seg[2] == "gate":
            gate = self._gate_number(seg[3])
            return {
                "text": _gate_text(c.run_paths(seg[1]), gate),
                "history": c.gate_history(seg[1], gate),
            }
        if len(seg) == 2 and seg[0] == "jobs":
            return c.job_view(seg[1])
        if len(seg) == 3 and seg[0] == "jobs" and seg[2] == "log":
            return self._log(seg[1])
        if seg == ["fs"]:
            q = self._query()
            return self._fs(q.get("path") or str(self.root), hidden=q.get("hidden") == "1")
        raise ConsoleError("no such API path")

    def _credentials_view(self) -> dict:
        store = self.console.credentials
        # The store's view, not an empty one, when `load` refuses the file: the form
        # posts every field it shows, so an empty view saved over the base URL,
        # auth kind and good headers.
        view = store.view()
        view["path"] = str(store.path)
        view["insecure"] = store.insecure()
        return view

    def _run_row(self, name: str) -> dict:
        try:
            steps = self.console.steps(name)
        except Exception as exc:  # one broken run must not hide the others
            return {"name": name, "error": f"{type(exc).__name__}: {exc}"}
        nxt = pipeline.next_step(steps)
        active = self.console.active_job(name)
        # What the run is about, for a card a human can recognise; a run whose
        # inputs cannot be read back still lists, just without a target.
        try:
            spec = self.console.run_spec(name)
        except Exception:
            spec = {}
        phases: dict[str, list[int]] = {}
        for s in steps:
            done_total = phases.setdefault(s.phase, [0, 0])
            done_total[0] += s.status == pipeline.DONE
            done_total[1] += 1
        return {
            "name": name,
            "target": spec.get("target_name") or "",
            "interface": spec.get("target_interface") or "",
            "mode": spec.get("mode") or "",
            "phases": [{"phase": k, "done": v[0], "total": v[1]} for k, v in phases.items()],
            "failed": any(s.status == pipeline.FAILED for s in steps),
            "done": sum(s.status == pipeline.DONE for s in steps),
            "total": len(steps),
            "next": nxt.title if nxt else "complete",
            "next_kind": nxt.kind if nxt else None,
            "running": active.title if active else None,
            "cost": self.console.run_cost(name),
        }

    def _run_detail(self, name: str) -> dict:
        c = self.console
        steps = c.steps(name)
        active = c.active_job(name)
        row = self._run_row(name)
        # Every job view goes through the console's locked `view`: a fan-out's job
        # thread adds members while this poll reads them.
        return {
            "name": name,
            "target": row.get("target", ""),
            "interface": row.get("interface", ""),
            "mode": row.get("mode", ""),
            "phases": row.get("phases", []),
            "root": str(c.run_paths(name).root),
            "steps": [s.as_dict() for s in steps],
            "next": (pipeline.next_step(steps) or pipeline.Step("", "", "")).id or None,
            "active": c.view(active) if active else None,
            "jobs": c.job_views(name, 40),
            "cost": c.run_cost(name),
            "ledger": c.ledger_view(name),
        }

    def _gate_number(self, raw: str) -> int:
        # Match the segment against each gate's ASCII spelling, never str.isdigit:
        # isdigit accepts "²" (which int() then rejects, a 500) and "١" / "２" /
        # "01" (which int() reads as a gate the URL never spelled, so a POST could
        # approve gate 1 from "%D9%A1"). Same trap as T-247's array index in refs.py.
        for gate in brief.GATES:
            if raw == str(gate):
                return gate
        raise ConsoleError(f"gates are {brief.GATES}")

    def _log(self, job_id: str) -> dict:
        job = self.console.job(job_id)
        q = self._query()
        if "member" in q:
            member = job.members.get(q["member"])
            if member is None:
                raise ConsoleError("no such member in this job")
            path = Path(member.log)
        else:
            index = _whole(q, "entry", -1)
            if not job.entries or not -len(job.entries) <= index < len(job.entries):
                raise ConsoleError("no such entry in this job")
            path = Path(job.entries[index].log)
        try:
            data = path.read_bytes()
        except OSError:
            data = b""
        offset = _whole(q, "offset", -1)
        if offset < 0 or offset > len(data):
            # A computed tail start can land inside a multi-byte character; step
            # past its continuation bytes so the chunk opens on a whole one.
            offset = _char_start(data, max(0, len(data) - _LOG_CHUNK))
        end = _char_end(data, offset, min(len(data), offset + _LOG_CHUNK))
        chunk = data[offset:end]
        # `next` is the byte after what was decoded, so a character cut by the
        # chunk edge (or by a write still in progress) is re-read whole next poll
        # instead of showing as U+FFFD. A genuinely invalid byte still decodes
        # as U+FFFD: only cut-induced ones are held back.
        return {"text": chunk.decode("utf-8", errors="replace"), "next": end}

    def _fs(self, raw: str, hidden: bool = False) -> dict:
        root = self.root.resolve()
        try:
            target = Path(expand_path(raw, "path")).resolve()
        except OSError:
            # A path the OS calls too long (ENAMETOOLONG) raises, like a NUL would.
            raise ConsoleError(f"not a folder: {raw}") from None
        if not target.is_relative_to(root):
            raise ConsoleError(f"the picker is limited to {root}")
        secret = self.console.credentials.path.expanduser().resolve()
        if not pipeline.is_dir(target):
            raise ConsoleError(f"not a folder: {target}")
        entries = []
        try:
            children = sorted(
                target.iterdir(), key=lambda p: (not pipeline.is_dir(p), p.name.lower())
            )
        except OSError as exc:
            raise ConsoleError(f"cannot list {target}: {exc}") from exc
        for child in children:
            # Dot-entries are hidden unless asked for, like a file manager; the
            # credentials file is never listed either way, and nor is VCS metadata
            # (`survey._is_vcs_name`, case-blind so `.GIT` on a case-insensitive
            # volume is caught as the `.git` it is). A ticked `.git` becomes a survey root, and
            # survey's VCS filter only looks at path parts *below* a root, so it
            # would catalogue git config, which can hold a remote URL with a token.
            # This matches `_expand`'s `shown()`.
            if (
                (child.name.startswith(".") and not hidden)
                or survey._is_vcs_name(child.name)
                or child.resolve() == secret
            ):
                continue
            try:
                is_dir = child.is_dir()
                # Not resolved: a symlink out of the root is listed by its own path,
                # and following it is refused on the next listing by the check above.
                entries.append(
                    {
                        "name": child.name,
                        "path": str(child),
                        "dir": is_dir,
                        "size": None if is_dir else child.stat().st_size,
                    }
                )
            except OSError:
                continue
        parent = str(target.parent) if target != root else None
        return {"path": str(target), "parent": parent, "entries": entries[:2000]}

    def _expand(self, body: dict) -> dict:
        """What a picker selection amounts to: included paths minus excluded ones.

        Folders expand to every file under them, without following symlinks and
        skipping dot-directories (`.git`, `.venv`) and the vendored folders survey
        skips (`node_modules`, `dist`, ...), and nothing outside the picker's root
        is ever read. A walk that runs out of time or files answers with
        `partial: true`, and the page never uses a partial list as inputs.
        With `hidden: true` (the picker's "Show hidden files"), dot-files and
        dot-directories are walked too, except VCS metadata, which survey drops.
        The picker only shows the count, since `survey` reads the seeds itself
        and also drops VCS, vendored, lock and gitignored files from a folder.
        """
        root = self.root.resolve()
        # The separator is part of the prefix, so `/home/al` does not admit `/home/alex`.
        root_prefix = str(root).rstrip(os.sep) + os.sep

        def inside(raw, name: str) -> Path:
            # Resolved as a string and checked before any Path is built, and the
            # resolved path is what is returned: checking `Path(raw).resolve()` but
            # returning the unresolved `Path(raw)` left what was checked and what was
            # walked as two different values, and CodeQL's py/path-injection flagged
            # it (it recognises a realpath-then-prefix guard, not `is_relative_to`).
            if not isinstance(raw, str) or not raw:
                raise ConsoleError("a selected path must be a non-empty string")
            resolved = os.path.realpath(expand_path(raw, name))
            # One `startswith` on the separator-terminated form, rather than
            # `== root or startswith(root + sep)`: it admits the root itself, refuses
            # a sibling like `<root>-evil`, and is the single-call guard shape CodeQL
            # treats as a sanitizer -- the two-condition form was still flagged.
            if not (resolved.rstrip(os.sep) + os.sep).startswith(root_prefix):
                raise ConsoleError(f"the picker is limited to {root}")
            return Path(resolved)

        secret = self.console.credentials.path.expanduser().resolve()
        hidden = body.get("hidden") is True

        def shown(name: str) -> bool:
            # Case-blind like survey, so `.GIT` is skipped as `.git` is.
            return not name.startswith(".") or (hidden and not survey._is_vcs_name(name))

        def paths(name: str) -> list:
            # A list or nothing: `or []` iterated a string's characters, each one
            # resolved against the working directory, and a number raised (a 500).
            raw = body.get(name)
            if raw is None:
                return []
            if not isinstance(raw, list):
                raise ConsoleError(f"{name} is {json_type_words(raw)}, not a list")
            return raw

        include = [inside(p, "include") for p in paths("include")]
        exclude = {inside(p, "exclude").resolve() for p in paths("exclude")}

        def excluded(path: Path) -> bool:
            resolved = path.resolve()
            return any(resolved == e or resolved.is_relative_to(e) for e in exclude)

        files: list[str] = []
        seen: set[Path] = set()
        total_bytes = 0
        cap = _EXPAND_CAP
        # Bounded in time and in files walked, because a selection can be a home
        # directory: measured, checking one sent this walk through ~/Library for
        # minutes while the page piled up newer requests behind it. A partial count
        # says so; it never pretends to be the total.
        deadline = time.monotonic() + _EXPAND_SECONDS
        partial = False
        for start in include:
            if partial:
                break
            if excluded(start):
                continue
            if pipeline.is_file(start):
                candidates = [start]
            elif pipeline.is_dir(start):
                candidates = []
                for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
                    if time.monotonic() > deadline or len(candidates) > _EXPAND_WALK_CAP:
                        partial = True
                        break
                    here = Path(dirpath)
                    # The folders survey itself never reads, so the count matches it.
                    dirnames[:] = sorted(
                        d
                        for d in dirnames
                        if shown(d) and d not in survey._VENDOR_DIRS and not excluded(here / d)
                    )
                    candidates += [here / f for f in sorted(filenames) if shown(f)]
            else:
                continue
            for path in candidates:
                # Checked here too: measured, resolving and stat-ing each file is the
                # slow half, and a check only between folders let a 3-second limit
                # run to 13 seconds over a home directory.
                if time.monotonic() > deadline:
                    partial = True
                    break
                resolved = path.resolve()
                # The console's own credentials are never an input to anything.
                if resolved == secret:
                    continue
                if resolved in seen or excluded(path) or not resolved.is_relative_to(root):
                    continue
                if not pipeline.is_file(path):
                    continue
                seen.add(resolved)
                try:
                    total_bytes += path.stat().st_size
                except OSError:
                    continue
                if len(files) < cap:
                    files.append(str(path))
        return {
            "files": files,
            "total": len(seen),
            "bytes": total_bytes,
            "truncated": len(seen) > len(files),
            # True when the walk stopped early: `total` is then "at least".
            "partial": partial,
        }

    # -- report pages --------------------------------------------------------

    def _report(self, name: str, rest: list[str], head: bool):
        run = self.console.run_paths(name)
        base = f"/runs/{name}"
        try:
            if not rest:
                page = decorate(summary.run_summary(run), _report_nav(name, f"{base}/"))
                return self._html(HTTPStatus.OK, page, head)
            if rest == ["target-brief.html"]:
                page = decorate(
                    target_brief.page(run), _report_nav(name, f"{base}/target-brief.html")
                )
                return self._html(HTTPStatus.OK, page, head)
            if len(rest) == 2 and rest[0] == "gate":
                gate = self._gate_number(rest[1])
                nav = _report_nav(name, f"{base}/gate/{gate}")
                return self._html(HTTPStatus.OK, decorate(_gate_page(run, gate), nav), head)
        except ConsoleError:
            raise
        except Exception as exc:
            traceback.print_exc()
            page = _text_page(
                "Could not render this report",
                "<p>The command-line equivalent would fail too. "
                f"<code>{escape(type(exc).__name__)}: {escape(str(exc))}</code></p>",
            )
            return self._html(HTTPStatus.INTERNAL_SERVER_ERROR, page, head)
        return self._file(run, rest, head)

    def _file(self, run: RunPaths, rest: list[str], head: bool):
        """A file under the run directory, so run-summary's relative links resolve.

        Resolved and then checked to be inside the run, so neither `..` nor a
        symlink pointing out of the run can reach the rest of the filesystem.
        """
        root = run.root.resolve()
        # A NUL can't name a file, and `resolve()` would raise on it.
        if any("\0" in seg for seg in rest):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "no such file in this run"}, head)
        try:
            target = root.joinpath(*rest).resolve()
            inside = target.is_relative_to(root)
            is_folder = inside and target.is_dir()
            is_file = inside and not is_folder and target.is_file()
        except OSError:
            # A name the OS calls too long (ENAMETOOLONG) raises on Python 3.13
            # instead of answering False: it names no file either.
            return self._json(HTTPStatus.NOT_FOUND, {"error": "no such file in this run"}, head)
        if is_folder:
            return self._folder(root, target, run.root.name, head)
        if not is_file:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "no such file in this run"}, head)
        try:
            body = target.read_bytes()
        except OSError:
            # Unreadable (no permission, gone since the check): a 404 like `_folder`,
            # never a 500 that names the absolute path.
            return self._json(HTTPStatus.NOT_FOUND, {"error": "cannot read this file"}, head)
        content_type = _inert_content_type(target.name, body)
        # The sandbox policy is the second lock: even if a browser ever renders one
        # of these as a document, it runs with no script and an opaque origin, so it
        # cannot read the console's token or call its API.
        return self._send(
            HTTPStatus.OK,
            body,
            content_type,
            head,
            extra_headers={"Content-Security-Policy": "sandbox"},
        )

    def _folder(self, root: Path, target: Path, name: str, head: bool):
        """A folder under the run directory, as a small listing page built here.

        run-summary links `04-instances/<id>/` and `06-suite/<id>/`. Opened from
        disk a browser lists the folder itself; through the console nothing would,
        so those links answered 404. The page is built from names alone, each one
        escaped, and links are absolute paths under this run so they resolve with
        or without a trailing slash. An entry that resolves outside the run (a
        symlink pointing out) is left off the list, since `_file` would refuse it
        anyway. Served under the same sandbox policy as a run file: no script runs
        in it whatever a file name contains.
        """
        rel = target.relative_to(root).parts
        # Links are quoted from each name's raw bytes (`os.fsencode`). A name that is
        # not valid UTF-8 -- an orphaned temp file, say -- comes back from `iterdir`
        # with lone surrogates, which `quote(str)` cannot encode: it raised, and the
        # whole folder answered 500 over one odd file. `_segments` decodes the bytes
        # back with `surrogateescape`, so the link reaches the same path.
        base = "/runs/" + "/".join(quote(os.fsencode(p), safe="") for p in (name, *rel))
        try:
            entries = sorted(target.iterdir(), key=lambda e: e.name)
        except OSError:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "cannot read this folder"}, head)
        items = []
        for entry in entries:
            resolved = entry.resolve()
            if not resolved.is_relative_to(root):
                continue
            # An entry the OS can't stat (a symlink to a too-long name) is left off.
            is_dir = pipeline.is_dir(resolved)
            if not is_dir and not pipeline.is_file(resolved):
                continue
            href = f"{base}/{quote(os.fsencode(entry.name), safe='')}" + ("/" if is_dir else "")
            label = entry.name + ("/" if is_dir else "")
            items.append(f'<li><a href="{escape(href)}">{escape(label)}</a></li>')
        if rel:
            up = "/runs/" + "/".join(quote(os.fsencode(p), safe="") for p in (name, *rel[:-1]))
            up += "/"
            items.insert(0, f'<li><a href="{escape(up)}">../</a></li>')
        listing = f"<ul>{''.join(items)}</ul>" if items else "<p>This folder is empty.</p>"
        page = _text_page("/".join(rel) + "/", listing)
        return self._send(
            HTTPStatus.OK,
            # `backslashreplace`, as `rubrica.summary.esc` does for the same names: a
            # lone surrogate in a label or the title shows as `\udcff`, the escape
            # `os.fsdecode` made, instead of making `.encode` raise.
            page.encode("utf-8", "backslashreplace"),
            "text/html; charset=utf-8",
            head,
            extra_headers={"Content-Security-Policy": "sandbox"},
        )

    def _credentials_post(self, action: list[str], body: dict):
        store = self.console.credentials
        try:
            if action == []:
                store.update(body)
            elif action == ["import"]:
                store.import_claude_settings()
            elif action == ["clear"]:
                store.clear()
            elif action == ["test"]:
                # The same blank rule as `_opts`, so a list model is a 409, not a 500.
                model = _choice(body, "model") or self.console.defaults.model.strip()
                result = credentials.test(store.load(), model)
                return self._json(HTTPStatus.OK, result)
            else:
                raise ConsoleError("no such API path")
        except credentials.CredentialError as exc:
            raise ConsoleError(str(exc)) from exc
        return self._json(HTTPStatus.OK, self._credentials_view())

    # -- POST ----------------------------------------------------------------

    def _post(self):
        c = self.console
        seg = self._segments()
        body = self._body()
        if seg == ["api", "fs", "expand"]:
            # A POST only because a selection can be longer than a URL; it reads,
            # never writes.
            return self._json(HTTPStatus.OK, self._expand(body))
        if seg[:2] == ["api", "credentials"]:
            return self._credentials_post(seg[2:], body)
        if seg == ["api", "runs"]:
            name, _, output = c.create_run(body)
            return self._json(HTTPStatus.OK, {"name": name, "output": output})
        if len(seg) == 4 and seg[:2] == ["api", "jobs"] and seg[3] == "cancel":
            return self._json(HTTPStatus.OK, c.view(c.cancel(seg[2])))
        if len(seg) < 4 or seg[:2] != ["api", "runs"]:
            raise ConsoleError("no such API path")
        name, action = seg[2], seg[3:]
        # Every free-text field goes through `_text`: `jobs._note` calls `.split()` on
        # a note, so a list or a number there answered 500, and a non-string `check`
        # or `subject` reached the `waive` argv unchecked.
        if action == ["delete"]:
            c.delete_run(name, _text(body, "confirm"))
            return self._json(HTTPStatus.OK, {"deleted": name})
        if len(action) == 3 and action[0] == "steps" and action[2] in ("run", "repair"):
            job = c.run_step(name, action[1], _opts(c, body), repair=action[2] == "repair")
        elif len(action) == 3 and action[0] == "steps" and action[2] == "accept":
            job = c.accept(name, action[1], _text(body, "note"))
        elif action == ["run-to-gate"]:
            job = c.run_to_gate(name, _opts(c, body))
        elif len(action) == 3 and action[0] == "gates" and action[2] == "approve":
            job = c.approve_gate(name, self._gate_number(action[1]), _text(body, "note"))
        elif len(action) == 3 and action[0] == "gates" and action[2] == "feedback":
            job = c.gate_feedback(name, self._gate_number(action[1]), _text(body, "note"))
        elif action == ["stop-rounds"]:
            job = c.stop_rounds(name, _text(body, "note"))
        elif action == ["decide"]:
            job = c.decide(name, _text(body, "note"))
        elif action == ["waive"]:
            job = c.waive(
                name,
                _text(body, "check"),
                _text(body, "subject"),
                _text(body, "remedy"),
                _text(body, "reason"),
            )
        elif action == ["set-limit"]:
            # Only a missing key or null means "no limits": `or {}` read `[]`, `0`
            # and `false` as an empty object, so the refusal named no limit given
            # rather than the wrong type.
            raw = body.get("limits")
            if raw is None:
                raw = {}
            if not isinstance(raw, dict):
                raise ConsoleError("limits must be an object of limit names to numbers")
            limits = {k: v for k, v in raw.items() if v not in (None, "")}
            job = c.set_limit(name, limits, _text(body, "reason"))
        else:
            raise ConsoleError("no such API path")
        return self._json(HTTPStatus.OK, c.view(job))


def make_server(
    console: Console,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    root: Path | None = None,
    token: str | None = None,
    allow_hosts: tuple[str, ...] | list[str] = (),
) -> ThreadingHTTPServer:
    """A server bound and ready, not yet serving. Port 0 lets the OS pick one.

    `allow_hosts` are the extra names (`--allow-host`) a Host header may carry; a
    malformed one is a ValueError, raised before anything is bound, as is a port
    outside 0-65535.
    """
    allowed = _allowed_host_names(host, allow_hosts)
    # Re-checked for callers other than cli.main, as --allow-host is.
    check_port(port)
    handler = type(
        "ConsoleHandler",
        (Handler,),
        {
            "console": console,
            "token": token or secrets.token_urlsafe(24),
            "root": (root or Path.home()).resolve(),
            "bound_host": host,
            "allowed_host_names": allowed,
        },
    )
    # ThreadingHTTPServer is AF_INET only, so `--host ::1` used to fail with a
    # name-lookup error that never mentioned IPv6, and the bracketed allow-list and
    # URL code above could not run. An address with a colon is IPv6 and gets an
    # AF_INET6 socket; every other value keeps the IPv4 class it always had.
    server_class = _Server6 if ":" in host else _Server
    server = server_class((host, port), handler)
    server.daemon_threads = True
    return server


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # The stdlib prints a traceback for any exception that escapes a handler.
        # A dropped connection is not one worth printing (see Handler._send); every
        # other exception still is, because that is a bug in this module.
        exc = sys.exc_info()[1]
        if isinstance(exc, _GONE):
            return
        super().handle_error(request, client_address)


class _Server6(_Server):
    address_family = socket.AF_INET6

    def server_bind(self):
        # `::` is printed as `http://[::1]:<port>/`, and an operator who used
        # `0.0.0.0` before expects 127.0.0.1 to answer too, so a v6 wildcard also
        # takes IPv4 where the OS lets it. Where it does not, IPv6 alone still
        # serves the printed URL, so a refusal here is not worth failing over.
        if self.server_address[0] == "::":
            with contextlib.suppress(AttributeError, OSError):
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def _is_ip_literal(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def url_of(server: ThreadingHTTPServer) -> str:
    """The address to open. Always one the Host check lets through.

    A wildcard bind is printed as its loopback name, not as `0.0.0.0`: the check
    leaves wildcards off the allow-list on purpose, so printing one would hand the
    operator a URL that answers 403. An IPv6 address is bracketed, or the port
    would read as part of it. A host name (`--host mybox.lan`) is printed as typed:
    the socket only knows the address it resolved to, and the check allows the name,
    not that address.
    """
    host, port = server.server_address[:2]
    # The --host text as typed, which is what the allow-list holds. A fake server
    # with no handler class (as some tests pass) has none, and keeps the old path.
    typed = getattr(getattr(server, "RequestHandlerClass", None), "bound_host", "")
    if typed and typed not in _WILDCARD_BINDS and not _is_ip_literal(typed):
        return f"http://{typed}:{port}/"
    if host in _WILDCARD_BINDS:
        host = "[::1]" if ":" in host else "127.0.0.1"
    elif ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}/"
