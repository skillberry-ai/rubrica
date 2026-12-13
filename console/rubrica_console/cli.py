"""`rubrica-console`: open the browser console over a folder of runs.

The console lives outside the `rubrica` package on purpose: the core is the
pipeline -- schemas, checks, seals, emit -- and the console is an operator's tool
built on top of it. It drives the pipeline only through the `rubrica` CLI and
`scripts/dispatch-stage.sh`, as subprocesses, so nothing in the core imports it or
knows it exists, and removing this folder removes the console and nothing else.

Exit codes follow the core CLI's contract as far as they apply: `0` when the server
is interrupted, `2` for a runs folder or run that does not exist, a port that cannot
be bound, a bad argument, or a manifest schema the parser cannot be built from. There
is no `1`: the console checks nothing itself, and the work it starts reports through
its own subprocesses' exit codes, in the page.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from rubrica.artifacts import ArtifactError
from rubrica.paths import RunPaths
from rubrica.validate import manifest_stage_efforts
from rubrica_console import credentials, jobs, server

CLEAN, USAGE = 0, 2


def default_lab() -> Path:
    """The lab when no `--lab` is given: `$RUBRICA_LAB`, else `${TMPDIR:-/tmp}/rubrica-lab`.

    This used to be `<runs-dir>/../lab`, which with the README's own
    `--runs-dir runs` put the lab -- full transcripts, prompts, job records -- and,
    beside it, dispatch-stage.sh's `cc-config-lab/` (a Claude Code config folder
    that may hold credential material) inside the repository, where `git add .`
    would pick both up. The temp folder is the simpler of the two rules weighed:
    "beside the runs dir unless that is inside a repo" needs a repo test, and a
    wrong answer from it is exactly the leak. It is also the script's own default,
    spelled the same way, so a console and a hand-run dispatch agree on one lab.
    An empty variable counts as unset, as `${VAR:-...}` treats it in the script.

    The `/tmp` is a literal on purpose, not `tempfile.gettempdir()`: that also
    reads `TEMP` and `TMP`, picks the first *writable* candidate (on Linux it can
    land on `/var/tmp` or the current directory), and caches its answer in
    `tempfile.tempdir` -- any of which would put the console's lab somewhere the
    script's `${TMPDIR:-/tmp}` does not, and two labs is the bug this default fixes.
    """
    lab = os.environ.get("RUBRICA_LAB")
    if lab:
        return Path(lab)
    # B108 waived: dispatch-stage.sh's own default; a working folder, not a secret temp file.
    return Path(os.environ.get("TMPDIR") or "/tmp") / "rubrica-lab"  # nosec B108


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rubrica-console",
        description="Open the browser console: start runs, run stages, hold gates, read reports.",
    )
    # One of the two: a folder of runs, or one run (whose parent becomes that folder).
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--runs-dir", default=None)
    where.add_argument("--run", default=None)
    # Loopback by default: the console can start model dispatches, which spend
    # money, and every run holds the target's corpus copies in 00-inputs/.
    # --host 0.0.0.0 is a choice an operator should have to type.
    parser.add_argument("--host", default=server.DEFAULT_HOST)
    # The Host/Origin check holds on every bind (see server.Handler._host_ok), so
    # reaching the console from another machine by name means listing that name.
    # Repeatable; a bare host name, no scheme, path or port.
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help="a host name the browser may use to reach the console (repeatable)",
    )
    parser.add_argument("--port", type=int, default=server.DEFAULT_PORT)
    parser.add_argument(
        "--root", default=None, help="where the file picker may browse (default: home)"
    )
    parser.add_argument(
        "--lab",
        default=None,
        help="the console's own job records and logs, outside every run "
        "(default: $RUBRICA_LAB, else $TMPDIR/rubrica-lab, as dispatch-stage.sh uses)",
    )
    # Three is rb-orchestrate's measured cap for the shared gateway (B3, B6.2).
    parser.add_argument("--max-parallel", type=int, default=3)
    parser.add_argument("--model", default=None, help="default model (default: $RUBRICA_MODEL)")
    parser.add_argument("--effort", default="medium", choices=manifest_stage_efforts())
    # A flag rather than an environment variable, so the env overrides CLAUDE.md
    # lists stay the whole set the package reads. Tests point it at a fake.
    parser.add_argument("--dispatch-script", default=None)
    # The console's own model credentials, set from its Settings page. A file
    # rather than the environment: a dispatch must not depend on which shell the
    # server happened to be started from.
    parser.add_argument(
        "--credentials",
        default=None,
        help="the console's model credentials file "
        "(default: ~/.config/rubrica/console-credentials.json)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    # Building the parser reads the manifest schema (--effort's choices), so a bad
    # RUBRICA_SCHEMA_DIR fails here, before any argument is parsed. Caught for the
    # same reason and with the same wording as rubrica's own cli.main: without it an
    # ArtifactError escapes as a traceback and exit 1, a code the console never uses.
    # ArtifactError is the schema missing or not JSON; KeyError and TypeError a
    # schema whose effort enum has moved or changed shape; OSError an unreadable file.
    try:
        parser = _parser()
    except (ArtifactError, OSError, KeyError, TypeError) as exc:
        print(
            f"error: cannot build the command-line parser: {type(exc).__name__}: {exc}. "
            "--effort's choices are read from the manifest schema; check "
            "RUBRICA_SCHEMA_DIR and that the rubrica package's schema/ data is installed",
            file=sys.stderr,
        )
        return USAGE
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse exits 0 for --help and 2 for a usage error; keep both, and
        # always return an int rather than letting SystemExit escape a caller.
        return CLEAN if exc.code == 0 else USAGE
    console = None
    try:
        if args.run:
            opened = Path(args.run).resolve()
            if not opened.is_dir():
                raise FileNotFoundError(f"run directory does not exist: {opened}")
            RunPaths(opened)
            runs_dir = opened.parent
        else:
            opened = None
            runs_dir = Path(args.runs_dir).resolve()
            if not runs_dir.is_dir():
                raise FileNotFoundError(f"runs directory does not exist: {runs_dir}")
        if args.max_parallel < 1:
            raise ValueError("--max-parallel must be at least 1")
        # socket.bind rejects a port outside 0-65535 with OverflowError, which used
        # to escape as a traceback and exit 1 after the lab was already created.
        # Checked here so a bad port is a usage error and nothing is made.
        server.check_port(args.port)
        # Checked here, before the console's lab is touched; make_server checks again
        # for any other caller.
        allow_hosts = [server.check_allow_host(name) for name in args.allow_host]
        lab = Path(args.lab) if args.lab else default_lab()
        console = jobs.Console(
            runs_dir,
            lab,
            dispatch_script=Path(args.dispatch_script) if args.dispatch_script else None,
            max_parallel=args.max_parallel,
            model=args.model or os.environ.get("RUBRICA_MODEL") or "sonnet",
            effort=args.effort,
            credentials=credentials.Store(Path(args.credentials) if args.credentials else None),
        )
        httpd = server.make_server(
            console,
            args.host,
            args.port,
            root=Path(args.root).expanduser() if args.root else None,
            allow_hosts=allow_hosts,
        )
    except (OSError, ValueError) as exc:
        # A folder that is not there, a port already taken, a bad number: the
        # operator's to fix, and nothing a retry could change.
        print(f"error: {exc}", file=sys.stderr)
        if console is not None:
            console.shutdown()
        return USAGE
    except Exception as exc:
        # Anything unplanned: the guide promises the console never exits 1, which
        # is what an escaping exception would give. One line, the type named so it
        # can still be diagnosed, and the Console's workers stopped if it was built.
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        if console is not None:
            console.shutdown()
        return USAGE
    url = server.url_of(httpd)
    if opened is not None:
        url += f"#/run/{opened.name}"
    # The URL on stdout, flushed, so a wrapper script can read it before the
    # server blocks.
    print(url, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        console.shutdown()
        httpd.server_close()
    return CLEAN


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
