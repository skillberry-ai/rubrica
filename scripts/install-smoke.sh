#!/usr/bin/env bash
# Build the wheel, install it into a clean venv outside the repository, and run
# `rubrica` from a folder outside the repository too.
#
# Why: the skills and schemas ship as package data (pyproject.toml's
# [tool.setuptools.package-data]), and until this script the wheel was built only
# at release, by publish.yml. Every other gate runs from the editable checkout,
# where a file missing from the package-data globs is still on disk and still
# found -- so a wheel that cannot find its own skills or schemas was first seen
# after it had been published.
#
# What it proves, step by step, each printed before it runs so a failure names
# the missing piece:
#   1. `rubrica check-skills` exits 0 -- the skills ship and their contracts resolve;
#   2. `rubrica --help` names every entry of `cli.SUBCOMMANDS`;
#   3. a survey of the toy fixture validates -- the schemas ship as package data.
#
# RUBRICA_SCHEMA_DIR and RUBRICA_SKILLS_DIR are unset, so the installed package's
# own copies are the only ones it can find; the working folder is outside the
# repository, so nothing resolves against the checkout by accident.
#
# Usage: scripts/install-smoke.sh            (from anywhere; finds the repo itself)
# Env:   INSTALL_SMOKE_PYTHON  Python for the clean venv (default 3.13)
#        INSTALL_SMOKE_KEEP=1  keep the temp folder for inspection
set -euo pipefail

unset RUBRICA_SCHEMA_DIR RUBRICA_SKILLS_DIR RUBRICA_SUITE_DIR

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python_version="${INSTALL_SMOKE_PYTHON:-3.13}"

# macOS sets TMPDIR with a trailing slash; strip it, or `$work` holds a `//` that
# the import-location check below cannot match against Python's normalised path.
tmp_base="${TMPDIR:-/tmp}"
work="$(mktemp -d "${tmp_base%/}/rubrica-install-smoke.XXXXXX")"
cleanup() {
    if [[ "${INSTALL_SMOKE_KEEP:-}" == 1 ]]; then
        echo "install-smoke: kept $work"
    else
        rm -rf "$work"
    fi
}
trap cleanup EXIT

step() { printf '\n==> %s\n' "$*"; }
fail() {
    printf 'install-smoke: FAIL: %s\n' "$*" >&2
    exit 1
}

# Build from a copy holding only the files git would ship -- tracked, plus
# untracked ones not ignored, minus any deleted from the working tree -- never
# from the checkout itself. Measured: setuptools reuses a leftover `build/lib/`
# and `*.egg-info/SOURCES.txt`, so with `"schema/*.json"` deleted from
# pyproject.toml's package-data an in-place build still shipped every schema and
# this script passed. CI's fresh checkout has neither directory; a contributor's
# has both after one local build.
step "copy the source tree git sees into a clean build folder"
src="$work/src"
mkdir -p "$src"
files=()
while IFS= read -r -d '' path; do
    [[ -e "$repo/$path" ]] && files+=("$path")
done < <(git -C "$repo" ls-files -z --cached --others --exclude-standard)
[[ ${#files[@]} -gt 0 ]] || fail "git ls-files found no files in $repo"
# One tar reading a NUL-separated list (GNU and BSD tar both take `--null -T -`),
# not xargs, which may split the list into several archives the reader stops after
# the first of.
(cd "$repo" && printf '%s\0' "${files[@]}" | tar --null -T - -cf -) | (cd "$src" && tar -xf -)
echo "copied ${#files[@]} files"

step "build the wheel"
uv build --wheel --quiet --out-dir "$work/dist" "$src" || fail "uv build did not produce a wheel"
shopt -s nullglob
wheels=("$work"/dist/rubrica-*.whl)
shopt -u nullglob
[[ ${#wheels[@]} -eq 1 ]] || fail "expected exactly one rubrica wheel in $work/dist, found ${#wheels[@]}"
wheel="${wheels[0]}"
echo "wheel: $(basename "$wheel")"

step "create a clean venv (Python $python_version) and install only the wheel"
uv venv --quiet --python "$python_version" "$work/venv"
uv pip install --quiet --python "$work/venv/bin/python" "$wheel" ||
    fail "the wheel did not install into a clean venv"
rubrica="$work/venv/bin/rubrica"
[[ -x "$rubrica" ]] || fail "the wheel installed no \`rubrica\` console script"

# Run from a folder that is not, and is not inside, the repository.
outside="$work/outside"
mkdir -p "$outside"
cd "$outside"

step "the installed package is the one being imported, not the checkout"
location="$("$work/venv/bin/python" -I -c 'import rubrica; print(rubrica.__file__)')"
echo "rubrica imported from: $location"
case "$location" in
    "$work"/venv/*) ;;
    *) fail "rubrica was imported from $location, not from the clean venv" ;;
esac

step "check-skills: every skill and its contract ship in the wheel and resolve"
"$rubrica" check-skills || fail "check-skills exited $? -- a skill or contract is missing from the wheel"

step "--help lists every name in cli.SUBCOMMANDS"
help_text="$("$rubrica" --help)" || fail "rubrica --help exited non-zero"
names="$("$work/venv/bin/python" -I -c 'from rubrica import cli; print("\n".join(cli.subcommand_names()))')"
[[ -n "$names" ]] || fail "cli.subcommand_names() returned nothing"
missing=()
while IFS= read -r name; do
    # Whole-word match, so `check` cannot pass for `check-refs`.
    grep -Eq "(^|[^a-z-])${name}([^a-z-]|$)" <<<"$help_text" || missing+=("$name")
done <<<"$names"
[[ ${#missing[@]} -eq 0 ]] || fail "rubrica --help does not list: ${missing[*]}"
echo "all $(wc -l <<<"$names" | tr -d ' ') subcommands listed"

step "survey + validate the toy fixture: the schemas ship as package data"
cp -R "$repo/tests/fixtures/toy" "$outside/toy"
run_dir="$("$rubrica" survey \
    --corpus "$outside/toy" \
    --runs-dir "$outside/runs" \
    --target-name toy \
    --target-interface http \
    --objective breadth)" || fail "rubrica survey failed on the toy fixture"
echo "run: $run_dir"
[[ -f "$run_dir/00-catalogue.json" ]] || fail "survey wrote no 00-catalogue.json in $run_dir"
"$rubrica" validate --run "$run_dir" --stage survey ||
    fail "validate --stage survey failed -- a schema is missing from the wheel"

printf '\ninstall-smoke: OK\n'
