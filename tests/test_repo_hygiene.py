"""Repository hygiene checks that only look at files git tracks.

The file list comes from `git ls-files`, so work that other chats have not committed yet (untracked
files) never causes a failure here. Four areas are covered:

1. Relative markdown links in README.md and docs/**/*.md point at a tracked file or folder.
2. Secrets stay out of git: `.env` is untracked, `.env.example` only holds placeholders, and no
   tracked text file contains something shaped like a bearer token or an API key.
3. Every tracked scenario file is valid JSON, and every conversation review starts with a heading.
4. The unambiguous part of the writing rule in AGENTS.md: no em dash or en dash in the docs.

Nothing here touches the network. The secret scan reports only a file, a line number and a pattern
label, never the text it matched.
"""

from __future__ import annotations

import json
import posixpath
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parent.parent


def git_ls_files() -> list[str]:
    """Every path git tracks, relative to the repo root, with forward slashes."""
    result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    return sorted(raw.decode("utf-8") for raw in result.stdout.split(b"\0") if raw)


def parent_dirs(paths: set[str]) -> set[str]:
    """Every folder that holds at least one of `paths`, at any depth."""
    folders: set[str] = set()
    for path in paths:
        parent = posixpath.dirname(path)
        while parent:
            folders.add(parent)
            parent = posixpath.dirname(parent)
    return folders


TRACKED_ALL = git_ls_files()
# A path that is tracked but deleted from the working tree is neither readable nor a usable link target.
TRACKED = [path for path in TRACKED_ALL if (ROOT / path).is_file()]
TRACKED_SET = set(TRACKED)
TRACKED_DIRS = parent_dirs(TRACKED_SET)


def read_tracked(path: str, encoding: str = "utf-8") -> str:
    return (ROOT / path).read_text(encoding=encoding)


# Markdown parsing helpers -------------------------------------------------------------------------

OPEN_FENCE_RE = re.compile(r"^[ \t>]*(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
CLOSE_FENCE_RE = re.compile(r"^[ \t>]*(?P<fence>`{3,}|~{3,})[ \t]*$")
INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)
PARAGRAPH_BREAK_RE = re.compile(r"(\n[ \t]*\n)")
INLINE_LINK_RE = re.compile(r"\]\(")
REFERENCE_DEF_RE = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:[ \t]*(<[^>\n]*>|\S+)", re.MULTILINE)
EXTERNAL_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.\-]+:|//)")
BACKSLASH_ESCAPE_RE = re.compile(r"\\([!-/:-@\[-`{-~])")


def blank(segment: str) -> str:
    """Replace every character except newlines with a space."""
    return re.sub(r"[^\n]", " ", segment)


def blank_code(text: str) -> str:
    """Return `text` with fenced code blocks and inline code spans blanked out.

    Only characters change (to spaces, newlines stay), so line numbers of everything else are kept.
    An unclosed fence runs to the end of the text, as in CommonMark.
    """
    lines: list[str] = []
    fence: tuple[str, int] | None = None
    for line in text.split("\n"):
        bare = line.rstrip("\r")
        if fence is None:
            opening = OPEN_FENCE_RE.match(bare)
            if opening and not (opening["fence"][0] == "`" and "`" in opening["info"]):
                fence = (opening["fence"][0], len(opening["fence"]))
                line = blank(line)
        else:
            closing = CLOSE_FENCE_RE.match(bare)
            if closing and closing["fence"][0] == fence[0] and len(closing["fence"]) >= fence[1]:
                fence = None
            line = blank(line)
        lines.append(line)
    # Inline code never spans a blank line, so handle one paragraph at a time.
    parts = PARAGRAPH_BREAK_RE.split("\n".join(lines))
    return "".join(INLINE_CODE_RE.sub(lambda match: blank(match.group(0)), part) for part in parts)


def has_open_bracket(prose: str, close_index: int) -> bool:
    """True when a `[` before `close_index` is still unclosed inside the same paragraph."""
    depth = 0
    for i in range(close_index - 1, -1, -1):
        char = prose[i]
        if char == "]":
            depth += 1
        elif char == "[":
            if depth == 0:
                return True
            depth -= 1
        elif char == "\n" and prose[i - 1 : i] == "\n":
            return False
    return False


def read_destination(prose: str, start: int) -> str:
    """Read an inline link destination that begins at `start`, just after `](`."""
    i = start
    while i < len(prose) and prose[i] in " \t\n":
        i += 1
    if prose[i : i + 1] == "<":
        end = prose.find(">", i + 1)
        newline = prose.find("\n", i + 1)
        if end == -1 or (newline != -1 and newline < end):
            return ""
        return prose[i + 1 : end]
    depth = 0
    j = i
    while j < len(prose):
        char = prose[j]
        if char == "\\" and j + 1 < len(prose):
            j += 2
            continue
        if char in " \t\n":
            break
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                break
            depth -= 1
        j += 1
    return BACKSLASH_ESCAPE_RE.sub(r"\1", prose[i:j])


def extract_links(text: str) -> list[tuple[int, str]]:
    """Return (line number, destination) for every link outside code.

    Covers inline links and images, links nested in link text, and reference definitions.
    """
    prose = blank_code(text)
    found: list[tuple[int, str]] = []
    for match in INLINE_LINK_RE.finditer(prose):
        if has_open_bracket(prose, match.start()):
            found.append((match.start(), read_destination(prose, match.end())))
    for match in REFERENCE_DEF_RE.finditer(prose):
        destination = match.group(1)
        if destination.startswith("<"):
            destination = destination[1:-1]
        found.append((match.start(1), destination))
    found.sort()
    return [(prose.count("\n", 0, position) + 1, destination) for position, destination in found]


def link_problem(source: str, destination: str, tracked: set[str], folders: set[str]) -> str | None:
    """Say why `destination`, written in the tracked file `source`, does not resolve (None if it does)."""
    target = destination.strip()
    if not target or EXTERNAL_RE.match(target):
        return None
    path_part = unquote(re.split(r"[#?]", target, maxsplit=1)[0])
    if not path_part:
        return None  # an anchor on the same page
    if path_part.startswith("/"):
        joined = path_part.lstrip("/")
    else:
        joined = posixpath.join(posixpath.dirname(source), path_part)
    resolved = posixpath.normpath(joined)
    if resolved == ".." or resolved.startswith("../"):
        return "points outside the repository"
    if resolved == "." or resolved in tracked or resolved in folders:
        return None
    return "is not a tracked file or folder"


def broken_links(source: str, text: str, tracked: set[str], folders: set[str]) -> list[str]:
    problems = []
    for line, destination in extract_links(text):
        why = link_problem(source, destination, tracked, folders)
        if why:
            problems.append(f"line {line}: link to {destination!r} {why}")
    return problems


# Secret scanning helpers --------------------------------------------------------------------------

SECRET_KEY_RE = re.compile(r"token|api_?key|secret|passw(?:or)?d|private_?key", re.IGNORECASE)
PLACEHOLDER_WORDS_RE = re.compile(
    r"replace|your|change_?me|placeholder|example|dummy|sample|fake|redacted|todo|insert|paste"
    r"|here|none|null|xxx|\.\.\.|\*\*\*",
    re.IGNORECASE,
)
WRAPPED_OR_FILLER_RE = re.compile(r"<[^>]*>|\{[^}]*\}|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|[xX*.\-_#\s]+")
TOKEN_VALUE = r"(?P<value>[A-Za-z0-9_\-.]{20,}={0,2})"
# (label, pattern, whether the value must mix letters and digits to count). Real tokens do, while long
# identifiers and file names mostly do not.
SECRET_PATTERNS: list[tuple[str, re.Pattern[str], bool]] = [
    (
        "token or key assignment",
        re.compile(
            r"[A-Za-z0-9_.\-]*(?:token|api_?key|secret|passw(?:or)?d)[A-Za-z0-9_.\-]*[\"']?\s*[:=]\s*[\"']?"
            + TOKEN_VALUE,
            re.IGNORECASE,
        ),
        True,
    ),
    ("bearer token", re.compile(r"\bbearer\s+" + TOKEN_VALUE, re.IGNORECASE), True),
    ("sk style key", re.compile(r"\bsk-(?P<value>[A-Za-z0-9_\-]{20,})"), True),
    (
        "github token",
        re.compile(r"\b(?P<value>gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
        False,
    ),
    ("aws access key id", re.compile(r"\b(?P<value>AKIA[0-9A-Z]{16})\b"), False),
    ("slack token", re.compile(r"\b(?P<value>xox[abprs]-[A-Za-z0-9\-]{10,})"), False),
    (
        "json web token",
        re.compile(r"\b(?P<value>eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})"),
        False,
    ),
    ("private key block", re.compile(r"(?P<value>-----BEGIN [A-Z ]*PRIVATE KEY-----)"), False),
]


def looks_like_placeholder(value: str) -> bool:
    """True for an empty value or obvious stand in text (never true for a long random looking token)."""
    cleaned = value.strip().strip("\"'")
    if not cleaned:
        return True
    if WRAPPED_OR_FILLER_RE.fullmatch(cleaned):
        return True
    # A real token carries many digits. Placeholder text such as your_token_here_123 does not.
    digits = sum(char.isdigit() for char in cleaned)
    return digits < 8 and PLACEHOLDER_WORDS_RE.search(cleaned) is not None


def secret_hits(text: str) -> list[tuple[int, str]]:
    """Return (line number, pattern label) for every secret shaped string in `text`.

    The matched text is deliberately not part of the result, so a failure message cannot leak it.
    """
    hits: set[tuple[int, str]] = set()
    for number, line in enumerate(text.splitlines(), 1):
        for label, pattern, needs_letters_and_digits in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                value = match.group("value")
                if needs_letters_and_digits and not (
                    any(c.isdigit() for c in value) and any(c.isalpha() for c in value)
                ):
                    continue
                if not looks_like_placeholder(value):
                    hits.add((number, label))
    return sorted(hits)


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:8192]


def parse_env_assignments(text: str) -> list[tuple[int, str, str]]:
    """Return (line number, key, value) for each KEY=value line of an env file."""
    rows: list[tuple[int, str, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value.endswith(value[0]):
            value = value[1:-1]
        else:
            value = re.sub(r"\s+#.*$", "", value)
        rows.append((number, key.strip(), value))
    return rows


def is_local_env_file(path: str) -> bool:
    """A `.env` or `.env.something` file other than the documented `.env.example`."""
    name = posixpath.basename(path)
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")


# Dash helpers -------------------------------------------------------------------------------------

DASHES = {"\u2014": "em dash", "\u2013": "en dash"}


def dash_hits(text: str) -> list[tuple[int, str]]:
    """Return (line number, dash name) for each em or en dash outside code, once per line and kind."""
    prose = blank_code(text)
    hits = {
        (number, DASHES[char])
        for number, line in enumerate(prose.split("\n"), 1)
        for char in line
        if char in DASHES
    }
    return sorted(hits)


# 1. Relative markdown links ----------------------------------------------------------------------

MARKDOWN_SOURCES = [
    path
    for path in TRACKED
    if path == "README.md" or (path.startswith("docs/") and path.endswith(".md"))
]


def test_markdown_sources_were_found():
    assert "README.md" in MARKDOWN_SOURCES
    assert any(path.startswith("docs/") for path in MARKDOWN_SOURCES), "no tracked docs/**/*.md files"


@pytest.mark.parametrize("source", MARKDOWN_SOURCES)
def test_relative_links_resolve(source: str):
    problems = broken_links(source, read_tracked(source), TRACKED_SET, TRACKED_DIRS)
    assert not problems, f"{source} has broken relative links:\n" + "\n".join(problems)


# 2. Secrets --------------------------------------------------------------------------------------


ENV_TRACKED_REASON = (
    "`.env` has been tracked since commit 5b66058. Remove this marker once it is untracked "
    "(`git rm --cached .env`) and the committed token is rotated. The repo owner decides when, "
    "because untracking deletes the file on other checkouts that pull it."
)


@pytest.mark.xfail(strict=False, reason=ENV_TRACKED_REASON)
def test_env_file_is_not_tracked():
    tracked_env = [path for path in TRACKED_ALL if is_local_env_file(path)]
    assert not tracked_env, (
        f"git tracks {tracked_env}, which holds a personal token. Untrack it with `git rm --cached`, "
        "keep the local copy, and rotate any token that was committed, because it stays in git history."
    )


def test_env_example_only_holds_placeholders():
    assert ".env.example" in TRACKED_SET, ".env.example must be tracked"
    rows = parse_env_assignments(read_tracked(".env.example"))
    secret_rows = [(number, key, value) for number, key, value in rows if SECRET_KEY_RE.search(key)]
    assert any(key == "AGENTICBANK_TOKEN" for _, key, _ in secret_rows), (
        "AGENTICBANK_TOKEN is not listed"
    )
    real = [
        f".env.example line {number} ({key}) is not empty or an obvious placeholder"
        for number, key, value in secret_rows
        if not looks_like_placeholder(value)
    ]
    assert not real, "\n".join(real)


def test_no_tracked_file_holds_a_secret():
    findings: list[str] = []
    for path in TRACKED:
        if is_local_env_file(path):
            continue  # reported by test_env_file_is_not_tracked, so other files still get scanned
        data = (ROOT / path).read_bytes()
        if is_binary(data):
            continue
        text = data.decode("utf-8", errors="replace")
        findings.extend(f"{path}:{number} looks like a {label}" for number, label in secret_hits(text))
    assert not findings, "possible secrets in tracked files (values are never printed):\n" + "\n".join(
        findings
    )


# 3. Scenario JSON and conversation review headings ----------------------------------------------

SCENARIO_FILES = [path for path in TRACKED if path.startswith("scenarios/")]
REVIEW_FILES = [
    path
    for path in TRACKED
    if path.startswith("docs/conversation_reviews/") and posixpath.basename(path) != ".gitkeep"
]


def test_tracked_scenarios_and_reviews_were_found():
    assert SCENARIO_FILES, "no tracked files under scenarios/"
    assert REVIEW_FILES, "no tracked files under docs/conversation_reviews/"


@pytest.mark.parametrize("path", SCENARIO_FILES)
def test_scenario_file_is_valid_json(path: str):
    # Same decoding as `zowie.runner run`, which reads the file as strict UTF-8 and calls json.loads.
    try:
        json.loads(read_tracked(path))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        pytest.fail(f"{path} is not valid JSON: {exc}", pytrace=False)


@pytest.mark.parametrize("path", REVIEW_FILES)
def test_review_record_starts_with_a_heading(path: str):
    text = read_tracked(path, encoding="utf-8-sig")
    assert text.startswith("# "), f"{path} must start with a '# ' heading on its first line"


# 4. Em dashes and en dashes ----------------------------------------------------------------------

# Scope is README.md and the top level docs/*.md. Plain hyphens are not checked, because telling prose
# hyphens from file names, flags and ids needs judgment. When this was written no tracked file broke
# the rule, including docs/conversation_reviews/, so there is nothing to mark as an expected failure.
STYLE_FILES = [
    path
    for path in TRACKED
    if path == "README.md" or (posixpath.dirname(path) == "docs" and path.endswith(".md"))
]


def test_no_em_or_en_dash_in_docs():
    assert "README.md" in STYLE_FILES and len(STYLE_FILES) > 1, "no tracked docs to check"
    findings = []
    for path in STYLE_FILES:
        hits = dash_hits(read_tracked(path))
        if hits:
            findings.append(f"{path}: " + ", ".join(f"line {number} ({name})" for number, name in hits))
    assert not findings, f"{len(findings)} files use em or en dashes:\n" + "\n".join(findings)


# Self tests: prove the helpers above catch what they claim to catch ---------------------------------


def lines(*rows: str) -> str:
    return "\n".join(rows)


def test_blank_code_hides_code_and_keeps_line_numbers():
    text = lines(
        "[a](docs/a.md)",
        "```",
        "[hidden](nope.md)",
        "```",
        "`[inline](nope.md)` and ``double ` tick [x](y.md)`` end",
        "~~~python",
        "[tilde](nope.md)",
        "~~~",
        "````",
        "```",
        "[longer](nope.md)",
        "```",
        "````",
        "[b](docs/b.md)",
    )
    out = blank_code(text)
    assert out.count("\n") == text.count("\n")
    for hidden in ("hidden", "inline", "double", "tilde", "longer"):
        assert hidden not in out
    assert "docs/a.md" in out and "docs/b.md" in out
    assert "nope" not in out


def test_blank_code_treats_an_unclosed_fence_as_running_to_the_end():
    out = blank_code(lines("[a](docs/a.md)", "```", "[b](nope.md)", "[c](nope.md)"))
    assert "docs/a.md" in out and "nope" not in out


def test_blank_code_leaves_stray_backticks_alone():
    out = blank_code(lines("one ` stray", "", "[a](docs/a.md) two ` stray"))
    assert "docs/a.md" in out


def test_extract_links_reads_every_link_shape_outside_code():
    text = lines(
        '[one](docs/one.md) and [two](<docs/with space.md> "title") and [three](docs/x_(1).md#frag)',
        "![img](resources/pic.png)",
        "[![badge](img/b.png)](docs/outer.md)",
        "[ref]: docs/ref.md",
        "[^1]: a footnote, not a link",
        "`[code](skip.md)`",
        "",
        "text with ](stray) closing bracket",
        "[escaped](docs/a\\_b.md)",
    )
    assert extract_links(text) == [
        (1, "docs/one.md"),
        (1, "docs/with space.md"),
        (1, "docs/x_(1).md#frag"),
        (2, "resources/pic.png"),
        (3, "img/b.png"),
        (3, "docs/outer.md"),
        (4, "docs/ref.md"),
        (9, "docs/a_b.md"),
    ]


SAMPLE_TRACKED = {
    "README.md",
    "docs/a.md",
    "docs/sub/b.md",
    "docs/My File.pdf",
    "resources/e2e/README.md",
}
SAMPLE_DIRS = parent_dirs(SAMPLE_TRACKED)


@pytest.mark.parametrize(
    "destination",
    [
        "a.md",
        "sub/b.md",
        "sub/",
        "sub",
        "../README.md",
        "../resources/e2e/",
        "#anchor",
        "a.md#frag",
        "a.md?plain=1",
        "My%20File.pdf",
        "/docs/a.md",
        "https://example.com/missing",
        "http://example.com",
        "mailto:someone@example.com",
        "",
    ],
)
def test_link_problem_accepts_resolvable_and_external_links(destination: str):
    assert link_problem("docs/x.md", destination, SAMPLE_TRACKED, SAMPLE_DIRS) is None


@pytest.mark.parametrize(
    "destination",
    [
        "missing.md",
        "A.md",
        "sub/missing.md",
        "../../outside.md",
        "../missing/",
        "docs\\a.md",
        "/nope.md",
    ],
)
def test_link_problem_flags_broken_links(destination: str):
    assert link_problem("docs/x.md", destination, SAMPLE_TRACKED, SAMPLE_DIRS) is not None


def test_broken_links_names_the_line_and_the_destination():
    text = lines("fine [a](a.md)", "", "broken [b](gone.md) here", "`[c](also_gone.md)`")
    problems = broken_links("docs/x.md", text, SAMPLE_TRACKED, SAMPLE_DIRS)
    assert problems == ["line 3: link to 'gone.md' is not a tracked file or folder"]


def test_secret_scanner_flags_secret_shapes_without_returning_them():
    # Fixtures are assembled at runtime and the variables avoid names like token or secret, so this
    # file never trips the scan it tests (test_this_file_would_pass_its_own_secret_scan checks that).
    body = "q7w2e9r4t1y6u3i8o5p0" * 2
    key = "AGENTICBANK" + "_TOKEN"
    samples = {
        f"{key}={body}": "token or key assignment",
        f'api_key = "{body}"': "token or key assignment",
        f"Authorization: Bearer {body}": "bearer token",
        f"use sk-{body} here": "sk style key",
        "ghp_" + "Ab3" * 12: "github token",
        "AKIA" + "Q7W2E9R4T1Y6U3I8": "aws access key id",
        "-----BEGIN " + "RSA PRIVATE KEY-----": "private key block",
    }
    for line, label in samples.items():
        hits = secret_hits("first line\n" + line)
        assert hits == [(2, label)], f"{label} was not flagged exactly once"
        assert body not in str(hits)


def test_secret_scanner_ignores_placeholders_references_and_plain_code():
    key = "AGENTICBANK" + "_TOKEN"
    harmless = [
        f"{key}=",
        f"{key}=replace_with_your_token_1234",
        f"{key}=<your token>",
        f"{key}=${key}_FROM_SHELL",
        "ANTHROPIC_API_KEY=your_api_key_goes_here",
        "Authorization: Bearer <team token>",
        "Authorization: Bearer your_token_goes_here_42",
        'headers={"Authorization": f"Bearer {self.token}"}',
        f'token = os.environ["{key}"]',
        "max_tokens=600",
        "the bearer authentication scheme is described elsewhere",
        "path to the key file: scenarios/probe_a2.json",
        "task-and-disk-sk-names are fine",
    ]
    for line in harmless:
        assert secret_hits(line) == [], f"flagged a harmless line: {line}"


def test_this_file_would_pass_its_own_secret_scan():
    assert secret_hits(Path(__file__).read_text(encoding="utf-8")) == []


def test_looks_like_placeholder_tells_stand_ins_from_tokens():
    for value in (
        "",
        "  ",
        "<token>",
        "{token}",
        "$TOKEN",
        "xxxxxxxx",
        "...",
        "replace_me",
        "your_key_here_1",
    ):
        assert looks_like_placeholder(value), value
    real_looking = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6"
    assert not looks_like_placeholder(real_looking)
    assert not looks_like_placeholder("replace" + real_looking), "many digits means it is not a stand in"
    assert not looks_like_placeholder("abc")


def test_parse_env_assignments_handles_comments_quotes_and_export():
    text = lines(
        "# comment", "", "A=1", 'B="two words"', "export C='3'", "D=4 # note", "E=", "not a pair"
    )
    assert parse_env_assignments(text) == [
        (3, "A", "1"),
        (4, "B", "two words"),
        (5, "C", "3"),
        (6, "D", "4"),
        (7, "E", ""),
    ]


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".env", True),
        ("sub/.env", True),
        (".env.local", True),
        (".env.example", False),
        ("docs/env.md", False),
        (".gitignore", False),
    ],
)
def test_is_local_env_file(path: str, expected: bool):
    assert is_local_env_file(path) is expected


def test_dash_hits_counts_prose_only_and_ignores_plain_hyphens():
    text = lines(
        "a \u2014 b",
        "```",
        "\u2013 inside a fence",
        "```",
        "`\u2014` inline code",
        "plain-hyphen and a \u2013 b and c \u2013 d",
        "a - b",
    )
    assert dash_hits(text) == [(1, "em dash"), (6, "en dash")]
