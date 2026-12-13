"""The user-facing documents still name what the code owns.

Not a test of any behaviour -- a test of the documentation, in the shape of
test_refusal_fixtures.py. Every predicate asserts on a set the code already
exports (`cli.subcommand_names`, `paths.STAGES`, `skills.expected_skill_names`,
`validate.STAGE_ARTIFACTS`), never on a phrase. That is deliberate: a phrase pin
breaks on an innocuous reformat, which has already happened once in this
repository's skill tests, so pinning prose would trade one staleness problem for
a noisier one.

Why this module exists, measured rather than supposed: four hand-maintained
counts were stale simultaneously -- twelve subcommands against seventeen, 1126
tests against 1677, eight skills against nine, three human gates against four --
and CLAUDE.md's own reconciliation of the test count, roughly 800 words updated
commit by commit, was still wrong by 299.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import subprocess
from functools import cache
from pathlib import Path
from types import ModuleType

import pytest

from rubrica import brief, paths, skills, validate
from rubrica.cli import subcommand_names

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"

PIPELINE = DOCS / "concepts" / "pipeline.md"
CLI_REF = DOCS / "reference" / "cli.md"
ARTIFACTS_REF = DOCS / "reference" / "artifacts.md"

# The drawn counterpart to pipeline.md, and the script that renders it. Loaded
# by path rather than imported: scripts/ is a directory of tools, not a package,
# which is how test_trajectory_fixtures.py already reaches its capture harness.
DIAGRAM = DOCS / "concepts" / "pipeline-diagram.html"
RENDERER = REPO_ROOT / "scripts" / "render-pipeline-diagram.py"


# CHANGELOG.md is generated, not written: scripts/release.sh builds each section
# from Conventional Commit subjects since the previous tag. That earns it an
# exclusion from the two *count* predicates and from nothing else, so this set is
# subtracted in _user_facing() below and added back in _citation_scanned().
#
# The count exclusion is the one docs/superpowers/ gets, on the same argument. A
# changelog section is a record of what a release contained, so a number written
# into it was true on its own date, and a predicate that bans a stale count must
# not fire on a record. A heading counting stages or skills is the same case.
#
# A tracker citation is not that case, which is why the citation predicate does
# read this file. A bare hash-and-number in a changelog line is not a fact that
# was once true; it is a pointer that resolves to a different, unrelated issue in
# the public repository -- the defect rewritten out of 128 sites, arriving in a
# user-facing root document by a route no other predicate covers. Written here
# without its hash for the reason given at _TRACKER_CITATION_BARE: this module is
# inside its own code scan set, so quoting the form would fail the predicate this
# comment documents. Measured -- it did, on the first draft of this comment.
#
# What is not checked, stated plainly because the comment this replaces claimed
# otherwise: nothing in this repository guards the commit subject that would
# produce such a line. No test or script reads the log for citations, and
# scripts/check-dco.sh reads `%s` only to print it in a failure message. There is
# no commit-subject guard, so the predicate over this file is the only thing
# between a subject written with a hash-number and a released changelog.
#
# The remedy for a hit is to edit CHANGELOG.md, and it is durable rather than
# overwritten -- measured, because the reasoning that excluded this file assumed
# the opposite. release.sh re-emits everything below line 1 verbatim beneath the
# new section, so a corrected line survives every later release; a citation
# corrected after v0.1.0 was still corrected after v0.2.0. The subject in the log
# stays as written, which is the one thing that cannot be fixed and, once the
# rendered document is right, does not need to be.
_GENERATED_ROOT_DOCS = {"CHANGELOG.md"}


@cache
def _tracked() -> frozenset[Path]:
    """Every path git tracks, as absolute paths.

    Both discovery helpers below walk the filesystem, and the filesystem is not
    the repository. Measured: an untracked SCRATCH_NOTE.md dropped at the root
    reddened the suite, and so did an untracked scratch .py under tests/ -- a
    reviewer's own working file failing a gate about what this project ships.
    Nothing about a file nobody has added is this module's business.

    On a tree with no git -- an unpacked sdist, say -- the helpers fall back to
    the raw filesystem walk. That is the conservative direction on purpose: the
    fallback scans more files than it should, never fewer, so the failure mode is
    the spurious hit this change fixes rather than a citation that slips through
    a guard reporting a clean tree.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "-z"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return frozenset()
    return frozenset(REPO_ROOT / name for name in out.split("\0") if name)


def _keep_tracked(paths: list[Path]) -> list[Path]:
    """`paths`, minus anything git does not track. Everything, if git said nothing.

    An empty _tracked() means the query failed rather than that the repository is
    empty -- git prints nothing in both cases and this module cannot run in the
    second -- so it is read as "unknown" and filters nothing.
    """
    tracked = _tracked()
    if not tracked:
        return paths
    return [path for path in paths if path in tracked]


def _user_facing() -> list[Path]:
    """Every document a reader with no build context is expected to read.

    The root set is *discovered*, not hand-typed, and that is the fix for a
    measured hole rather than a tidiness preference: the list used to name
    README.md, CONTRIBUTING.md and CLAUDE.md, so when SECURITY.md and
    CODE_OF_CONDUCT.md arrived all three predicates below went green over them.
    Measured before the change -- an `issue #N` citation appended to either file
    left the whole module passing. Discovery means the next root-level policy
    document is covered on the commit that adds it, with no edit here.

    docs/superpowers/ is excluded on purpose. It is recorded history: its counts
    are correct records of what was true on their own date, so a predicate that
    bans a count must not fire on them.

    Discovery is over tracked files, not over the filesystem -- see _tracked().
    """
    at_root = [
        path for path in sorted(REPO_ROOT.glob("*.md")) if path.name not in _GENERATED_ROOT_DOCS
    ]
    under_docs = [
        path
        for path in sorted(DOCS.rglob("*.md"))
        if "superpowers" not in path.relative_to(DOCS).parts
    ]
    found = [path for path in at_root if path.is_file()] + under_docs
    return _keep_tracked(found)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_pipeline_document_names_every_stage_in_contract_order():
    """paths.STAGES is the ordering and the on-disk numbering, so a document
    that lists the stages out of order is describing a different pipeline.

    Order, not just presence: every stage name is an ordinary English word
    (`emit`, `score`, `propose`), so presence alone is nearly satisfiable by
    accident in any prose about a pipeline. Position is not.
    """
    text = _read(PIPELINE)
    positions = []
    for stage in paths.STAGES:
        token = f"`{stage}`"
        assert token in text, f"pipeline.md never names the {stage} stage as {token}"
        positions.append(text.index(token))
    assert positions == sorted(positions), (
        "pipeline.md first names the stages in an order other than paths.STAGES: "
        f"{list(zip(paths.STAGES, positions, strict=True))}"
    )


@pytest.mark.parametrize("skill", sorted(skills.expected_skill_names()))
def test_every_skill_is_named_in_the_pipeline_document(skill):
    """skills.expected_skill_names() derives from STAGES minus the code-only
    stages, plus the orchestrator -- so this cannot drift from the code even if
    someone adds a stage and forgets the skill directory."""
    assert skill in _read(PIPELINE), f"pipeline.md never names {skill}"


# Every subcommand gets its own section, headed `rubrica <name>`. Parsed rather
# than substring-matched because most subcommand names are ordinary words that
# appear in prose anyway -- `validate`, `decide`, `emit`, `smoke` -- so a bare
# `in text` check would pass on a document that merely mentions them.
_CLI_SECTION = re.compile(r"^#{2,4}\s+`?rubrica\s+([a-z-]+)`?", re.MULTILINE)


def _documented_subcommands() -> set[str]:
    return set(_CLI_SECTION.findall(_read(CLI_REF)))


@pytest.mark.parametrize("name", sorted(subcommand_names()))
def test_every_subcommand_has_its_own_section(name):
    assert name in _documented_subcommands(), (
        f"docs/reference/cli.md has no `rubrica {name}` section"
    )


def test_no_section_documents_a_subcommand_that_does_not_exist():
    """The other direction: a section for a command that was renamed or removed
    is a worse defect than a missing one, because it reads as current."""
    stale = _documented_subcommands() - set(subcommand_names())
    assert not stale, f"cli.md documents commands cli.SUBCOMMANDS does not define: {sorted(stale)}"


def _artifact_kinds() -> set[str]:
    return {kind for kinds in validate.STAGE_ARTIFACTS.values() for kind in kinds}


# The stage-produced kinds, plus `waivers`, `adoptions`, `calibration`,
# `artifact-task` and `reference` by name. The union is needed because these are
# the kinds in validate.ARTIFACT_SCHEMAS that are in neither STAGE_ARTIFACTS nor
# CONFIG_KINDS: `waivers` and `adoptions` because no stage produces them and they
# live inside a run, `calibration` because no stage writes it yet and code writes
# it, not a person, and `artifact-task` and `reference` because the instantiate
# stage does not declare them yet, though check-refs reads them. Deriving the
# parameters from STAGE_ARTIFACTS alone never sees them -- the `waivers` entry
# shipped unguarded, and `adoptions` had none at all. Widening to ARTIFACT_SCHEMAS
# instead is wrong: it fails on `agents` and `gold`, which artifacts.md documents
# under their schema filenames (`agents-0.1.json`, `gold-0.1.json`) rather than as
# a kind.
_DOCUMENTED_KINDS = sorted(
    _artifact_kinds() | {"waivers", "adoptions", "calibration", "artifact-task", "reference"}
)


@pytest.mark.parametrize("kind", _DOCUMENTED_KINDS)
def test_every_artifact_kind_is_documented(kind):
    """Backtick-delimited on purpose: a bare `expected in text` check is
    satisfied by the string `suite-expected`, so two distinct artifact kinds
    would collapse into one and the missing one would never be noticed."""
    assert f"`{kind}`" in _read(ARTIFACTS_REF), (
        f"docs/reference/artifacts.md never names the {kind} artifact as `{kind}`"
    )


def _artifacts_section(heading: str) -> str:
    """One `## ` section of artifacts.md, up to the next one.

    Scoped rather than whole-file, because the predicate above is a *presence*
    check by design -- most kinds are documented under a grouped heading, so it
    asserts that the kind is named and not that it has a section. Measured: with
    the whole `waivers` entry deleted, `test_every_artifact_kind_is_documented`
    stays green on the one backticked mention left in the file's own intro
    paragraph. So for the one kind whose registry membership is the thing worth
    documenting, the section is read directly.
    """
    text = _read(ARTIFACTS_REF)
    start = text.index(heading)
    rest = text.index("\n## ", start + len(heading))
    return text[start:rest]


def test_adoptions_has_its_own_entry_naming_its_schema_and_path():
    """The presence check above is satisfied by the intro paragraph's mention of
    `adoptions`, so it alone cannot tell an entry from a passing reference.
    Measured: with the whole entry deleted it stays green. This reads the entry's
    own section and asks for the two names the code owns."""
    section = _artifacts_section("## `adoptions`")
    assert "adoptions-0.1.json" in section
    assert paths.RunPaths(Path("r")).adoptions.name in section


def test_the_waivers_entry_states_which_registries_it_is_in_and_out_of():
    """`waivers` is in `ARTIFACT_SCHEMAS` and deliberately in neither
    `STAGE_ARTIFACTS` nor `CONFIG_KINDS`, and each half of that has a reason a
    reader needs: no stage produces it, so no `validate --stage X` may hunt for
    it, and it lives inside a run, which is what the config set excludes. A
    reader who assumes it is a config looks for it beside a `--flag`; one who
    assumes it is stage output goes looking for the stage that writes it.

    Asserted on the three names the code owns rather than on prose, which is this
    module's rule, and scoped to the entry's own section so the file's intro
    sentence cannot satisfy it.
    """
    section = _artifacts_section("## `waivers`")
    for name in ("ARTIFACT_SCHEMAS", "STAGE_ARTIFACTS", "CONFIG_KINDS"):
        assert name in section, f"the waivers entry does not say where it sits in {name}"


# Each module that imports from `rubrica.waivers`, and the command a reader of
# artifacts.md knows it by. `cli` is the one that writes the file (`rubrica
# waive`), so it is held to the `Written by` bullet rather than `Read by`. `brief`
# imports only `remedy_choices` and reads waivers.json directly, but it is a
# reader all the same, so the import is a sound proxy for "touches the file".
# The dict is hand-kept on purpose: a new importer fails below until someone says
# which command it is and puts that command in the section.
_WAIVERS_IMPORTERS = {
    "refs": ("Read by", "check-refs"),
    "brief": ("Read by", "gate-brief"),
    "summary": ("Read by", "run-summary"),
    "cli": ("Written by", "rubrica waive"),
}


def _modules_importing_waivers() -> set[str]:
    """Module stems under src/rubrica/ that import from `rubrica.waivers`.

    Read with `ast` rather than grep, so a mention in a comment or docstring does
    not count, and both spellings (`from rubrica.waivers import x` and
    `from rubrica import waivers`) do.
    """
    import ast

    found: set[str] = set()
    for path in sorted((REPO_ROOT / "src" / "rubrica").glob("*.py")):
        if path.stem == "waivers":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.module == "rubrica.waivers" or (
                node.module == "rubrica" and any(a.name == "waivers" for a in node.names)
            ):
                found.add(path.stem)
    return found


def _waivers_bullet(label: str) -> str:
    """The text of one `- **<label>:**` bullet in the waivers section."""
    section = _artifacts_section("## `waivers`")
    start = section.index(f"- **{label}:**")
    end = section.find("\n- **", start + 1)
    return section[start : end if end != -1 else len(section)]


def test_every_module_that_imports_waivers_is_named_in_the_waivers_entry():
    """artifacts.md once named `gate-brief` as the one tolerant reader and left
    `run-summary` out, while cli.md said `run-summary` reads the file too. Tying
    the bullet to the importers means a new reader cannot be added without the
    entry naming it. Scoped to the bullet, not the section, because the section's
    prose may mention a command for another reason.

    Measured both ways: with `run-summary` removed from the `Read by` bullet this
    goes red; rewording the rest of the bullet stays green.
    """
    importers = _modules_importing_waivers()
    unmapped = importers - _WAIVERS_IMPORTERS.keys()
    assert not unmapped, f"modules import rubrica.waivers with no documented command: {unmapped}"
    for module in sorted(importers):
        label, command = _WAIVERS_IMPORTERS[module]
        assert f"`{command}`" in _waivers_bullet(label), (
            f"{module}.py imports rubrica.waivers, but the waivers entry's "
            f"{label!r} bullet does not name `{command}`"
        )


# Policy predicates. Unlike the four above, these do not check that a document
# names something the code owns -- they enforce a decision about what a document
# may contain. All were motivated by measurement, recorded here because a future
# author will feel them as friction and deserves the reason: four hand-maintained
# counts were stale simultaneously, and the ~800-word parenthetical in CLAUDE.md
# that existed purely to keep the test count honest was itself wrong by 299.

_TEST_COUNT = re.compile(r"\b\d{3,4}\s+(?:tests?|passed)\b")

_NUMBER = (
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"
)
# Only sets that grow. `## Two check layers` stays: there are exactly two by
# architecture, and a third would be a design change rather than an increment.
#
# `gates?` means the *human* gates, which are the set that grew -- three (after
# reconcile, score and challenge) until triage added gate 0. It cannot tell that
# sense from the closed one: `## The three gates you must pass`, over the three
# checks CI runs, matches too, and that is semantically the `Two check layers`
# case rather than a defect. Rewording the heading is the right response to such
# a hit -- CONTRIBUTING.md's own section is titled `## The gates, and the rest of
# what CI runs` for exactly this reason -- because narrowing the token would cost
# the predicate the case it exists for. Judge a hit before obeying it.
_GROWING = r"(?:stages?|skills?|subcommands?|gates?)"
# `[ \t]` rather than `\s`, twice, and `[^\n]*` rather than `.*`: with `\s+` the
# pattern spans the newline at the end of a heading and consumes words from the
# line below it. Measured on the pre-rewrite README, where `# 1, the coverage
# matrices at 2, the verdict tallies at 3` matched because `3` -> newline ->
# `rubrica ` -> `gate` satisfied NUMBER -> space -> word -> GROWING.
_COUNTED_HEADING = re.compile(
    rf"^#+[ \t]+[^\n]*\b{_NUMBER}[ \t]+(?:\w+[ \t]+)?{_GROWING}\b",
    re.IGNORECASE | re.MULTILINE,
)


def _without_fences(text: str) -> str:
    """Markdown text with fenced blocks blanked out.

    A shell comment inside a ```bash block starts with `#` and is not a
    heading. Measured: `# runs all three gates in order` inside a fence
    matched the heading pattern before this was added.
    """
    out, fence = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        out.append("" if fence else line)
    return "\n".join(out)


def _doc_id(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


# The bare token, not `docs/superpowers`. docs/README.md links the tree
# relatively, as `superpowers/`, because `docs/superpowers/` from inside docs/
# would be a broken link -- so a predicate keyed on the qualified path computes
# "nothing cites history" and then fails its own allowlist assertion on a
# correct tree. Measured: docs/README.md carries `superpowers` four times, on two
# lines (each is a link whose text and target both spell it), and
# `docs/superpowers` zero times.
_HISTORY_TREE = "superpowers"


# Citations of the internal tracker. Issue numbers do not survive the move to the
# public repository: its own numbering starts from one, so a bare hash-and-number
# written here resolves to a different, unrelated issue there. That is worse than a
# dead link -- it is a live link to the wrong thing -- so every citation was
# rewritten to name its finding and point at docs/design/findings.md.
#
# `\s+` rather than a space, and no line anchors, because four citations wrapped
# across a line break: the word `issue` ended one line and the number began the
# next, in brief.py, refs.py, rounds.py and utilisation.py. A line-scoped search
# reports fewer hits than exist, so a line-based guard would have gone green over
# the exact four it could not see -- a passing gate over the defect it exists for.
#
# `PR #N` and `(#N)` are included although the tree carried none of either when
# this was written: both are pointer forms a future comment would reach for, and
# the point of a guard is the citation nobody has written yet.
_TRACKER_CITATION = re.compile(
    r"\bissues?\s+#?\d+\b|\bPR\s+#\d+\b|\(#\d+\)",
    re.IGNORECASE,
)

# The bare form, and it is not optional. Measured over the pre-rewrite tree
# (commit 3300022, both scan sets): the pattern above found 118 sites and this one
# ten more -- a lone 19 in refs.py, a 20, two 15s and a 12 across the test tree, a
# 36 in test_skills_reconcile_family.py, and three 3s and a 4 in limitations.md,
# each written with a bare hash and no `issue` in front of it. One of those ten,
# the 20, was the only citation anywhere of a fourteenth issue nobody had noticed
# was referenced at all. A guard without this half would have gone green over every
# one of them.
#
# Those numbers are written without their hash on purpose: this module is inside
# the scan set below, so quoting a citation here would fail the predicate this
# comment documents.
#
# Hex-digit context excluded on both sides, because the CSS colours in this
# repository are pure decimal (`#121514`, `#212327`) and a bare hash-digit pattern
# otherwise matches their leading digits. The lookahead is what does that work: it
# forces the match to consume the whole hex-ish run, so a leading fragment of a
# colour never matches on its own.
#
# The width alternation is `1-5 or 7+`, and the gap at exactly six is the whole
# reason it is written as an alternation rather than as `\d+`: this tree holds
# several six-digit pure-decimal colours, and unlike the shorter forms they occur
# off a declaration line too (`ground="#121514"` in render-readme-diagram.py), so no
# line-context rule could tell them from a citation. Excluding the width is the only
# discriminator available. The three-digit form is matched here and filtered by the
# property-declaration rule in _bare_citations below.
#
# It was `1-3` when written, which silently exempted every four-digit citation --
# the public repository this guard exists for will reach four-digit issue numbers,
# and neither other predicate sees a bare form, so those citations would have
# shipped. Widening cost something, and it is worth recording what: **a four-digit
# run can be a colour after all.** CSS hex comes in three, four, six and eight digit
# forms, the four and eight digit ones carrying an alpha nibble, and summary_html.py
# uses two of them. They are filtered by line context, as the three-digit form
# already was. No eight-digit colour exists here today; if one is added off a
# declaration line, this comment is where to record the same trade.
#
# The residual blind spot is a six-digit bare citation. That trade is deliberate and
# this repository's numbering is nowhere near it.
#
# `&` joins the lookbehind for the same widening: summary_html.py writes its check
# mark, cross and warning sign as HTML numeric character references, whose numbers
# are four and five digits. The three-digit cap was concealing that family by
# accident, and the widening surfaced all five references as citations. An entity
# always puts `&` immediately before the hash and a citation never does, so the
# lookbehind separates them exactly -- no line-context filter needed.
_TRACKER_CITATION_BARE = re.compile(r"(?<![0-9A-Fa-f#&])#(\d{1,5}|\d{7,})(?![0-9A-Fa-f])")

# The false-positive families, each eyeballed against the tree rather than guessed:
# `notes#2.md` is a filename this repo uses as a fixture example, a declaration like
# `color: #000` is a colour and not a reference, "Success criterion #1" in
# test_toy_end_to_end.py is a label, and an HTML numeric character reference is a
# glyph -- that last pair, entities and alpha colours, surfaced only when the width
# cap came off, which is the argument for guarding all of them by test rather than
# by inspection. Narrow this list only with evidence -- each entry stands for real
# content that would otherwise fail the gate.
#
# Each is quoted above in the form its own filter recognises, which makes this
# comment a live example of that filter: break the colour rule or the criterion
# rule and this file is the first to fail.
_CITATION_FALSE_POSITIVES = ("notes#", "#2.md")


def _bare_citations(text: str) -> list[str]:
    """Bare hash-number hits, minus the three verified false-positive families.

    Filtered per line rather than per match: all three families are recognisable
    only from their context -- a bare number is a citation everywhere except beside
    a filename like `notes#2.md`, and a three-digit one is a colour only where a
    `color:` property precedes it.
    """
    out = []
    for m in _TRACKER_CITATION_BARE.finditer(text):
        end = text.find("\n", m.end())
        line = text[text.rfind("\n", 0, m.start()) + 1 : end if end != -1 else len(text)]
        if any(tok in line for tok in _CITATION_FALSE_POSITIVES):
            continue
        if re.search(r"(?:color|fill|background|stroke|border)[a-z-]*\s*:", line):
            continue
        if re.search(r"criterion\s+#", line):
            continue
        out.append(m.group(0))
    return out


def _code_files() -> list[Path]:
    """The source, test and script files the citation guard scans.

    The predicates above run over documentation only. This set exists because 104
    of the 128 tracker citations lived in code comments and docstrings -- 81% of
    them -- so a docs-only guard would have reported a clean tree over four fifths
    of the defect.

    Fixtures and vendored trees are excluded for the same reason docs/superpowers/
    is: tests/fixtures/ holds committed capture and recording output, a record
    rather than prose, and a guard that fired on a record would demand an edit the
    project's own rules forbid. Measured at commit 3300022 and again at HEAD: the
    excluded paths carry no citation, so the exclusion costs no coverage today and
    prevents an unfixable failure later.

    Tracked files only, for the reason at _tracked(): an untracked scratch .py
    under tests/ failed this predicate before the filter existed.
    """
    keep = {".py", ".sh", ".json", ".md"}
    skip = ("fixtures", "node_modules", "__pycache__")
    out: list[Path] = []
    for top in ("src", "tests", "scripts"):
        for path in sorted((REPO_ROOT / top).rglob("*")):
            if not path.is_file() or path.suffix not in keep:
                continue
            if any(part in skip for part in path.relative_to(REPO_ROOT).parts):
                continue
            out.append(path)
    return _keep_tracked(out)


def _citation_scanned() -> list[Path]:
    """_user_facing(), plus the generated root documents it subtracts.

    Only the citation predicate uses this. The reasoning is at
    _GENERATED_ROOT_DOCS: a stale count in a changelog section is a record, a
    tracker citation there is a broken pointer, so the two predicates want
    different sets over the same file.

    `is_file()` because the set is a policy, not an inventory -- CHANGELOG.md
    exists here, but a generated document named before it is written must not
    fail collection.
    """
    extra = [REPO_ROOT / name for name in sorted(_GENERATED_ROOT_DOCS)]
    return _user_facing() + [path for path in extra if path.is_file()]


@pytest.mark.parametrize("doc", _user_facing(), ids=_doc_id)
def test_no_user_facing_document_carries_a_hand_typed_test_count(doc):
    """The count grows with every capability, so a number typed into prose is
    wrong shortly after it is written. `make test` reports the real one."""
    hits = _TEST_COUNT.findall(_read(doc))
    assert not hits, f"{_doc_id(doc)} states a test count ({hits}); run make test instead"


@pytest.mark.parametrize("doc", _user_facing(), ids=_doc_id)
def test_no_heading_counts_something_that_grows(doc):
    hits = _COUNTED_HEADING.findall(_without_fences(_read(doc)))
    assert not hits, (
        f"{_doc_id(doc)} has a heading counting stages/skills/subcommands/gates: {hits}"
    )


@pytest.mark.parametrize("doc", _citation_scanned(), ids=_doc_id)
def test_no_user_facing_document_cites_the_internal_tracker(doc):
    """A bare hash-number resolves to an unrelated issue in the public repository.

    Findings are named and anchored at docs/design/findings.md instead.

    Scanned over _citation_scanned() rather than _user_facing(), so CHANGELOG.md
    is included although the count predicates above skip it -- see
    _GENERATED_ROOT_DOCS for why the two sets differ.
    """
    text = _read(doc)
    hits = _TRACKER_CITATION.findall(text) + _bare_citations(text)
    assert not hits, (
        f"{_doc_id(doc)} cites the internal tracker: {hits}. "
        "Name the finding and link docs/design/findings.md instead."
    )


@pytest.mark.parametrize("src", _code_files(), ids=_doc_id)
def test_no_source_file_cites_the_internal_tracker(src):
    """The same rule for code. 104 of the 128 citations were here."""
    text = _read(src)
    hits = _TRACKER_CITATION.findall(text) + _bare_citations(text)
    assert not hits, (
        f"{_doc_id(src)} cites the internal tracker: {hits}. "
        "Name the finding and cite docs/design/findings.md instead."
    )


# Both directions for the bare-citation predicate, over synthetic text rather than
# over the tree: the tree is clean, so a tree-scoped assertion can only ever show
# the predicate going green and would never have shown it going red. CLAUDE.md asks
# for both directions measured, and this is where the measurement lives.
#
# Every sample builds its hash by concatenation. A literal one would make this
# module fail the two gates above, which scan it -- the same constraint the
# comment at _TRACKER_CITATION_BARE describes.
_HASH = "#"


@pytest.mark.parametrize("digits", ["3", "19", "118", "1234", "12345"])
def test_the_bare_citation_predicate_catches_every_issue_number_width(digits):
    r"""Four digits and up matter: the public repository will reach them, and
    neither of the other two predicates sees a bare form -- `issues?\s+#?\d+`
    needs the word issue in front of it and `\(#\d+\)` needs parentheses. A
    width the guard cannot see is a citation that ships."""
    text = f"see {_HASH}{digits} for the ruling"
    assert _bare_citations(text) == [f"{_HASH}{digits}"]
    assert not _TRACKER_CITATION.findall(text), (
        "sample reachable by the worded predicate, so it cannot measure the bare one"
    )


@pytest.mark.parametrize(
    "line",
    [
        "  color: #121514;",
        "  background: #212327",
        "  fill: #000",
        "  stroke: #ffffff;",
        "a fixture path like notes#2.md",
        "Success criterion #1 holds",
        # HTML numeric character references, from summary_html.py: a check mark, a
        # cross and a warning sign. Four and five digits, so widening the predicate
        # past three exposed them -- the old cap was hiding this family by accident
        # rather than on purpose, which is why it is guarded here now.
        "<td>&#10003;</td>",
        "<span>&#9888;</span>",
        "&#8884; and &#8886;",
        # Four-digit hex colours *with alpha*, verbatim from summary_html.py. CSS
        # accepts 3, 4, 6 and 8 digit forms, the 4 and 8 digit ones carrying an
        # alpha nibble, so a four-digit run is not the safely-not-a-colour width it
        # first appears to be. Both sit on `border` declarations, which is why the
        # property list below has to reach hyphenated border properties.
        "th, td { padding: .3rem; border-bottom: 1px solid #8884; }",
        ".spine li { border: 1px solid #8886; border-radius: 3px; }",
    ],
)
def test_the_bare_citation_predicate_still_ignores_its_false_positive_families(line):
    """The other direction. Each entry stands for real content in the tree, so a
    widened predicate that reddens one of these has broken the gate rather than
    tightened it.

    Two of these families were invisible while the width cap was three digits and
    became reachable the moment it came off, which is the case for keeping them
    here as samples rather than trusting a reading of the tree: the entity
    references and the alpha colours were both found by this suite going red, not
    by anyone noticing them.
    """
    assert _bare_citations(line) == []


def _renderer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_pipeline_diagram", RENDERER)
    assert spec is not None and spec.loader is not None, f"cannot load {RENDERER}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_diagram_draws_every_stage_in_contract_order():
    """The drawing carries the same stage list as pipeline.md, so it can go stale
    the same way -- and a drawing does it silently, because nobody re-reads an
    image looking for a missing row. ROWS is the renderer's whole content model,
    so asserting on it is asserting on the drawing.
    """
    rows = _renderer().ROWS
    drawn = [row["name"] for row in rows if row["kind"] == "stage"]
    assert drawn == list(paths.STAGES), (
        "the pipeline diagram's ROWS table does not draw paths.STAGES in order: "
        f"{drawn} != {list(paths.STAGES)}"
    )


def test_the_committed_diagram_matches_a_fresh_render():
    """The page is committed so a reader needs no build step; this is what keeps
    that copy honest. Fires on either mistake: a hand-edit to the HTML, or a
    change to the renderer that was never re-rendered.

    The renderer is pure string building over ROWS -- no clock, no filesystem
    reads -- so a mismatch is always one of those two and never flake.
    """
    assert DIAGRAM.is_file(), f"{_doc_id(DIAGRAM)} is missing; run {_doc_id(RENDERER)}"
    assert _read(DIAGRAM) == _renderer().page(), (
        f"{_doc_id(DIAGRAM)} is stale or hand-edited; re-run {_doc_id(RENDERER)}"
    )


def test_claude_md_does_not_cite_recorded_history():
    """The instruction every agent in this repository follows must point at
    current documentation. It used to point into a dated build record."""
    assert _HISTORY_TREE not in _read(REPO_ROOT / "CLAUDE.md")


def test_only_the_docs_index_cites_recorded_history():
    citing = [_doc_id(doc) for doc in _user_facing() if _HISTORY_TREE in _read(doc)]
    assert citing == ["docs/README.md"], (
        "docs/README.md is the one user-facing file that may link recorded history; "
        f"these do: {citing}"
    )


@pytest.mark.parametrize("doc", sorted((REPO_ROOT / "src").rglob("*.md")), ids=_doc_id)
def test_no_shipped_markdown_cites_recorded_history(doc):
    """The same rule, over the prose that ships inside the package.

    _user_facing() covers README/CONTRIBUTING/CLAUDE and docs/, and stops there --
    which is exactly why rb-reconcile/SUPERSEDED.md kept pointing at a dated design
    record long after that record's "no implementation yet" heading went false. A
    SKILL.md is read by a dispatched model and an exercise.md by a reviewer, so a
    stale pointer in either is read the same way a stale pointer in docs/ is. No
    file under src/ may cite the tree; there is no index here to exempt.
    """
    assert _HISTORY_TREE not in _read(doc), (
        f"{_doc_id(doc)} cites recorded history; point at current documentation instead"
    )


# The README's own drawing. Same discipline as the detailed page above -- a
# content table in a script, the committed output compared against a fresh
# render -- because a README picture is the one drawing a reader sees before they
# have any way to tell it is out of date. It differs from that page in one respect
# only: it groups the stages into phases rather than giving each its own row, so
# the predicate below asserts on the partition rather than on a row per stage.
README_RENDERER = REPO_ROOT / "scripts" / "render-readme-diagram.py"


def _readme_renderer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_readme_diagram", README_RENDERER)
    assert spec is not None and spec.loader is not None, f"cannot load {README_RENDERER}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_readme_diagram_covers_every_stage_in_contract_order():
    """A partition, so this is stronger than the presence check a grouped drawing
    might seem to allow: concatenating the phases has to reproduce paths.STAGES
    exactly. Measured red on a stage deleted from its phase, on a renumbered gate,
    and on a hand-edited SVG.

    What it does not catch, also measured: moving `reconcile` from the second phase
    to the front of the third leaves the concatenation identical and passes. Which
    phase a stage belongs to is an editorial judgment about altitude, not a fact
    the code owns -- the same reason check-refs resolves a claim reference without
    ruling on whether the claim supports it. Reading the drawing is what catches
    that; this predicate catches the drift a reader would not notice.
    """
    covered = [stage for phase in _readme_renderer().PHASES for stage in phase["stages"]]
    assert covered == list(paths.STAGES), (
        "the README diagram's PHASES table does not partition paths.STAGES in order: "
        f"{covered} != {list(paths.STAGES)}"
    )


def test_every_readme_phase_line_accounts_for_exactly_one_stage_and_no_line_for_none():
    """The fold's guard, asserted in both directions.

    A phase may collapse a family of stages into one drawn line, so the partition
    test above -- which reads the unfolded `stages` lists -- can no longer see what
    the drawing actually sets. Two failures are possible and neither is visible in
    the SVG to anyone who does not already know the pipeline:

    - a stage in `stages` that no drawn line accounts for, which is a stage
      silently dropped from the drawing;
    - a drawn line that accounts for no stage, which is a fold prefix matching
      nothing -- a label standing for a family that is not there.

    Measured red both ways before being kept, one probe per half:

    - `folds=["deploy-"]` on the `compile` phase, a prefix matching none of its
      stages, failed the second half -- *the 'compile' phase draws a 'deploy*' line
      that accounts for no stage at all*;
    - moving `fold_lines`' append inside its `if label not in at` branch, so a fold
      keeps only the first stage it matches, failed the first -- *the 'select'
      phase draws lines accounting for ['survey', 'triage-slices'], not for its
      stages [...]*. The partition test above **passed** under that same mutation,
      which is the reason this predicate exists: it reads `stages`, and the drawing
      no longer does.

    Green on the committed table, and green with `folds` deleted from every phase
    (measured: the legend entry and its whole row fall away with it, and the canvas
    returns to its one-row height).

    The first half was `accounted == list(spec["stages"])` until
    `synthesise-interfaces` landed, and that spelling asserted one thing more than
    the property above: that every folded family occupies an *unbroken* run of its
    phase's stages. The pipeline falsified it. `synthesise-interfaces` sits between
    `reconcile-services` and `reconcile-seal` -- it reads the part the first writes,
    so the slot is a dependency, not a preference -- and it is not a `reconcile-`
    pass, so the `understand` phase's fold now spans a stage that draws its own
    line. List equality then failed on a table that is correct, which is a
    predicate wrong about the pipeline rather than a pipeline wrong about the
    predicate.

    So the two halves are spelled as what they always meant -- a multiset equality
    and a no-empty-line check -- plus the ordering claim the drawing does make,
    which list equality had been carrying implicitly: each line's own stages are in
    pipeline order, and the lines are ordered by where each begins. Four mutations
    measured red against this spelling, the two above and two that exist because
    ordering is now asserted directly rather than as a side effect:

    - `fold_lines`' append moved inside its `if label not in at` branch → *the
      'select' phase draws lines accounting for ['survey', 'triage-slices'], not
      for its stages [...]*;
    - `folds=["deploy-"]` on the `compile` phase → *draws a 'deploy*' line that
      accounts for no stage at all*;
    - `return list(reversed(lines))` → *the 'select' phase draws its lines
      ['triage*', 'survey'] in an order other than the pipeline's*;
    - the fold's `append` changed to `insert(0, stage)` → *the 'select' phase's
      'triage*' line draws ['triage-seal', ..., 'triage-slices'] out of pipeline
      order*.
    """
    renderer = _readme_renderer()
    for spec in renderer.PHASES:
        stages = list(spec["stages"])
        lines = renderer.fold_lines(spec)
        accounted = [stage for _, stages_of in lines for stage in stages_of]
        assert sorted(accounted) == sorted(stages), (
            f"the {spec['verb']!r} phase draws lines accounting for {accounted}, "
            f"not for its stages {stages}"
        )
        # Order, in the two senses the drawing claims: within a line, and between
        # lines. `stages.index` is safe because the multiset check above has already
        # established that every drawn stage is one of this phase's.
        for label, stages_of in lines:
            positions = [stages.index(stage) for stage in stages_of]
            assert positions == sorted(positions), (
                f"the {spec['verb']!r} phase's {label!r} line draws {stages_of} out of "
                f"pipeline order against its stages {stages}"
            )
        starts = [stages.index(stages_of[0]) for _, stages_of in lines if stages_of]
        assert starts == sorted(starts), (
            f"the {spec['verb']!r} phase draws its lines {[label for label, _ in lines]} in "
            f"an order other than the pipeline's against its stages {stages}"
        )
        # `stages_of`, like the two loops above: `stages` is the phase's own list and
        # every message here interpolates it. Binding a line's stages to that name was
        # harmless only because this is the last statement in the body, and an
        # assertion appended after it would have read one line's stages as the phase's.
        for label, stages_of in lines:
            assert stages_of, (
                f"the {spec['verb']!r} phase draws a {label!r} line that accounts for no "
                "stage at all: a fold prefix matching nothing hides whatever it was "
                "meant to stand for"
            )


def test_the_readme_diagram_marks_every_human_gate():
    """brief.GATES is the code-side source of truth -- `rubrica gate-brief` refuses
    any number outside it -- so the drawing's gates stay derived rather than typed.
    Gate 0 is why this exists: it was added after the other three, and every
    hand-maintained count of them went stale in the same commit.
    """
    marked = tuple(
        phase["gate"] for phase in _readme_renderer().PHASES if phase["gate"] is not None
    )
    assert marked == brief.GATES, (
        f"the README diagram marks gates {marked}; brief.GATES is {brief.GATES}"
    )


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_committed_readme_diagram_matches_a_fresh_render(theme):
    """Both themes, because the pair is what the README's <picture> element
    references and a reader only ever sees one of them -- so a stale dark file is
    invisible to anyone browsing in light mode, including the author who forgot
    to re-render."""
    renderer = _readme_renderer()
    path = renderer.OUTPUTS[theme]
    assert path.is_file(), f"{_doc_id(path)} is missing; run {_doc_id(README_RENDERER)}"
    assert _read(path) == renderer.svg(theme), (
        f"{_doc_id(path)} is stale or hand-edited; re-run {_doc_id(README_RENDERER)}"
    )


def test_the_readme_diagram_fold_legend_appears_only_when_something_folds():
    """A legend explaining a convention the drawing does not use is worse than no
    legend. caption_rows() is what drops the fold entry and its whole row, so the
    check is against the rendered SVG rather than against that helper: a legend
    kept by a bug in phase() would still be wrong.

    Ported from the footnote guard staged-reconcile wrote for its own fold, which
    explained the star in a footnote line rather than a legend row. The mechanism
    changed in the merge; the property it held did not.
    """
    renderer = _readme_renderer()
    words = "a starred line collapses the stages behind it into one"
    folds = bool(renderer.fold_marks())
    for theme in renderer.OUTPUTS:
        assert (words in renderer.svg(theme)) is folds, (
            f"the fold legend must appear exactly when something folds "
            f"(folds={folds}, marks={renderer.fold_marks()})"
        )


def test_fold_lines_folds_a_synthetic_family_this_test_owns():
    """A fold-triggering input this test owns, rather than the real PHASES.

    The real table is held by the two tests above and by the byte-compare, which
    would otherwise ratify whatever the renderer emitted at the moment the SVGs
    were committed. This spec cannot move when PHASES is re-partitioned, so a
    change to the phase table and a regression in the fold logic stay
    distinguishable.

    The expected lists are spelled out by hand rather than computed from the
    prefix or from any partition of the input spec: recomputing the fold here
    would be the same logic checking itself and could not catch a regression in
    that logic (the holds-identically shape).
    """
    renderer = _readme_renderer()
    spec = dict(
        stages=["intake", "reconcile-subjects", "reconcile-merge", "reconcile-seal", "propose"],
        folds=["reconcile-"],
    )
    assert renderer.fold_lines(spec) == [
        ("intake", ["intake"]),
        ("reconcile*", ["reconcile-subjects", "reconcile-merge", "reconcile-seal"]),
        ("propose", ["propose"]),
    ], (
        "three reconcile-* stages should collapse to one line, in the position "
        "the family occupied, with the unfolded stages either side kept in order"
    )

    # Edge case sharing the same root cause: a phase where every stage folds.
    assert renderer.fold_lines(
        dict(stages=["reconcile-subjects", "reconcile-merge"], folds=["reconcile-"])
    ) == [("reconcile*", ["reconcile-subjects", "reconcile-merge"])]

    # Two families in one phase, which the superseded single-prefix fold could not
    # express at all -- and the reason this mechanism is the one that survived.
    assert renderer.fold_lines(
        dict(stages=["triage-rule", "intake", "reconcile-gaps"], folds=["triage-", "reconcile-"])
    ) == [("triage*", ["triage-rule"]), ("intake", ["intake"]), ("reconcile*", ["reconcile-gaps"])]


def test_the_readme_references_both_diagram_themes():
    """The guard above keeps the files honest; this one keeps them reachable. A
    <picture> that lost its dark <source> still renders, which is exactly why the
    omission would go unnoticed on a light-themed page.
    """
    text = _read(REPO_ROOT / "README.md")
    renderer = _readme_renderer()
    for theme, path in renderer.OUTPUTS.items():
        rel = path.relative_to(REPO_ROOT).as_posix()
        assert rel in text, f"README.md never references the {theme} diagram, {rel}"
    dark = renderer.OUTPUTS["dark"].relative_to(REPO_ROOT).as_posix()
    source = text[text.index("<picture>") : text.index("</picture>")]
    assert "prefers-color-scheme: dark" in source and dark in source, (
        "README.md's <picture> does not offer the dark diagram under a "
        "prefers-color-scheme media query"
    )


def test_the_validate_stage_list_offers_exactly_the_contract_stages():
    """`validate --stage` takes one of paths.STAGES, so the document that lists
    the accepted values is either that list or wrong.

    Untested until now, and it drifted the way an untested list does: the
    staged-triage branch deleted the `triage` stage and added four, and this
    list kept offering the deleted one while naming only one of the four. A
    reader following it got exit 2 from a stage that no longer exists, and no
    hint that four stages they could validate were missing. Both halves are
    asserted -- every contract stage present, and nothing present that is not a
    contract stage -- because a list can drift in either direction and only the
    second half catches a deletion.
    """
    text = _read(CLI_REF)
    section = text[text.index("### `rubrica validate`") :]
    section = section[: section.index("\n### ")]
    offered = set(re.findall(r"`([a-z][a-z-]*)`", section))
    # The prose around the list names the flags and the layer too; only names
    # that are stages or look like them are the list's business.
    stage_shaped = {name for name in offered if name in set(paths.STAGES) or "triage" in name}
    assert stage_shaped == set(paths.STAGES), (
        "cli.md's validate --stage list disagrees with paths.STAGES: "
        f"missing {sorted(set(paths.STAGES) - stage_shaped)}, "
        f"offers non-stages {sorted(stage_shaped - set(paths.STAGES))}"
    )


ARTIFACT_CONTRACT = DOCS / "concepts" / "artifact-contract.md"
DISPATCHER = REPO_ROOT / "scripts" / "dispatch-stage.sh"


def _dispatcher_slice_ids() -> dict[str, str]:
    """Stage -> slice id name, read out of dispatch-stage.sh's slice `case`.

    The script is the one place this table lives, and it stays there rather than
    being lifted into Python: the dispatcher is the thing that actually refuses a
    slice id for a stage outside the table, so it is the list a document must
    match. Reading it here, instead of keeping a second copy in paths.py, is what
    leaves a single list that cannot drift from itself.
    """
    text = _read(DISPATCHER)
    block = text[text.index('case "$STAGE" in', text.index('SLICE_LINE=""')) :]
    block = block[: block.index("esac")]
    table: dict[str, str] = {}
    for stages, id_name in re.findall(r"^\s*([a-z|-]+)\)\s+SLICE_LINE=\"Your (\w+):", block, re.M):
        for stage in stages.split("|"):
            table[stage] = id_name
    assert table, "found no slice entries in dispatch-stage.sh's case; has its shape changed?"
    return table


def test_every_dispatcher_slice_stage_is_a_contract_stage():
    """A slice entry for a stage that is not in paths.STAGES is a stale row, and
    the doc test below would then demand the document repeat it."""
    unknown = set(_dispatcher_slice_ids()) - set(paths.STAGES)
    assert not unknown, f"dispatch-stage.sh takes a slice id for non-stages {sorted(unknown)}"


def test_the_artifact_contract_lists_exactly_the_dispatchers_fan_out_stages():
    """artifact-contract.md's fan-out list must be the set of stages the dispatcher
    gives a slice id to, each with the same id name.

    It drifted once: the list named four stages while the dispatcher took slices
    for six, missing `propose` (`batch_id`) and `triage-rule` (`slice_id`). Parsed
    from the bullets of the one-architectural-rule section, pairing the first
    backticked stage name with the backticked `*_id` beside it, so a reworded
    bullet stays green and a dropped one goes red. Measured both ways: deleting
    the `propose` bullet fails, rewriting every bullet's trailing prose passes.
    """
    text = _read(ARTIFACT_CONTRACT)
    section = text[text.index("## The one architectural rule") :]
    section = section[: section.index("\n## ")]
    documented: dict[str, str] = {}
    for line in section.splitlines():
        if not line.startswith("- "):
            continue
        names = re.findall(r"`([a-z][a-z_-]*)`", line)
        stages = [n for n in names if n in set(paths.STAGES)]
        ids = [n for n in names if n.endswith("_id")]
        if stages and ids:
            documented[stages[0]] = ids[0]
    assert documented == _dispatcher_slice_ids(), (
        "artifact-contract.md's fan-out list disagrees with dispatch-stage.sh: "
        f"doc {sorted(documented.items())}, dispatcher {sorted(_dispatcher_slice_ids().items())}"
    )


def test_claude_md_names_every_fan_out_slice_id():
    """CLAUDE.md's sentence on the fourth thing a fan-out member gets names the
    id kinds; it omitted `slice_id` until this test, so it is pinned to the same
    dispatcher table."""
    text = _read(REPO_ROOT / "CLAUDE.md")
    start = text.index("Fan-out members get a fourth thing")
    sentence = text[start : text.index(")", start)]
    named = set(re.findall(r"`(\w+_id)`", sentence))
    assert named == set(_dispatcher_slice_ids().values()), (
        f"CLAUDE.md names slice ids {sorted(named)}, the dispatcher takes "
        f"{sorted(set(_dispatcher_slice_ids().values()))}"
    )


# Sentinels no real segment contains. A plain 7 was tried first and dropped
# 07-report.json from the check, so the round sentinel is a number no stage
# directory's prefix can carry.
_ID_SENTINEL = "sentinel-id"
_ROUND_SENTINEL = 98765


def _run_paths_segments() -> set[str]:
    """Every fixed path segment a RunPaths accessor can produce.

    Properties give their whole path. Methods that take an id or a round are
    called with sentinels, and the segments that carry a sentinel are dropped,
    since the tree writes those as placeholders (`<scenario-id>`, `round-N`).
    """
    root = Path("/run-root")
    run = paths.RunPaths(root)
    produced: list[Path] = []
    for name, member in inspect.getmembers(paths.RunPaths):
        if name.startswith("_"):
            continue
        if isinstance(member, property):
            produced.append(getattr(run, name))
            continue
        if not inspect.isfunction(member):
            continue
        sig = inspect.signature(member)
        if sig.return_annotation not in ("Path", Path):
            continue
        params = list(sig.parameters.values())[1:]
        args = [_ROUND_SENTINEL if p.annotation in ("int", int) else _ID_SENTINEL for p in params]
        produced.append(getattr(run, name)(*args))
    segments: set[str] = set()
    for path in produced:
        for part in path.relative_to(root).parts:
            if _ID_SENTINEL not in part and str(_ROUND_SENTINEL) not in part:
                segments.add(part)
    return segments


def test_the_artifact_contract_tree_names_every_run_paths_artifact():
    """The run-directory tree in artifact-contract.md lists every file and
    directory RunPaths defines.

    Chosen over replacing the tree with a pointer to artifacts.md because the
    tree is the one picture of a whole run on a single screen; it had drifted to a
    stale sketch missing seven directories and twelve files, which is exactly
    what this pins.
    """
    text = _read(ARTIFACT_CONTRACT)
    section = text[text.index("## A run on disk") :]
    tree = section[section.index("```\n") + 4 :]
    tree = tree[: tree.index("```")]
    in_tree: set[str] = set()
    for line in tree.splitlines():
        entry = line.lstrip("│├└─  ")
        if not entry or entry.startswith("#"):
            continue
        in_tree.update(part for part in entry.split()[0].split("/") if part)
    missing = _run_paths_segments() - in_tree
    assert not missing, f"artifact-contract.md's run tree omits RunPaths entries {sorted(missing)}"


def test_cli_md_states_the_judge_defaults_the_code_uses():
    """cli.md's `[verifier]` list hand-types the judge defaults a user copies into a
    gateway setup: the default URL, the allowlisted host, the default model, and
    the per-judge share of the verifier budget. Each is a constant in code, so a
    change there must fail here rather than leave the reference describing an
    older package."""
    from rubrica.emit import JUDGE_ALLOWED_HOSTS, JUDGE_CALL_BUDGET_SEC, VERIFIER_TIMEOUT_SEC
    from rubrica.suite.verify import JUDGE_DEFAULT_MODEL, JUDGE_DEFAULT_URL

    text = " ".join(_read(CLI_REF).split())
    assert f"`RUBRICA_JUDGE_URL` (default `{JUDGE_DEFAULT_URL}`)" in text
    assert f"`RUBRICA_JUDGE_MODEL` (default `{JUDGE_DEFAULT_MODEL}`)" in text
    # The structured-output switch: its default is the first of verify.py's
    # accepted values, and emit writes that same default into task.toml.
    from rubrica.suite.verify import JUDGE_STRUCTURED_VALUES

    assert f"`RUBRICA_JUDGE_STRUCTURED` (default `{JUDGE_STRUCTURED_VALUES[0]}`" in text
    hosts = ", ".join(f'"{h}"' for h in JUDGE_ALLOWED_HOSTS)
    assert f"`allowed_hosts = [{hosts}]`" in text
    budget = f"`timeout_sec = {VERIFIER_TIMEOUT_SEC:g} + {JUDGE_CALL_BUDGET_SEC:g} × "
    assert budget in text, f"cli.md does not state the verifier budget as {budget!r}"
