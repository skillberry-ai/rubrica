"""The console's own model credentials: stored privately, never shown back."""

from __future__ import annotations

import json
import os
import re
import stat

import pytest
from rubrica_console import credentials
from rubrica_console.credentials import CredentialError, Credentials, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "cfg" / "console-credentials.json")


def test_saved_credentials_are_readable_only_by_their_owner(store):
    store.save(Credentials(secret="s3cret-token-abcd"))
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
    assert store.insecure() is False
    store.path.chmod(0o644)
    assert store.insecure() is True


def test_the_view_never_carries_a_secret_or_a_header_value(store):
    store.save(
        Credentials(
            base_url="https://gw", secret="s3cret-token-abcd", headers={"x-gw": "header-value-wxyz"}
        )
    )
    view = json.dumps(store.load().view())
    assert "s3cret" not in view and "header-value" not in view
    assert "abcd" in view and "wxyz" in view  # the last four, so a human can tell keys apart


def test_a_blank_secret_or_header_value_keeps_the_stored_one(store):
    store.save(Credentials(secret="first-secret-1111", headers={"x-gw": "keep-me-2222"}))
    store.update(
        {"base_url": "https://new", "secret": "", "headers": [{"name": "x-gw", "value": ""}]}
    )
    creds = store.load()
    assert creds.secret == "first-secret-1111"
    assert creds.headers == {"x-gw": "keep-me-2222"}
    assert creds.base_url == "https://new"


@pytest.mark.parametrize(
    "body",
    [
        {"base_url": "ftp://nope", "secret": "x"},
        {"auth_kind": "password", "secret": "x"},
        {"secret": "has space"},
        {"secret": "ok", "headers": [{"name": "bad name", "value": "v"}]},
        {"secret": "ok", "headers": [{"name": "x-new", "value": ""}]},
    ],
)
def test_bad_input_is_refused(store, body):
    with pytest.raises(CredentialError):
        store.update(body)


def test_env_carries_exactly_the_console_credentials():
    env = Credentials(
        base_url="https://gw", auth_kind="api_key", secret="k", headers={"a": "1", "b": "2"}
    ).env()
    assert env == {
        "ANTHROPIC_BASE_URL": "https://gw",
        "ANTHROPIC_API_KEY": "k",
        "ANTHROPIC_CUSTOM_HEADERS": "a: 1\nb: 2",
    }


def test_import_copies_claude_codes_settings_including_custom_headers(store, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_BASE_URL": "https://gw/anthropic",
                    "ANTHROPIC_AUTH_TOKEN": "tok-9999",
                    "ANTHROPIC_CUSTOM_HEADERS": "x-context-guru-token: cg_abc\nx-other: 2",
                }
            }
        )
    )
    creds = store.import_claude_settings(settings)
    assert creds.base_url == "https://gw/anthropic"
    assert creds.auth_kind == "auth_token" and creds.secret == "tok-9999"
    assert creds.headers == {"x-context-guru-token": "cg_abc", "x-other": "2"}
    assert store.load().headers == creds.headers


def test_import_refuses_settings_with_no_secret(store, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://gw"}}))
    with pytest.raises(CredentialError):
        store.import_claude_settings(settings)


def test_the_connection_test_uses_only_the_console_credentials(tmp_path, monkeypatch):
    """It calls `claude -p` exactly as a dispatch would; a fake records what it got."""
    fake = tmp_path / "claude"
    log = tmp_path / "seen.json"
    fake.write_text(
        "#!/usr/bin/env python3\nimport json, os, sys\n"
        f"open({str(log)!r}, 'w').write(json.dumps({{k: os.environ.get(k) for k in "
        "['ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_CUSTOM_HEADERS', 'CLAUDE_CONFIG_DIR']} | "
        "{'argv': sys.argv[1:]}))\n"
        "print(json.dumps({'type': 'result', 'is_error': False, 'result': 'OK', "
        "'total_cost_usd': 0.0001}))\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "shell-token")
    result = credentials.test(Credentials(secret="console-token", headers={"x": "1"}), "m-1")
    assert result["ok"] is True and "OK" in result["message"]
    seen = json.loads(log.read_text())
    assert seen["ANTHROPIC_AUTH_TOKEN"] == "console-token"
    assert seen["ANTHROPIC_CUSTOM_HEADERS"] == "x: 1"
    assert seen["CLAUDE_CONFIG_DIR"] and "--model" in seen["argv"] and "m-1" in seen["argv"]


def test_a_failed_connection_test_says_why(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    fake.write_text(
        "#!/usr/bin/env python3\nimport json\n"
        "print(json.dumps({'type': 'result', 'is_error': True, "
        "'result': 'Failed to authenticate. API Error: 401'}))\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    result = credentials.test(Credentials(secret="x"), "m")
    assert result["ok"] is False and "401" in result["message"]


# -- a settings file or a reply of the wrong shape -------------------------------------
#
# Each of these once escaped as an AttributeError: `.get` on a string, list or
# number. Over HTTP that is a 500 with a traceback, where the console's own
# error reply would have told the user which file it could not read.


@pytest.mark.parametrize("env", ["oops", ["ANTHROPIC_API_KEY"], 42], ids=["str", "list", "num"])
def test_import_refuses_settings_whose_env_is_not_an_object(store, tmp_path, env):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": env}))
    with pytest.raises(CredentialError, match="cannot read"):
        store.import_claude_settings(settings)
    assert not store.path.exists()


def test_importing_a_non_object_env_over_http_is_the_consoles_error_reply(tmp_path, monkeypatch):
    import http.client
    import threading

    from rubrica_console import server as console_server
    from rubrica_console.jobs import Console

    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(json.dumps({"env": "oops"}))
    monkeypatch.setenv("HOME", str(home))
    (tmp_path / "runs").mkdir()
    console = Console(
        tmp_path / "runs",
        tmp_path / "lab",
        dispatch_script=tmp_path / "none.sh",
        credentials=Store(tmp_path / "console-credentials.json"),
    )
    server = console_server.make_server(console, "127.0.0.1", 0, token="t")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        conn.request(
            "POST",
            "/api/credentials/import",
            body=b"{}",
            headers={
                "Host": f"127.0.0.1:{port}",
                "X-Rubrica-Token": "t",
                "Content-Type": "application/json",
            },
        )
        res = conn.getresponse()
        status, body = res.status, json.loads(res.read())
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
    assert status == 409, body
    assert "cannot read" in body["error"]


def test_a_connection_test_whose_reply_is_not_an_object_fails_without_raising(
    tmp_path, monkeypatch
):
    fake = tmp_path / "claude"
    fake.write_text("#!/usr/bin/env python3\nprint('42')\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    result = credentials.test(Credentials(secret="x"), "m")
    assert result["ok"] is False and "42" in result["message"]


def test_a_too_deeply_nested_credentials_file_is_refused_by_path(store, tmp_path):
    # json.loads raises RecursionError here, not ValueError; it must not escape.
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("[" * 100000, encoding="utf-8")
    with pytest.raises(CredentialError, match="cannot read") as caught:
        store.load()
    assert str(store.path) in str(caught.value)
    settings = tmp_path / "settings.json"
    settings.write_text("[" * 100000, encoding="utf-8")
    with pytest.raises(CredentialError, match="cannot read") as caught:
        store.import_claude_settings(settings)
    assert str(settings) in str(caught.value)


def _write_raw(store, data):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("kind", [["x"], {}, 7, None])
def test_a_stored_auth_kind_that_is_not_a_string_falls_back_to_the_auth_token(store, kind):
    # A list or object here used to raise TypeError out of `load`, which no caller
    # catches, so the whole console page answered 500.
    _write_raw(store, {"auth_kind": kind, "secret": "s3cret-token-abcd"})
    creds = store.load()
    assert creds.auth_kind == credentials.AUTH_TOKEN
    assert creds.env() == {"ANTHROPIC_AUTH_TOKEN": "s3cret-token-abcd"}


@pytest.mark.parametrize(
    "headers",
    [
        {"x-gw": "a\nB: evil-secret-value"},
        {"x-gw": "a\rB: evil-secret-value"},
        {"x-gw": ["evil-secret-value"]},
        {"x-gw": {"v": "evil-secret-value"}},
        {"x-gw": 12345},
        {"x-gw": ""},
        {"x-gw\nB": "evil-secret-value"},
        {"x gw": "evil-secret-value"},
        {"x-gw:": "evil-secret-value"},
    ],
)
def test_a_stored_header_the_form_would_refuse_is_refused_by_name(store, headers):
    _write_raw(store, {"secret": "s3cret-token-abcd", "headers": headers})
    with pytest.raises(CredentialError) as err:
        store.load()
    message = str(err.value)
    assert str(store.path) in message
    assert "x" in message and "gw" in message  # the header's name
    assert "evil" not in message and "12345" not in message and "s3cret" not in message


@pytest.mark.parametrize(
    "rows", [[], [{"name": "X-A", "value": "fixed"}]], ids=["dropped", "replaced"]
)
def test_the_form_can_save_the_edit_that_fixes_a_stored_header_load_refuses(store, rows):
    # Since `load` refuses such a file, `update` reading through it refused every
    # save -- including this one, which is the only way out short of "clear".
    _write_raw(
        store,
        {
            "base_url": "https://gw.example",
            "secret": "s3cret-token-abcd",
            "headers": {"X-A": "v\nX-B: w"},
        },
    )
    creds = store.update({"headers": rows})
    assert creds.headers == {r["name"]: r["value"] for r in rows}
    loaded = store.load()
    assert loaded.headers == creds.headers
    # The rest of the stored file survives the lenient read.
    assert loaded.secret == "s3cret-token-abcd"
    assert loaded.base_url == "https://gw.example"


def test_the_store_view_of_a_clean_file_is_the_credentials_view(store):
    store.save(
        Credentials(base_url="https://gw", secret="s3cret-token-abcd", headers={"x": "vvvv"})
    )
    assert store.view() == {**store.load().view(), "error": ""}


@pytest.mark.parametrize("value", [["s3cret-in-a-list"], {"k": "s3cret-in-a-dict"}, 12345678])
def test_the_store_view_of_a_refused_header_never_shows_its_value(store, value):
    # `_hint` of a list would be its last items -- possibly the secret itself.
    _write_raw(store, {"secret": "s3cret-token-abcd", "headers": {"X-A": value}})
    view = store.view()
    assert view["headers"] == [
        {"name": "X-A", "hint": "set", "problem": view["headers"][0]["problem"]}
    ]
    assert view["headers"][0]["problem"] and "X-A" in view["error"]
    assert "s3cret" not in json.dumps(view) and "5678" not in json.dumps(view)


def test_the_store_view_of_an_unreadable_file_is_empty_with_the_error(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("[1, 2]", encoding="utf-8")
    view = store.view()
    assert view["base_url"] == "" and view["headers"] == [] and "JSON object" in view["error"]


def test_a_form_without_headers_still_refuses_to_write_a_bad_stored_header_back(store):
    _write_raw(store, {"secret": "s3cret-token-abcd", "headers": {"X-A": "v\nX-B: evil"}})
    before = store.path.read_text(encoding="utf-8")
    with pytest.raises(CredentialError) as err:
        store.update({"base_url": "https://gw.example"})
    message = str(err.value)
    assert str(store.path) in message and "X-A" in message
    assert "evil" not in message and "s3cret" not in message
    assert store.path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("kind", [[], {}, ["auth_token"], 1])
def test_an_auth_kind_of_the_wrong_type_in_the_form_is_the_normal_refusal(store, kind):
    with pytest.raises(CredentialError, match="auth_kind must be"):
        store.update({"auth_kind": kind, "secret": "x"})


def test_a_header_value_with_a_line_break_in_the_form_is_refused_without_its_value(store):
    with pytest.raises(CredentialError) as err:
        store.update({"secret": "ok", "headers": [{"name": "x-gw", "value": "a\nB: evil"}]})
    assert "x-gw" in str(err.value) and "evil" not in str(err.value)


def test_import_refuses_a_custom_header_the_form_would_refuse(store, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_AUTH_TOKEN": "t",
                    "ANTHROPIC_CUSTOM_HEADERS": "bad name: evil-value",
                }
            }
        )
    )
    with pytest.raises(CredentialError) as err:
        store.import_claude_settings(settings)
    assert "bad name" in str(err.value) and "evil" not in str(err.value)
    assert not store.path.exists()


def test_env_custom_headers_have_one_line_per_header_and_nothing_else(store):
    # Whatever reaches a dispatch went through `load`, so a break can only be a
    # separator: exactly one fewer than there are headers.
    store.update(
        {
            "secret": "ok",
            "headers": [{"name": "a", "value": "1"}, {"name": "b", "value": "two words"}],
        }
    )
    _write_raw(store, {**json.loads(store.path.read_text()), "headers": {"a": "1", "c": "x\nD: e"}})
    with pytest.raises(CredentialError):
        store.load()
    _write_raw(store, {"secret": "ok", "headers": {"a": "1", "b": "two words"}})
    value = store.load().env()["ANTHROPIC_CUSTOM_HEADERS"]
    assert "\r" not in value
    assert value.split("\n") == ["a: 1", "b: two words"]


# -- one set of field checks for load, update and import (T-200) ---------------


@pytest.mark.parametrize(
    "env, variable",
    [
        ({"ANTHROPIC_AUTH_TOKEN": "sk-evil secret-9876"}, "ANTHROPIC_AUTH_TOKEN"),
        ({"ANTHROPIC_AUTH_TOKEN": ["sk-evil-secret-9876"]}, "ANTHROPIC_AUTH_TOKEN"),
        ({"ANTHROPIC_API_KEY": "sk-evil\nsecret-9876"}, "ANTHROPIC_API_KEY"),
        (
            {"ANTHROPIC_AUTH_TOKEN": "sk-evil-secret-9876", "ANTHROPIC_BASE_URL": "gw.example"},
            "ANTHROPIC_BASE_URL",
        ),
    ],
    ids=["token-with-space", "list-token", "key-with-break", "base-url-without-scheme"],
)
def test_import_refuses_what_the_form_would_refuse_and_leaves_the_file(
    store, tmp_path, env, variable
):
    store.save(Credentials(base_url="https://kept", secret="kept-secret-1111"))
    before = store.path.read_text(encoding="utf-8")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": env}))
    with pytest.raises(CredentialError) as err:
        store.import_claude_settings(settings)
    message = str(err.value)
    assert variable in message and str(settings) in message
    assert "evil" not in message and "9876" not in message
    assert store.path.read_text(encoding="utf-8") == before


def test_a_blank_row_keeps_a_stored_header_whose_name_had_a_stray_space(store):
    _write_raw(store, {"secret": "s3cret-token-abcd", "headers": {"X-Team ": "team-value-9876"}})
    # What the form posts for that row: the name trimmed, the value left blank.
    store.update({"base_url": "", "secret": "", "headers": [{"name": "X-Team", "value": ""}]})
    assert json.loads(store.path.read_text())["headers"] == {"X-Team": "team-value-9876"}
    assert store.load().headers == {"X-Team": "team-value-9876"}


def test_two_stored_header_names_that_trim_to_one_are_refused_naming_both(store):
    _write_raw(
        store,
        {"secret": "s3cret-token-abcd", "headers": {"X-Team ": "one-9876", " X-Team": "two-5432"}},
    )
    before = store.path.read_text(encoding="utf-8")
    with pytest.raises(CredentialError) as err:
        store.update({"headers": [{"name": "X-Team", "value": ""}]})
    message = str(err.value)
    assert "'X-Team '" in message and "' X-Team'" in message
    assert "9876" not in message and "5432" not in message
    assert store.path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    "secret",
    ["abcd evil-1234", "abcd1234\nX-Evil: 1", ["evil-secret-1234"]],
    ids=["space", "line-break", "list"],
)
def test_a_stored_secret_the_form_would_refuse_is_refused_marked_and_fixable(store, secret):
    _write_raw(store, {"base_url": "https://gw.example", "secret": secret})
    with pytest.raises(CredentialError) as err:
        store.load()
    message = str(err.value)
    assert str(store.path) in message and "secret" in message
    assert "evil" not in message.lower() and "1234" not in message
    view = store.view()
    assert view["secret_problem"] and view["error"] == message
    assert view["base_url"] == "https://gw.example"
    assert "evil" not in json.dumps(view).lower()
    # A blank secret field cannot keep it, and says so.
    form = {"base_url": view["base_url"], "auth_kind": view["auth_kind"], "headers": []}
    with pytest.raises(CredentialError, match="type a new one"):
        store.update({**form, "secret": ""})
    store.update({**form, "secret": "new-secret-5678"})
    creds = store.load()
    assert creds.secret == "new-secret-5678" and creds.base_url == "https://gw.example"


@pytest.mark.parametrize("base_url", ["gw.example", ["https://gw.example"]])
def test_a_stored_base_url_the_form_would_refuse_is_refused_and_marked(store, base_url):
    _write_raw(store, {"base_url": base_url, "secret": "s3cret-token-abcd"})
    with pytest.raises(CredentialError) as err:
        store.load()
    assert str(store.path) in str(err.value) and "base URL" in str(err.value)
    view = store.view()
    assert view["base_url_problem"] and view["secret_hint"] == "…abcd"
    store.update({"base_url": "https://gw.example", "secret": ""})
    assert store.load().base_url == "https://gw.example"


def _import_over_kept(store, tmp_path, env):
    """Import `env` over a stored file; return (error message, whether the file kept)."""
    store.save(Credentials(base_url="https://kept", secret="kept-secret-1111"))
    before = store.path.read_text(encoding="utf-8")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "tok-9999", **env}}))
    with pytest.raises(CredentialError) as err:
        store.import_claude_settings(settings)
    return str(err.value), settings, store.path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    "raw, kind",
    [({"X-Team": "evil-abc"}, "is an object,"), (["X-Team: evil-abc"], "is a list,")],
    ids=["dict", "list"],
)
def test_import_refuses_custom_headers_that_are_not_a_string(store, tmp_path, raw, kind):
    # `str()` of these used to be saved as the header "{'X-Team" or "['X-Team".
    message, settings, kept = _import_over_kept(store, tmp_path, {"ANTHROPIC_CUSTOM_HEADERS": raw})
    assert "ANTHROPIC_CUSTOM_HEADERS" in message and kind in message
    assert str(settings) in message and "evil" not in message
    assert kept


@pytest.mark.parametrize(
    "text, number",
    [("X-Team: abc\nno-colon-evil", 2), (": evil-value", 1), ("X-A: 1\n\nX-B:   ", 3)],
    ids=["no-colon", "no-name", "no-value"],
)
def test_import_refuses_a_custom_header_line_that_is_not_a_header_by_number(
    store, tmp_path, text, number
):
    message, _, kept = _import_over_kept(store, tmp_path, {"ANTHROPIC_CUSTOM_HEADERS": text})
    assert "ANTHROPIC_CUSTOM_HEADERS" in message and f"line {number}" in message
    assert "evil" not in message
    assert kept


@pytest.mark.parametrize(
    "base_url", ["https://gw.example.com\n", "https://gw .example.com", "https://gw\t.example"]
)
def test_import_refuses_a_base_url_with_whitespace_anywhere(store, tmp_path, base_url):
    message, _, kept = _import_over_kept(store, tmp_path, {"ANTHROPIC_BASE_URL": base_url})
    assert "ANTHROPIC_BASE_URL" in message and "space or line break" in message
    assert kept


def test_a_stored_base_url_with_a_trailing_newline_is_refused_and_marked(store):
    _write_raw(store, {"base_url": "https://gw.example.com\n", "secret": "s3cret-token-abcd"})
    with pytest.raises(CredentialError) as err:
        store.load()
    assert str(store.path) in str(err.value) and "base URL" in str(err.value)
    assert store.view()["base_url_problem"] == "has a space or line break in it"


def test_the_form_strips_spaces_around_a_typed_base_url_but_refuses_one_inside(store):
    store.update({"base_url": "  https://gw.example.com \n", "secret": "s3cret-token-abcd"})
    assert store.load().base_url == "https://gw.example.com"
    with pytest.raises(CredentialError, match="space or line break"):
        store.update({"base_url": "https://gw .example.com"})
    assert store.load().base_url == "https://gw.example.com"


@pytest.mark.parametrize(
    "headers, kind",
    [(["X-A: evil-value"], "list"), ("X-A: evil-value", "str")],
    ids=["list", "string"],
)
def test_stored_headers_that_are_not_an_object_are_refused_kept_and_replaceable(
    store, headers, kind
):
    _write_raw(store, {"secret": "s3cret-token-abcd", "headers": headers})
    before = store.path.read_text(encoding="utf-8")
    with pytest.raises(CredentialError) as err:
        store.load()
    message = str(err.value)
    assert str(store.path) in message and "headers" in message and kind in message
    assert "evil" not in message
    view = store.view()
    assert view["headers"] == [] and kind in view["headers_problem"]
    assert "evil" not in json.dumps(view)
    # A save that leaves headers out would write them back: refused, file kept.
    with pytest.raises(CredentialError, match="headers"):
        store.update({"base_url": "https://gw.example"})
    assert store.path.read_text(encoding="utf-8") == before
    # Rows from the form replace them.
    store.update({"headers": [{"name": "X-A", "value": "fixed-1234"}]})
    assert store.load().headers == {"X-A": "fixed-1234"}


@pytest.mark.parametrize("row", [{"name": ["X-A"], "value": "v"}, {"name": "X-A", "value": [1]}])
def test_a_form_header_row_that_is_not_text_is_refused_not_stringified(store, row):
    with pytest.raises(CredentialError, match="not a string"):
        store.update({"secret": "ok", "headers": [row]})
    assert not store.path.exists()


# The type matrix (T-202). Seven rounds on this file each found one more value that
# was coerced, dropped or skipped, mostly through `x or default`, which reads a
# falsy wrong type as blank. So every field meets every wrong type at every entry
# point it can reach. Only a missing key, null or "" is blank; each value here must
# be refused naming its field (stored file unchanged) or, in the view, marked.
WRONG = {
    "empty-list": [],
    "empty-object": {},
    "false": False,
    "true": True,
    "zero": 0,
    "one": 1,
    "list": ["s3cret-in-a-list"],
}


def _wrong(*skip):
    """WRONG as pytest params, less the ones that are the field's own right type."""
    return [pytest.param(v, id=k) for k, v in WRONG.items() if k not in skip]


GOOD_FILE = {
    "base_url": "https://gw.example",
    "auth_kind": "auth_token",
    "secret": "s3cret-token-abcd",
    "headers": {"X-A": "header-1234"},
}

# field -> (how to put the wrong value in the stored file, what load names, the
# view's mark). A header *name* is a JSON object key, so a stored file cannot give
# it a wrong type; it is in the form and import matrices instead. `{}` is a valid
# (empty) `headers` object, so it is not wrong there.
STORED = {
    "base_url": (lambda v: {**GOOD_FILE, "base_url": v}, "base URL", "base_url_problem"),
    "secret": (lambda v: {**GOOD_FILE, "secret": v}, "secret", "secret_problem"),
    "headers": (lambda v: {**GOOD_FILE, "headers": v}, "headers", "headers_problem"),
    "header value": (lambda v: {**GOOD_FILE, "headers": {"X-A": v}}, "header 'X-A'", None),
}


@pytest.mark.parametrize("field", list(STORED))
@pytest.mark.parametrize("value", _wrong())
def test_type_matrix_stored_file_load_refuses_and_view_marks(store, field, value):
    build, named, mark = STORED[field]
    if field == "headers" and value == {}:
        pytest.skip("an empty object is a valid headers map")
    _write_raw(store, build(value))
    before = store.path.read_text(encoding="utf-8")
    with pytest.raises(CredentialError) as err:
        store.load()
    message = str(err.value)
    assert str(store.path) in message and named in message
    assert credentials.json_type_words(value) in message and "s3cret-in-a-list" not in message
    view = store.view()
    assert view["error"] == message
    if mark:
        assert credentials.json_type_words(value) in view[mark]
    else:
        assert [r.get("problem") for r in view["headers"]] == [
            f"has {credentials.json_type_words(value)} value, not a string"
        ]
    # Never read as blank: a stored secret of the wrong type is still "set".
    if field == "secret":
        assert view["configured"] is True and view["secret_hint"] == "set"
    assert "s3cret-in-a-list" not in json.dumps(view)
    assert store.path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("value", _wrong())
def test_type_matrix_stored_auth_kind_keeps_its_documented_fallback(store, value):
    # The one exception, on purpose: T-195 ruled that a stored auth kind which is not
    # a known string falls back to the auth token, as unknown strings always did.
    _write_raw(store, {**GOOD_FILE, "auth_kind": value})
    assert store.load().auth_kind == credentials.AUTH_TOKEN
    assert store.view()["error"] == ""


def _row(**over):
    return {"headers": [{"name": "X-A", "value": "header-1234", **over}]}


# field -> (form body for a wrong value, words the refusal must carry). A `[]`
# headers is a valid empty list and a `{}` row a valid blank row, so neither is
# wrong for its own field.
FORM = {
    "base_url": (lambda v: {"base_url": v}, "base URL"),
    "auth_kind": (lambda v: {"auth_kind": v}, "auth_kind"),
    "secret": (lambda v: {"secret": v}, "secret"),
    "headers": (lambda v: {"headers": v}, "headers is a"),
    "header row": (lambda v: {"headers": [v]}, "header row 1"),
    "header name": (lambda v: _row(name=v), "header row's name"),
    "header value": (lambda v: _row(value=v), "header row's value"),
}
FORM_SKIP = {"headers": [], "header row": {}}


@pytest.mark.parametrize("field", list(FORM))
@pytest.mark.parametrize("value", _wrong())
def test_type_matrix_form_body_update_refuses_and_saves_nothing(store, field, value):
    build, named = FORM[field]
    if field in FORM_SKIP and value == FORM_SKIP[field]:
        pytest.skip("the right type for this field")
    _write_raw(store, GOOD_FILE)
    before = store.path.read_text(encoding="utf-8")
    with pytest.raises(CredentialError) as err:
        store.update(build(value))
    message = str(err.value)
    if field == "headers" and isinstance(value, list):
        # A non-empty list is a list of rows; its first row is the wrong type.
        named, value = "header row 1", value[0]
    assert named in message and "s3cret-in-a-list" not in message
    if field != "auth_kind":
        assert credentials.json_type_words(value) in message
    assert store.path.read_text(encoding="utf-8") == before


# settings.json variable -> the env it sits in. The token's case keeps a good API key
# beside it, so a wrong-typed token cannot be passed over for the key.
IMPORT = {
    "ANTHROPIC_BASE_URL": {"ANTHROPIC_AUTH_TOKEN": "tok-9999"},
    "ANTHROPIC_AUTH_TOKEN": {"ANTHROPIC_API_KEY": "key-9999"},
    "ANTHROPIC_API_KEY": {},
    "ANTHROPIC_CUSTOM_HEADERS": {"ANTHROPIC_AUTH_TOKEN": "tok-9999"},
}


@pytest.mark.parametrize("variable", list(IMPORT))
@pytest.mark.parametrize("value", _wrong())
def test_type_matrix_settings_import_refuses_and_leaves_the_file(store, tmp_path, variable, value):
    _write_raw(store, GOOD_FILE)
    before = store.path.read_text(encoding="utf-8")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": {**IMPORT[variable], variable: value}}))
    with pytest.raises(CredentialError) as err:
        store.import_claude_settings(settings)
    message = str(err.value)
    assert str(settings) in message and variable in message
    assert credentials.json_type_words(value) in message and "s3cret-in-a-list" not in message
    assert store.path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("env", _wrong("empty-object"))
def test_type_matrix_settings_env_of_the_wrong_type_is_refused_by_type(store, tmp_path, env):
    # `or {}` read a `false` or `[]` env as no env, reported as a missing token.
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": env}))
    with pytest.raises(CredentialError, match=f"env is {credentials.json_type_words(env)}"):
        store.import_claude_settings(settings)


# T-257: the refusals above used to write `type(x).__name__`, so a user read "is a
# int, not a string" or "has a dict value". The matrix tests now compare against
# `json_type_words` itself, so this one pins the words independently of the helper.
# "a list" is not here: Python's name for a list and the JSON word are the same
# word, so it cannot tell the two wordings apart. `\b` keeps "a string" and
# "a boolean" from matching "a str" and "a bool".
_PYTHON_WORDS = re.compile(r"\ban? (int|bool|dict|str|float|NoneType)\b")


def _refusals(store, tmp_path, value) -> list[str]:
    """Every credentials refusal a wrong-typed `value` can produce, one per entry point."""
    out = []

    def caught(call):
        try:
            call()
        except CredentialError as exc:
            out.append(str(exc))

    for build, _named, _mark in STORED.values():
        _write_raw(store, build(value))
        caught(store.load)
        out.append(json.dumps(store.view()))
    _write_raw(store, GOOD_FILE)
    for build, _named in FORM.values():
        caught(lambda build=build: store.update(build(value)))
    settings = tmp_path / "settings.json"
    for variable, env in IMPORT.items():
        settings.write_text(json.dumps({"env": {**env, variable: value}}))
        caught(lambda: store.import_claude_settings(settings))
    settings.write_text(json.dumps({"env": value}))
    caught(lambda: store.import_claude_settings(settings))
    settings.write_text(json.dumps(value))
    caught(lambda: store.import_claude_settings(settings))
    return out


@pytest.mark.parametrize("value", _wrong())
def test_type_refusals_use_json_words_never_python_type_names(store, tmp_path, value):
    messages = _refusals(store, tmp_path, value)
    assert messages
    for message in messages:
        assert not _PYTHON_WORDS.search(message), message


@pytest.mark.parametrize(
    ("value", "words"),
    [
        (1, "a number"),
        (0, "a number"),
        (True, "a boolean"),
        ({"k": 1}, "an object"),
        ([1], "a list"),
    ],
)
def test_type_refusals_say_the_json_type_in_plain_words(store, tmp_path, value, words):
    _write_raw(store, {**GOOD_FILE, "secret": value})
    with pytest.raises(CredentialError, match=f"secret is {words}, not a string"):
        store.load()
    _write_raw(store, {**GOOD_FILE, "headers": {"X-A": value}})
    assert [r.get("problem") for r in store.view()["headers"]] == [
        f"has {words} value, not a string"
    ]
    assert credentials.json_type_words(value) == words


@pytest.mark.parametrize("blank", [None, ""], ids=["null", "empty"])
def test_null_and_empty_still_mean_blank_everywhere(store, tmp_path, blank):
    # The other side of the matrix: these, and only these, are blank.
    _write_raw(store, {"base_url": blank, "secret": "s3cret-token-abcd", "headers": blank})
    assert store.load().base_url == "" and store.load().headers == {}
    store.update({"base_url": blank, "auth_kind": blank, "secret": blank, "headers": blank})
    assert store.load().secret == "s3cret-token-abcd"
    settings = tmp_path / "settings.json"
    env = {"ANTHROPIC_AUTH_TOKEN": blank, "ANTHROPIC_API_KEY": "key-9999"}
    settings.write_text(json.dumps({"env": {**env, "ANTHROPIC_BASE_URL": blank}}))
    creds = store.import_claude_settings(settings)
    assert creds.auth_kind == credentials.API_KEY and creds.base_url == ""


@pytest.mark.parametrize(
    "headers, kind", [(["X-A: evil-value"], "a list"), ("X-A: evil-value", "a string")]
)
@pytest.mark.parametrize(
    "rows", [[], [{"name": "", "value": ""}]], ids=["no-rows", "only-blank-rows"]
)
def test_save_with_no_rows_over_bad_stored_headers_is_refused(store, headers, kind, rows):
    # The Settings page always sends `headers`, empty when there are no rows, so
    # `{}` used to be saved over stored headers the view had only marked.
    _write_raw(store, {"secret": "s3cret-token-abcd", "headers": headers})
    before = store.path.read_bytes()
    with pytest.raises(CredentialError) as err:
        store.update({"base_url": "https://gw.example", "headers": rows})
    message = str(err.value)
    assert str(store.path) in message and f"headers is {kind}, not an object" in message
    assert "add the header rows again" in message and "evil" not in message
    assert store.path.read_bytes() == before
