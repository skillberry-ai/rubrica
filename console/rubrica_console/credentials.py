"""The console's own model credentials: where dispatches get their access from.

A dispatch used to borrow whatever the shell that started the console happened
to have. `scripts/dispatch-stage.sh` copies `ANTHROPIC_BASE_URL`,
`ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_API_KEY` out of `~/.claude/settings.json`
when none is exported, and nothing else -- so a gateway that also needs a header
(`ANTHROPIC_CUSTOM_HEADERS`) worked from a Claude Code shell, which exports it, and
answered 401 to every dispatch from a plain terminal. Measured on a real run: 102
extract dispatches failed that way, three minutes of retries each, before anyone
saw why.

So the console holds its own: a base URL, one secret (an auth token or an API key),
and any extra headers, in one file readable only by its owner. Every dispatch gets
exactly these and none of the shell's -- `jobs.py` scrubs inherited `ANTHROPIC_*`
variables first -- and `dispatch-stage.sh`, finding a token already exported, uses
it as-is without reading the user's settings.

The secret never leaves the server: the API returns only whether it is set and its
last four characters, nothing logs it, and the file picker refuses this file.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat

# bandit B404 -- subprocess is how the credential test reaches the gateway: it runs
# `claude -p` exactly as a dispatch does, so there is no import-free way to test.
import subprocess  # nosec B404
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from rubrica.artifacts import NOT_JSON_ERRORS

AUTH_TOKEN, API_KEY = "auth_token", "api_key"
_ENV_FOR_KIND = {AUTH_TOKEN: "ANTHROPIC_AUTH_TOKEN", API_KEY: "ANTHROPIC_API_KEY"}

# Every variable through which a dispatch could pick up model access the console
# did not give it. Scrubbed before the console's own are set.
SCRUBBED = (
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_CUSTOM_HEADERS",
    "CLAUDE_CODE_OAUTH_TOKEN",
)


def default_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "rubrica" / "console-credentials.json"


class CredentialError(Exception):
    """A credentials request the console refuses; shown to the human."""


def blank(value: object) -> bool:
    """True for a missing (None), null or "" value -- the only values that are blank.

    Every field at every entry point asks this instead of `value or default`: that
    read a stored `[]`, `{}`, `false` or `0` as blank, so load accepted it, the view
    marked nothing, and a gateway token went to the default API. Anything else goes
    to the checks, which name its type. The one copy: jobs.py asks it too.
    """
    return value is None or (isinstance(value, str) and value == "")


def json_type_words(value: object) -> str:
    """A JSON value's type in the words a request's author used: "a number", not "a int".

    The one copy, shared by every refusal the console words by type (here, jobs.py
    and server.py), so no message says "a int" or "a dict". `bool` is tested before
    the numbers because it is an `int` subclass. Only the type is named, never the
    value, which may be a secret.
    """
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "an object"
    if isinstance(value, str):
        return "a string"
    return f"a {type(value).__name__}"


def _header_problem(name: object, value: object) -> str | None:
    """Why a header may not be sent, or None when it may.

    One rule for the form and for the stored file, so a hand-edited file cannot
    carry what the form refuses: `env()` joins headers with line breaks, so a
    break inside a name or value would arrive as an extra header of its own.
    The reason never quotes the value -- it may be a secret.
    """
    if not isinstance(name, str) or not name:
        return "has no name"
    if ":" in name or any(c.isspace() for c in name):
        return "is not a header name"
    if not isinstance(value, str):
        return f"has {json_type_words(value)} value, not a string"
    if not value.strip():
        return "has no value"
    if "\n" in value or "\r" in value:
        return "has a line break in its value"
    return None


def _base_url_problem(value: object) -> str | None:
    """Why a base URL may not be used, or None when it may (blank is the default API).

    Refused rather than given `https://`: a guessed scheme is a guess about where
    the secret is sent, the same reason a bad header is refused, not coerced.
    """
    if blank(value):
        return None
    if not isinstance(value, str):
        return f"is {json_type_words(value)}, not a string"
    # Anywhere, not only at the start: import passed "https://gw.example.com\n"
    # through unstripped, the scheme check passed it, and every dispatch sent the
    # newline as part of ANTHROPIC_BASE_URL.
    if any(c.isspace() for c in value):
        return "has a space or line break in it"
    if not value.startswith(("https://", "http://")):
        return "must start with https:// or http://"
    return None


def _secret_problem(value: object) -> str | None:
    """Why a secret may not be sent, or None when it may (blank is "not set").

    `str()` of a list stored "['sk-...']" and sent that as the token, and a line
    break inside one reached ANTHROPIC_AUTH_TOKEN as-is; either way every dispatch
    answered 401 with nothing saying why. Never quotes the value.
    """
    if blank(value):
        return None
    if not isinstance(value, str):
        return f"is {json_type_words(value)}, not a string"
    if any(c.isspace() for c in value):
        return "has a space or line break in it"
    return None


def _headers_problem(headers: object) -> str | None:
    """Why a stored `headers` is not a header map, or None when it is.

    A list or a "Name: value" string here used to read as no headers at all, so
    load and the view showed nothing wrong and the first Save wrote `{}` over it.
    Only the type is named: the value may hold a secret.
    """
    if headers is None or isinstance(headers, dict):
        return None
    return f"is {json_type_words(headers)}, not an object"


def _check_fields(
    base_url: object,
    secret: object,
    headers: object,
    *,
    where: str,
    base_url_label: str = "the base URL",
    secret_label: str = "the secret",
) -> None:
    """The one set of field checks `load`, `update` and the import all go through.

    Three entry points checking fields three ways is how each of T-195, T-198 and
    T-199 found a value one of them stored and another refused. `where` names the
    file the problem is in; the labels name the field (or the settings variable).
    The auth kind is not here: `load` falls back on a bad stored one by design.
    """
    prefix = f"{where}: " if where else ""
    problem = _base_url_problem(base_url)
    if problem:
        raise CredentialError(f"{prefix}{base_url_label} {problem}")
    problem = _secret_problem(secret)
    if problem:
        raise CredentialError(f"{prefix}{secret_label} {problem}")
    if headers is None:
        return
    problem = _headers_problem(headers)
    if problem:
        raise CredentialError(f"{prefix}headers {problem}")
    for name, value in headers.items():
        # Refused rather than coerced or dropped: `str()` of a list is not the
        # header anyone meant, and silently dropping one hides why the gateway
        # now answers 401. Named by header, never by value.
        problem = _header_problem(name, value)
        if problem:
            raise CredentialError(f"{prefix}header {name!r} {problem}")


def _hint(secret: str) -> str:
    return f"…{secret[-4:]}" if len(secret) >= 8 else "set"


@dataclass
class Credentials:
    base_url: str = ""
    auth_kind: str = AUTH_TOKEN
    secret: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def configured(self) -> bool:
        return bool(self.secret)

    def env(self) -> dict[str, str]:
        """The environment a dispatch gets for model access, and nothing else."""
        out: dict[str, str] = {}
        if self.base_url:
            out["ANTHROPIC_BASE_URL"] = self.base_url
        if self.secret:
            out[_ENV_FOR_KIND[self.auth_kind]] = self.secret
        if self.headers:
            # Claude Code reads this as newline-separated "Name: value" lines.
            out["ANTHROPIC_CUSTOM_HEADERS"] = "\n".join(
                f"{k}: {v}" for k, v in self.headers.items()
            )
        return out

    def view(self) -> dict:
        """What the browser may see: never a secret, never a header value."""
        return {
            "configured": self.configured,
            "base_url": self.base_url,
            "auth_kind": self.auth_kind,
            "secret_hint": _hint(self.secret) if self.secret else "",
            "headers": [{"name": k, "hint": _hint(v)} for k, v in self.headers.items()],
        }


class Store:
    def __init__(self, path: Path | None = None):
        self.path = (path or default_path()).expanduser()

    def load(self) -> Credentials:
        creds = self._load_raw()
        _check_fields(creds.base_url, creds.secret, creds.headers, where=str(self.path))
        return creds

    def _load_raw(self) -> Credentials:
        """The stored file with its fields unchecked -- for `update` and `view` alone.

        `update` must be able to read a file `load` refuses, or the Settings form
        could not save the very edit that fixes the bad field, and only "clear" or
        a hand edit would get out. Everything else goes through `load`, which stays
        strict. The base URL and secret are kept as stored, not `str()`-ed, so the
        checks see a list as a list rather than as the text "['x']".
        """
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Credentials()
        except (OSError, *NOT_JSON_ERRORS) as exc:
            raise CredentialError(f"cannot read {self.path}: {exc}") from exc
        if not isinstance(data, dict):
            raise CredentialError(f"{self.path} is not a JSON object")
        # Kept as stored when it is not an object, so `_check_fields` refuses it
        # instead of it quietly reading as "no headers". Only missing or null is
        # "no headers" -- and `""`, the one blank every field shares.
        headers = data.get("headers")
        if blank(headers):
            headers = {}
        kind = data.get("auth_kind")
        # A list or object here made the membership test raise TypeError
        # (unhashable), which no caller catches, so the whole console page
        # answered 500. Anything not a known string falls back, as unknown
        # strings always did.
        if not isinstance(kind, str) or kind not in _ENV_FOR_KIND:
            kind = AUTH_TOKEN
        # Not `or ""`: that turned a stored `[]`, `false` or `0` into "" before any
        # check, so a gateway token was sent to the default API with nothing marked.
        base_url, secret = data.get("base_url"), data.get("secret")
        return Credentials(
            base_url="" if blank(base_url) else base_url,
            auth_kind=kind,
            secret="" if blank(secret) else secret,
            headers=dict(headers) if isinstance(headers, dict) else headers,
        )

    def view(self) -> dict:
        """What the Settings form shows: the stored file, even one `load` refuses.

        An empty view for a refused file made the form post a blank base URL and
        auth kind with no headers, and `update` saved exactly that -- so the next
        dispatch sent a gateway token to the default API. Shown from the lenient
        read instead, with each refused header row carrying its `problem`, so Save
        writes back what the form shows. The same rules as `Credentials.view`: never
        a secret, never a header value.
        """
        try:
            creds = self.load()
            return {**creds.view(), "error": ""}
        except CredentialError as exc:
            error = str(exc)
        try:
            creds = self._load_raw()
        except CredentialError:
            # Unreadable or not an object: nothing to show, and `update` refuses
            # the same file, so a save cannot wipe it either.
            return {**Credentials().view(), "error": error}
        rows = []
        # A `headers` that is not an object gets no rows -- its items could be the
        # secret -- and a mark of its own, which app.js shows beside the rows.
        headers_problem = _headers_problem(creds.headers)
        for name, value in creds.headers.items() if not headers_problem else ():
            # A non-string value has no last four characters worth showing; a
            # list's would be its items, which may be the secret.
            row = {"name": name, "hint": _hint(value) if isinstance(value, str) else "set"}
            problem = _header_problem(name, value)
            if problem:
                row["problem"] = problem
            rows.append(row)
        # The base URL and secret are marked the way a header row is, by the same
        # checks `load` used. A base URL that is a string is shown even when
        # refused, so the human sees what to fix; anything else is shown blank.
        # A secret is never shown, and one that is not a string gets no hint for
        # the reason a header value does not.
        # `blank`, not truthiness: a stored `[]` or `false` secret is something
        # stored, not "not set", and it gets its mark below like a list does.
        base_url, secret = creds.base_url, creds.secret
        out = {
            **Credentials(auth_kind=creds.auth_kind).view(),
            "configured": not blank(secret),
            "base_url": base_url if isinstance(base_url, str) else "",
            "secret_hint": ""
            if blank(secret)
            else (_hint(secret) if isinstance(secret, str) else "set"),
            "headers": rows,
            "error": error,
        }
        problem = _base_url_problem(base_url)
        if problem:
            out["base_url_problem"] = problem
        problem = _secret_problem(secret)
        if problem:
            out["secret_problem"] = problem
        if headers_problem:
            out["headers_problem"] = headers_problem
        return out

    def insecure(self) -> bool:
        """True when someone other than the owner can read the file."""
        try:
            return bool(self.path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))
        except OSError:
            return False

    def save(self, creds: Credentials) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            self.path.parent.chmod(0o700)
        payload = json.dumps(
            {
                "base_url": creds.base_url,
                "auth_kind": creds.auth_kind,
                "secret": creds.secret,
                "headers": creds.headers,
            },
            indent=2,
        )
        # Created 0600 from the start, never chmod-ed after a moment of being
        # world-readable, then swapped in whole.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".creds-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def update(self, body: dict) -> Credentials:
        """Apply a form: blank secret or header value means "keep what is stored"."""
        # Lenient on the stored headers: only the ones this save writes are checked,
        # so a form that drops or replaces a bad stored header can be saved.
        current = self._load_raw()
        # Each field is checked where it comes from, by the same `_check_fields`
        # `load` uses: a typed value is the form's problem and is named as such; a
        # kept one is the stored file's, named as `load` names it.
        # No `or ""` on any form value below: it read `[]`, `false` or `0` as blank,
        # so a wrong-typed base URL became the default API and a wrong-typed secret
        # quietly kept the stored one. Only missing, null or "" is blank.
        if "base_url" in body:
            base_url = body.get("base_url")
            if blank(base_url):
                base_url = ""
            elif isinstance(base_url, str):
                base_url = base_url.strip()
            _check_fields(base_url, "", {}, where="")
        else:
            base_url = current.base_url
            _check_fields(base_url, "", {}, where=str(self.path))
        kind = body.get("auth_kind")
        if blank(kind):
            kind = current.auth_kind
        # The type first: `[] in dict` raises TypeError, a 500 instead of this.
        if not isinstance(kind, str) or kind not in _ENV_FOR_KIND:
            raise CredentialError("auth_kind must be auth_token or api_key")
        typed_secret = body.get("secret")
        if blank(typed_secret):
            typed_secret = ""  # nosec B105 -- "keep the stored secret", not a password
        elif isinstance(typed_secret, str):
            # Only a string is stripped; whitespace alone still means "keep".
            typed_secret = typed_secret.strip()
        else:
            _check_fields("", typed_secret, {}, where="")
        if typed_secret:
            _check_fields("", typed_secret, {}, where="")
            secret = typed_secret
        else:
            secret = current.secret
            if _secret_problem(secret):
                # Said outright: a blank field means "keep", and keeping is exactly
                # what cannot happen here, so the only way out is a new secret.
                raise CredentialError(
                    f"{self.path}: the stored secret {_secret_problem(secret)};"
                    " a blank secret field keeps it, so type a new one"
                )
        rows = body.get("headers")
        if blank(rows):
            # Not in the form at all: keep the stored headers as they are -- but a
            # bad one would be written straight back, so refuse as `load` does.
            _check_fields("", "", current.headers, where=str(self.path))
            headers = dict(current.headers)
        else:
            # Refused, not skipped: a `headers` that was not a list, or a row that was
            # not an object, used to be passed over and `{}` saved -- wiping every
            # stored header on a request only an API client could send.
            if not isinstance(rows, list):
                raise CredentialError(f"headers is {json_type_words(rows)}, not a list of rows")
            headers = {}
            for number, row in enumerate(rows, start=1):
                if not isinstance(row, dict):
                    raise CredentialError(
                        f"header row {number} is {json_type_words(row)}, not an object"
                    )
                name, typed = row.get("name"), row.get("value")
                name = "" if blank(name) else name
                typed = "" if blank(typed) else typed
                # Refused rather than `str()`-ed: a list name became the header
                # "['X-Team']". Named by type only, as the stored checks are.
                for part, got in (("name", name), ("value", typed)):
                    if not isinstance(got, str):
                        raise CredentialError(
                            f"a header row's {part} is {json_type_words(got)}, not a string"
                        )
                name = name.strip()
                if not name:
                    continue
                # A blank value keeps the stored one, so the page never needs it.
                typed = typed.strip()
                value = typed or self._kept_header(current.headers, name)
                _check_fields("", "", {name: value}, where="" if typed else str(self.path))
                headers[name] = value
            stored_problem = _headers_problem(current.headers)
            if stored_problem and not headers:
                # The Settings page always sends `headers`, empty when there are no
                # rows, so this is the Save app.js promises to refuse: writing `{}`
                # would delete stored headers the human was only shown a mark for.
                raise CredentialError(
                    f"{self.path}: headers {stored_problem}; add the header rows again"
                    " to replace them"
                )
        creds = Credentials(base_url=base_url, auth_kind=kind, secret=secret, headers=headers)
        self.save(creds)
        return creds

    def _kept_header(self, stored: dict, name: str) -> object:
        """The stored value a blank row keeps: under `name`, or under the one stored
        name that trims to it.

        The form trims every name, so a stored "X-Team " (which `load` refuses)
        came back as "X-Team" and found nothing to keep -- refused as having no
        value, naming a header that is not in the file. Two stored names trimming
        to the same one are ambiguous, so neither is guessed at.
        """
        if not isinstance(stored, dict):
            # A stored `headers` that is not an object has nothing to keep (and
            # `name in "..."` would be a substring test). The rows replace it.
            return ""
        if name in stored:
            return stored[name]
        matches = [k for k in stored if isinstance(k, str) and k.strip() == name]
        if len(matches) > 1:
            listed = " and ".join(repr(k) for k in matches)
            raise CredentialError(
                f"{self.path}: headers {listed} both trim to {name!r}; type its value"
                " or remove one by hand"
            )
        return stored[matches[0]] if matches else ""

    def clear(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()

    def import_claude_settings(self, settings: Path | None = None) -> Credentials:
        """Copy model access out of Claude Code's own settings, server-side.

        The values never travel through the browser: the page asks for an import,
        and this reads ~/.claude/settings.json's `env` block directly.
        """
        settings = settings or Path.home() / ".claude" / "settings.json"
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except (OSError, *NOT_JSON_ERRORS) as exc:
            raise CredentialError(f"cannot read {settings}: {exc}") from exc
        if not isinstance(data, dict):
            raise CredentialError(
                f"cannot read {settings}: it is {json_type_words(data)}, not an object"
            )
        # Not `or {}`: an `env` of `false`, `0` or `[]` read as "no env" and was
        # reported as a missing token rather than as the wrong type it is.
        env = data.get("env")
        if blank(env):
            env = {}
        # Checked here rather than left to the `.get` calls below: a string, list
        # or number there raised AttributeError, which the server does not catch,
        # so the user saw a 500 instead of which file was wrong. Only the type is
        # named, never the value, since the value may be a secret.
        if not isinstance(env, dict):
            raise CredentialError(
                f"cannot read {settings}: its env is {json_type_words(env)}, not an object"
            )
        token, key = env.get("ANTHROPIC_AUTH_TOKEN"), env.get("ANTHROPIC_API_KEY")
        # Present means not blank, not truthy: a `[]` or `false` token used to be
        # passed over for the API key (or read as no secret at all) instead of
        # being refused by type below.
        has_token = not blank(token)
        if not has_token and blank(key):
            raise CredentialError(f"{settings} has no ANTHROPIC_AUTH_TOKEN or ANTHROPIC_API_KEY")
        headers = _import_headers(env.get("ANTHROPIC_CUSTOM_HEADERS"), settings)
        base_url = env.get("ANTHROPIC_BASE_URL")
        if blank(base_url):
            base_url = ""
        secret = token if has_token else key
        # Held to the same checks as the form and `load`, or this would save a file
        # every dispatch then sends a 401 with, and `load` refuses on every page view.
        # Not `str()`-ed first: a list token was stored as "['sk-...']". Checked
        # before `save`, so a refused import leaves the stored file as it was.
        _check_fields(
            base_url,
            secret,
            headers,
            where=str(settings),
            base_url_label="ANTHROPIC_BASE_URL",
            secret_label="ANTHROPIC_AUTH_TOKEN" if has_token else "ANTHROPIC_API_KEY",
        )
        creds = Credentials(
            base_url=base_url,
            auth_kind=AUTH_TOKEN if has_token else API_KEY,
            secret=secret,
            headers=headers,
        )
        self.save(creds)
        return creds


def _import_headers(raw: object, settings: Path) -> dict[str, str]:
    """ANTHROPIC_CUSTOM_HEADERS as a header map, or CredentialError naming why not.

    Not `str()`-ed: an object `{"X-Team": "abc"}` was saved as the header
    `{'X-Team` with value `'abc'}`, which load, the view and env all accepted, so
    every dispatch lacked the real header and answered 401. Claude Code reads only
    newline-separated "Name: value" text, so an object is refused, not guessed at.
    A line that is not a header is refused by number rather than skipped, since a
    skipped line is a header the gateway silently never gets. Never quotes a value.
    """
    if raw is None or raw == "":
        return {}
    label = f"{settings}: ANTHROPIC_CUSTOM_HEADERS"
    if not isinstance(raw, str):
        raise CredentialError(f"{label} is {json_type_words(raw)}, not a string")
    headers: dict[str, str] = {}
    for number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        name, sep, value = line.partition(":")
        if not sep:
            raise CredentialError(f"{label} line {number} has no colon (Name: value)")
        if not name.strip():
            raise CredentialError(f"{label} line {number} has no header name")
        if not value.strip():
            raise CredentialError(f"{label} line {number} has no value")
        headers[name.strip()] = value.strip()
    return headers


def test(creds: Credentials, model: str, *, timeout: float = 120.0) -> dict:
    """One tiny real call through the path every dispatch takes.

    `claude -p` with the console's credentials and an empty, throwaway config
    directory -- the same isolation `dispatch-stage.sh` uses -- so a pass here
    means the gateway, the secret, the headers and the model id all work for a
    dispatch, not merely for some other client.
    """
    if not creds.configured:
        return {"ok": False, "message": "no credentials are set"}
    claude = shutil.which("claude")
    if not claude:
        return {"ok": False, "message": "claude is not on PATH, so no stage can be dispatched"}
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED}
    env.update(creds.env())
    with tempfile.TemporaryDirectory(prefix="rubrica-cred-test-") as config:
        env["CLAUDE_CONFIG_DIR"] = config
        try:
            # bandit B603 -- argv is a list, never a shell string, so nothing here is
            # word-split or glob-expanded. `claude` is shutil.which's absolute path, and
            # the model id travels as one argument however it is spelled.
            proc = subprocess.run(  # nosec B603
                [
                    claude,
                    "-p",
                    "Reply with the single word OK.",
                    "--model",
                    model,
                    # No tools and a one-line system prompt: the call still takes
                    # the gateway, the secret, the headers and the model id a
                    # dispatch takes, without Claude Code's built-in prompt and tool
                    # list. Measured: with them, this test cost $0.13 the first time.
                    "--system-prompt",
                    "You are a connectivity check.",
                    "--tools",
                    "",
                    "--output-format",
                    "json",
                    "--strict-mcp-config",
                    "--disable-slash-commands",
                    "--max-turns",
                    "1",
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                cwd=config,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "message": f"no answer within {int(timeout)}s"}
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        tail = (proc.stderr or proc.stdout).strip()[-400:]
        return {"ok": False, "message": f"claude exited {proc.returncode}: {tail}"}
    if not isinstance(result, dict):
        # Valid JSON that is not the result object (`42`, a list): not a pass,
        # and not a crash either -- say what came back, as the branch above does.
        tail = proc.stdout.strip()[-400:]
        return {
            "ok": False,
            "message": f"claude exited {proc.returncode} without a result object: {tail}",
        }
    if result.get("is_error"):
        return {"ok": False, "message": str(result.get("result") or "the call failed")[:600]}
    return {
        "ok": True,
        "message": f"{model} answered: {str(result.get('result') or '').strip()[:80]}",
        "cost": result.get("total_cost_usd"),
    }
