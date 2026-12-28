"""Tests for scripts/lib/release-tag.sh and scripts/lib/release-notes.sh.

Both are sourced-only bash, so each case runs a `bash -c 'source ...; ...'`
snippet against a throwaway git repository. No network, no `gh`.

Ported from the harness's shell suite rather than transplanted as shell: see the
Phase 3 note in the implementation plan. The short version is that a separate
`make test-scripts` target would be a fourth gate on a project whose
documentation names exactly three.
"""

import itertools
import os
import subprocess
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
NOTES_LIB = REPO_ROOT / "scripts" / "lib" / "release-notes.sh"
TAG_LIB = REPO_ROOT / "scripts" / "lib" / "release-tag.sh"


# The developer's global and system git config must not reach the throwaway repos.
# Measured, not tidiness: a machine whose ~/.gitconfig declared config-based
# pre-commit and post-commit hooks (a secret scan with a 120-second timeout) ran
# them on every commit this module makes, and `make test` went past the 25-minute
# merge limit. The fixture sets user.name and user.email in the repo's own config,
# so nothing a case needs comes from global config. The same isolation
# test_release.py uses; the bash snippets get it too, since the libraries run git.
_GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def _env() -> dict[str, str]:
    # Built per call rather than at import, so a case that points the global config
    # at a hostile file with monkeypatch is still overridden -- that is how the
    # isolation is itself tested below.
    return {**os.environ, **_GIT_ENV}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=_env(),
    ).stdout


def _bash(repo: Path, lib: Path, snippet: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", f"source {lib}\n{textwrap.dedent(snippet)}"],
        cwd=repo,
        capture_output=True,
        text=True,
        env=_env(),
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.name", "Test Author")
    _git(r, "config", "user.email", "test@example.com")
    return r


# A process-wide counter rather than a count of the files in the worktree: the
# merge case commits on two branches, and a worktree-derived name repeats across
# them -- both sides write f1.txt -- which git reports as an add/add conflict and
# the merge then fails instead of exercising --no-merges.
_FILE_SEQ = itertools.count()


def _commit(repo: Path, subject: str, body: str = "", signoff: bool = False) -> None:
    (repo / f"f{next(_FILE_SEQ)}.txt").write_text(subject)
    _git(repo, "add", "-A")
    msg = subject if not body else f"{subject}\n\n{body}"
    # signoff runs the real `git commit -s` rather than appending the trailer to
    # `body` by hand, because *where* git puts the trailer is the thing under
    # test: it appends to an existing trailer block without a blank line, and
    # `BREAKING-CHANGE:` is itself a valid trailer token.
    _git(repo, "commit", "-q", *(["-s"] if signoff else []), "-m", msg)


# --- release-tag.sh ---------------------------------------------------------


@pytest.mark.parametrize(
    "tag,expected",
    [
        ("v1.2.3", 0),
        ("refs/tags/v1.2.3", 0),
        ("v0.3.0-rc1", 1),  # a pre-release is not a release
        ("v1.2", 1),
        ("1.2.3", 1),
        ("v1.2.3.4", 1),
    ],
)
def test_release_tag_is_accepts_only_exact_release_tags(repo, tag, expected):
    result = _bash(repo, TAG_LIB, f'release_tag_is "{tag}"')
    assert result.returncode == expected


def test_release_tag_latest_picks_the_highest_and_ignores_pre_releases(repo):
    _commit(repo, "chore: base")
    for tag in ("v0.1.0", "v0.9.0", "v0.10.0", "v0.11.0-rc1"):
        _git(repo, "tag", tag)
    result = _bash(repo, TAG_LIB, "release_tag_latest")
    # sort -V, so v0.10.0 outranks v0.9.0 -- a lexical sort would get this wrong.
    assert result.stdout.strip() == "v0.10.0"


def test_release_tag_latest_is_empty_and_succeeds_with_no_tags(repo):
    _commit(repo, "chore: base")
    result = _bash(repo, TAG_LIB, 'set -e; latest=$(release_tag_latest); echo "[$latest]"')
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"


# --- release-notes.sh -------------------------------------------------------


def test_notes_group_by_type_in_declared_order(repo):
    _commit(repo, "chore: base")
    _commit(repo, "fix(digest): bound a name")
    _commit(repo, "feat(brief): add a block")
    _commit(repo, "docs: explain the gate")
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~3..HEAD"').stdout
    assert out.index("### Features") < out.index("### Fixes") < out.index("### Documentation")
    assert "- **brief:** add a block" in out
    assert "- **digest:** bound a name" in out
    assert "- explain the gate" in out


def test_an_empty_range_produces_nothing(repo):
    """The only notes case whose assertion is purely negative, so the only one
    that needs the exit code checked as well.

    A bash failure -- a renamed function, an unsourceable library, a typo in the
    snippet -- also produces empty stdout, so `out.strip() == ""` alone is
    satisfied by the function not existing. Measured: renaming
    `generate_release_notes` in the library left this case green without the
    returncode assertion and reddens it with one. Every other case in this
    module asserts some substring is *present* in stdout, which no failure mode
    can satisfy, so none of them needs the same guard.
    """
    _commit(repo, "chore: base")
    result = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD..HEAD"')
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


def test_a_range_starting_at_a_tag_excludes_the_tagged_commit(repo):
    _commit(repo, "feat: before the tag")
    _git(repo, "tag", "v0.1.0")
    _commit(repo, "feat: after the tag")
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "v0.1.0..HEAD"').stdout
    assert "after the tag" in out
    assert "before the tag" not in out


def test_a_merge_commits_own_subject_is_excluded_but_its_content_is_not(repo):
    """--no-merges. This repository's history is merge-based, so this case is the
    one that decides whether generated notes are usable here at all."""
    _commit(repo, "chore: base")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, "feat(side): brought in by the merge")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "fix(main): on the trunk")
    _git(repo, "merge", "--no-ff", "-q", "--no-gpg-sign", "-m", "Merge the side branch", "side")
    # HEAD~2 is the base commit: the first-parent chain is base -> fix(main) ->
    # the merge, so HEAD~3 does not exist in this topology. Assert the merge
    # commit really is inside the range before asserting it is absent from the
    # notes -- otherwise the case below would pass on a range that never held it.
    in_range = _git(repo, "log", "--format=%s", "HEAD~2..HEAD")
    assert "Merge the side branch" in in_range
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~2..HEAD"').stdout
    assert "brought in by the merge" in out
    assert "on the trunk" in out
    assert "Merge the side branch" not in out


def test_unparseable_subjects_fall_under_other(repo):
    _commit(repo, "chore: base")
    _commit(repo, "just some words")
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~1..HEAD"').stdout
    assert "### Other" in out
    assert "- just some words" in out


def test_a_bang_in_the_subject_declares_a_breaking_change(repo):
    _commit(repo, "chore: base")
    _commit(repo, "feat(api)!: rename the flag")
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~1..HEAD"').stdout
    assert out.index("### Breaking changes") < out.index("### Features")
    assert "- **api:** rename the flag" in out
    # Breaking commits still appear under their own type: the section adds
    # emphasis without removing anything.
    assert out.count("rename the flag") == 2


def test_a_breaking_change_footer_wins_over_the_subject(repo):
    """The footer says what the reader must *do*; the subject only says what
    changed. Both spellings of the token are accepted."""
    _commit(repo, "chore: base")
    _commit(
        repo,
        "feat(cli): change the default",
        body="BREAKING CHANGE: pass --explicit to keep the\nold behaviour.",
    )
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~1..HEAD"').stdout
    assert "### Breaking changes" in out
    # Folded onto one line, and the footer's prose is used, not the subject's.
    assert "- **cli:** pass --explicit to keep the old behaviour." in out


def test_a_signed_off_hyphenated_footer_does_not_swallow_its_trailers(repo):
    """`BREAKING-CHANGE:` is a valid git trailer token, so `git commit -s`
    appends `Signed-off-by:` directly beneath it with *no* blank line -- the
    stop condition the blank-line case above relies on never arrives. Written
    with a real `-s` commit because a hand-built body cannot reach this."""
    _commit(repo, "chore: base")
    _commit(
        repo,
        "feat(api): require the new field",
        body="BREAKING-CHANGE: callers must pass the new field.",
        signoff=True,
    )
    # Assert the trailer really is flush against the footer before asserting it
    # stays out of the notes -- otherwise this passes on a message git spaced
    # out for us, which is the fixture-cannot-reach weakness it exists to close.
    msg = _git(repo, "show", "-s", "--format=%B", "HEAD")
    assert "the new field.\nSigned-off-by:" in msg
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~1..HEAD"').stdout
    assert "Signed-off-by" not in out
    assert "- **api:** callers must pass the new field." in out


def test_trailers_below_the_footer_do_not_leak_into_the_notes(repo):
    """Collection stops at the first blank line, so Signed-off-by and
    Co-Authored-By never reach a bullet."""
    _commit(repo, "chore: base")
    _commit(
        repo,
        "feat(cli): change the default",
        body="BREAKING CHANGE: pass --explicit.\n\nSigned-off-by: Test Author <test@example.com>",
    )
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~1..HEAD"').stdout
    assert "Signed-off-by" not in out
    assert "- **cli:** pass --explicit." in out


# --- tracker citations ------------------------------------------------------
#
# Added after v0.1.0: the release put nine tracker citations into CHANGELOG.md,
# carried verbatim out of subjects written before the tree's citations were
# rewritten, and tests/unit/test_docs_accuracy.py failed on main. Commit history
# is immutable, so the generator is the only place the fix can live -- and these
# are the cases that hold it there.
#
# Every citation below is *assembled* rather than written out, because this file is
# itself in that guard's scan set: a literal one here fails
# test_no_source_file_cites_the_internal_tracker, the very predicate these cases
# exist to keep satisfied. Measured -- the first draft of this module was written
# with literals and failed exactly that way. It is the same self-avoidance the
# guard's own patterns use, where `#?\d+` never matches a real citation either.
_HASH = "#"


def _bare(n: int) -> str:
    """The bare `hash-number` form."""
    return f"{_HASH}{n}"


def _issue(n: int) -> str:
    """The spelled `issue N` form the guard also rejects."""
    return f"issue {n}"


def test_a_subject_citing_the_tracker_reaches_no_bullet_with_the_citation(repo):
    """Every spelling the docs guard recognises, in one range.

    The bare form and the spelled form arrived together in the real failure, so they
    are asserted together rather than parametrised apart: a scrub that caught only
    one of them would still have shipped a red main.
    """
    pointers = [_bare(4), _issue(9), f"PR {_bare(12)}", f"({_bare(37)})"]
    _commit(repo, "chore: base")
    _commit(repo, f"fix(refs): correct three claims about {pointers[0]}")
    _commit(repo, f"docs: design the bounded loop for {pointers[1]}")
    _commit(repo, f"feat(cli): land the change from {pointers[2]}")
    _commit(repo, f"test(brief): pin the demotion {pointers[3]}")
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~4..HEAD"').stdout
    # The bullets still exist and still carry their scope and substance...
    assert "- **refs:** correct three claims about" in out
    assert "- design the bounded loop for" in out
    assert "- **cli:** land the change from" in out
    assert "- **brief:** pin the demotion" in out
    # ...and not one of the four pointers survived.
    for pointer in pointers:
        assert pointer not in out, f"{pointer!r} reached the notes"


def test_a_breaking_change_footer_citing_the_tracker_is_scrubbed_too(repo):
    """The footer is body prose, so it bypasses the subject scrub entirely.

    Worth its own case because a BREAKING CHANGE footer is exactly where a commit
    explains itself by pointing at an issue, and because the breaking section is
    built from a different code path than the buckets below it.
    """
    pointer = _bare(21)
    _commit(repo, "chore: base")
    _commit(
        repo,
        "feat(api)!: drop the legacy field",
        body=f"BREAKING CHANGE: callers must migrate, see {pointer} for the\nrationale.",
    )
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~1..HEAD"').stdout
    assert "### Breaking changes" in out
    assert "- **api:** callers must migrate, see for the rationale." in out
    assert pointer not in out


def test_the_scrub_agrees_with_the_docs_guard_that_rejected_the_release(repo):
    """The claim the scrub's own comment makes, asserted rather than asserted-to.

    The patterns are duplicated across a Python guard and a bash library because one
    cannot source the other. This case is what makes the duplication safe: it runs
    the *guard's* regexes over the *generator's* output, so widening one without the
    other fails here instead of at the next release.
    """
    from tests.unit.test_docs_accuracy import _TRACKER_CITATION, _bare_citations

    _commit(repo, "chore: base")
    _commit(repo, f"fix: correct what {_bare(19)} covered")
    _commit(repo, f"docs: re-baseline after {_bare(38)}, {_bare(39)} and {_bare(40)} merged")
    _commit(repo, f"chore: close {_issue(7)} and PR {_bare(8)}")
    _commit(repo, f"test: anchor {_bare(3)}'s figures to the catalogue")
    out = _bash(repo, NOTES_LIB, 'generate_release_notes "HEAD~4..HEAD"').stdout
    assert out.strip(), "no notes generated; the snippet or the range is wrong"
    hits = _TRACKER_CITATION.findall(out) + _bare_citations(out)
    assert not hits, f"the generator emitted what the docs guard rejects: {hits}"


def test_a_global_git_hook_does_not_reach_the_throwaway_repo(repo, tmp_path, monkeypatch):
    # A global config whose pre-commit hook always fails. `core.hooksPath` rather
    # than the config-based `hook.<name>.event` form the machine that prompted this
    # used, because every git this suite runs on understands it; either way the
    # hook lives in global config, which is what the isolation keeps out.
    hooks = tmp_path / "global-hooks"
    hooks.mkdir()
    hook = hooks / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'global hook ran' >&2\nexit 1\n")
    hook.chmod(0o755)
    cfg = tmp_path / "hostile.gitconfig"
    cfg.write_text(f"[core]\n\thooksPath = {hooks}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    _commit(repo, "feat: past the hook")
    assert _git(repo, "log", "-1", "--format=%s").strip() == "feat: past the hook"
