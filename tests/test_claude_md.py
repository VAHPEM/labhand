"""CLAUDE.md holds only what every session needs; area rules load by path.

Every Claude Code session sends CLAUDE.md with every turn, so its size is paid per turn. A rule
for one area lives in .claude/rules/<area>.md, which loads only when a file matching its `paths:`
is touched; long text lives in docs/. These tests check:

  * CLAUDE.md (without beacon's worker-rules block, which beacon appends during a run and
    removes at finish) is at most 3,800 characters;
  * every area rule file has `paths:`, and every pattern matches a file of the repository;
  * every repo path CLAUDE.md or an area rule names in backticks exists;
  * the rules moved out of CLAUDE.md are still in it or in their area rule;
  * every MCP tool the server publishes is documented in docs/TOOLS.md as a call `name(` (so
    moving text cannot silently drop a tool), and docs/TOOLS.md points to the split-out docs.
"""
import asyncio
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIMIT = 3800
RULES = sorted((ROOT / ".claude" / "rules").glob("*.md"))
BEACON_BLOCK = re.compile(r"<!-- beacon:worker-rules:begin -->.*?<!-- beacon:worker-rules:end -->\n?",
                          re.S)
# a backticked token that looks like a repo path: starts with a top-level repo dir, or is a
# root-level file name with a doc / code / config extension
_TOP = ("labhand/", "docs/", "tests/", "skills/", "scripts/", ".claude/", "macos/", "beacon/")
_PATHLIKE = re.compile(r"`([^`\s]+)`")
# git-ignored files a page may name although a clean checkout does not have them; exact names only
_LOCAL_FILES = frozenset({".claude/settings.local.json"})


def _claude_md():
    return BEACON_BLOCK.sub("", (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))


def _named_paths(text):
    out = []
    for tok in _PATHLIKE.findall(text):
        tok = tok.rstrip(".,;:")
        if tok.startswith(_TOP):
            out.append(tok)
        elif "/" not in tok and re.fullmatch(r"\.?[\w.-]+\.(md|py|toml|example)", tok):
            out.append(tok)
    return out


def _resolve(tok):
    """A token names a path that exists: as written from the repo root, or (a bare file name
    in a sentence about one package dir) under labhand/ or docs/. A `<placeholder>` part
    (`skills/<name>/SKILL.md`) must match at least one existing path. A file of _LOCAL_FILES
    counts as existing, so the answer is the same in a clean checkout."""
    if tok in _LOCAL_FILES:
        return True
    if "<" in tok:
        return any(ROOT.glob(re.sub(r"<[^>]*>", "*", tok)))
    if (ROOT / tok).exists():
        return True
    if "/" not in tok:
        return any((ROOT / d / tok).exists() for d in ("labhand", "docs"))
    return False


def test_claude_md_size_limit():
    size = len(_claude_md())
    assert size <= LIMIT, f"CLAUDE.md is {size} characters without the beacon block (limit {LIMIT})"


def test_claude_md_strips_beacon_block():
    sample = "a\n<!-- beacon:worker-rules:begin -->\n" + "x" * 20000 + \
             "\n<!-- beacon:worker-rules:end -->\nb\n"
    assert BEACON_BLOCK.sub("", sample) == "a\nb\n"


def test_claude_md_paths_exist():
    text = _claude_md()
    paths = _named_paths(text)
    assert "docs/TOOLS.md" in paths  # the scanner sees the main pointer
    missing = sorted({p for p in paths if not _resolve(p)})
    assert not missing, f"CLAUDE.md names paths that do not exist: {missing}"


def test_claude_md_path_scanner_catches_missing():
    paths = _named_paths("see `docs/NOPE.md` and `labhand/shell.py`, `run_cmd` and `samples`")
    assert paths == ["docs/NOPE.md", "labhand/shell.py"]
    assert not _resolve("docs/NOPE.md") and _resolve("labhand/shell.py")
    assert _resolve("skills/<name>/SKILL.md") and not _resolve("skills/<name>/NOPE.md")


def test_local_files_resolve_without_being_there(tmp_path, monkeypatch):
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert not [p for p in _LOCAL_FILES if p not in ignored]
    monkeypatch.setitem(globals(), "ROOT", tmp_path)             # an empty checkout
    assert all(_resolve(p) for p in _LOCAL_FILES)
    assert not _resolve(".claude/settings.invented.json") and not _resolve(".claude/NOPE.md")


def test_claude_md_names_split_docs():
    text = _claude_md()
    for doc in ("docs/TOOLS.md", "docs/LINUX-UI.md", "docs/LIBVIRT.md", "docs/DESIGN.md",
                "macos/README.md", "docs/LAB-ISOLATION.md", "docs/LAB-FINGERPRINTS.md"):
        assert f"`{doc}`" in text or doc.split("/")[1] in text, doc
        assert (ROOT / doc).is_file(), doc


def test_macos_readme_names_every_macos_doc_and_only_real_paths():
    text = (ROOT / "macos" / "README.md").read_text(encoding="utf-8")
    docs = sorted((ROOT / "macos" / "docs").glob("*.md"))
    assert {"MAC-HOST.md", "UTM.md"} <= {d.name for d in docs}
    assert not [d.name for d in docs if f"`macos/docs/{d.name}`" not in text]
    for page in [ROOT / "macos" / "README.md", *docs, *(ROOT / "macos" / "skills").glob("*/SKILL.md")]:
        missing = [p for p in _named_paths(page.read_text(encoding="utf-8")) if "/" in p and not _resolve(p)
                   and not p.startswith("docs/content/")]            # a path in Cua Driver's own repository
        assert not missing, f"{page.name} names paths that do not exist: {missing}"


def _mcp_tools():
    mcp_server = pytest.importorskip("labhand.mcp_server")
    return sorted(t.name for t in asyncio.run(mcp_server.mcp.list_tools()))


def test_claude_md_every_mcp_tool_in_tools_doc():
    docs = {p: p.read_text(encoding="utf-8")
            for p in (ROOT / "docs" / "TOOLS.md", ROOT / "docs" / "LINUX-UI.md")}
    tools_md = docs[ROOT / "docs" / "TOOLS.md"]
    full = "\n".join(docs.values())
    tools = _mcp_tools()
    assert len(tools) >= 30
    # every tool is named in docs/TOOLS.md and has its full signature row `name(` in TOOLS.md or
    # in the doc TOOLS.md points to for its group
    not_named = [t for t in tools if not re.search(rf"`{t}\b", tools_md)]
    no_row = [t for t in tools if f"`{t}(" not in full]
    assert not not_named, f"MCP tools not named in docs/TOOLS.md: {not_named}"
    assert not no_row, f"MCP tools without a `name(...)` row in docs/TOOLS.md and its docs: {no_row}"
    for doc in ("docs/LINUX-UI.md", "docs/LIBVIRT.md", "macos/README.md"):
        assert doc in tools_md


def _rule_paths(text):
    """The `paths:` list in the front matter of an area rule, one quoted glob per line. Blank and comment
    lines are allowed; any other line before the next key is an error, so no pattern is skipped."""
    front = re.match(r"---\n(.*?\n)---\n", text, re.S)
    block = re.search(r"^paths:[ \t]*(?:#.*)?\n((?:(?:[ \t#-].*)?\n)*)", front.group(1), re.M) if front else None
    patterns = []
    for line in block.group(1).splitlines() if block else []:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.fullmatch(r"\s*- +(\S.*?)(?:\s+#.*)?\s*", line)
        assert item, f'write each path as `  - "..."`: {line!r}'
        patterns.append(item.group(1))
    return patterns


def _glob_re(quoted):
    """`**/` = any directories (or none), `*` = within one name. Other glob syntax is refused."""
    assert re.fullmatch(r'"[^"\[\]{}?!]+"', quoted), f'write the pattern as "...", with * and ** only: {quoted}'
    special = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    parts = re.split(r"(\*\*/|\*\*|\*)", quoted[1:-1])
    return re.compile("".join(special.get(p, re.escape(p)) for p in parts))


def _repo_files():
    """Tracked files plus new ones that are not ignored: an ignored file is absent in a fresh clone."""
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [f for f in out.split("\0") if f and (ROOT / f).is_file()]


def _unmatched(patterns, files):
    return [p for p in patterns if not any(_glob_re(p).fullmatch(f) for f in files)]


def test_area_rules_every_pattern_matches_a_file():
    files = _repo_files()
    assert RULES
    for rule in RULES:
        patterns = _rule_paths(rule.read_text(encoding="utf-8"))
        assert patterns, f"{rule.name}: no `paths:` list, so it would load into every session"
        dead = _unmatched(patterns, files)
        assert not dead, f"{rule.name}: these patterns match no file: {dead}"


def test_area_rules_pattern_check_catches_a_dead_pattern():
    files = ["labhand/shell.py", "tests/beacon/e2e/mock_api.py"]
    assert _unmatched(['"labhand/*.py"', '"labhand/**/*.py"', '"tests/**/*.py"'], files) == []
    dead = ['"labhand/gone.py"', '"tests/*.py"', '"shell.py"']
    assert _unmatched(dead, files) == dead
    with pytest.raises(AssertionError):
        _unmatched(["labhand/*.py"], files)  # not quoted
    assert _rule_paths("# no front matter\n") == [] == _rule_paths("---\nname: x\n---\n")
    assert _rule_paths('---\npaths:\n  - "a/*"\n  - "b"\n---\ntext\n') == ['"a/*"', '"b"']


def test_area_rules_pattern_after_a_blank_or_comment_line_is_checked():
    for between in ("\n", "  \n", "  # a group\n", "# a group\n", "\n  # a group\n\n"):
        text = f'---\npaths:\n  - "a/*"\n{between}  - "gone/*"\nname: x\n---\ntext\n'
        assert _rule_paths(text) == ['"a/*"', '"gone/*"'], repr(between)
        assert _unmatched(_rule_paths(text), ["a/b"]) == ['"gone/*"']
    # other indentation, a comment after the pattern or after the key
    assert _rule_paths('---\npaths:  # why\n- "a"\n    - "b"  # why\n---\n') == ['"a"', '"b"']
    with pytest.raises(AssertionError):
        _rule_paths('---\npaths:\n  - "a"\n  "b"\n---\n')  # not a list item


def test_area_rules_named_paths_exist():
    for rule in RULES:
        named = _named_paths(rule.read_text(encoding="utf-8"))
        missing = sorted({p for p in named if not _resolve(p)})
        assert not missing, f"{rule.name} names paths that do not exist: {missing}"


def test_area_rules_and_claude_md_keep_every_rule():
    kept = {
        "CLAUDE.md": ("No interpretation", "ok=False", "network isolation", "Never commit", "docs/LESSONS.md",
                      "-k <keyword>", "rg -n", "tail -n 20", "150,000 tokens"),
        "library": ("public_tool", "process tree", "spills", "per call", "pooled SSH", "`match`",
                    "never a literal `_lh_`", "mkfs"),
        "config": ("LABHAND_HOSTS", "LABHAND_WORKDIR", "LABHAND_SCRATCH_PREFIX", "KALI_*"),
        "mcp-server": ("_tool", "io.mast/channel", "io.mast/consequential", "All four hints"),
        "windows": ("WMI", "session 1", "labhand._windows_common.<name>", "arm64"),
        "linux": ("linux_ghidra", "_GHIDRA_HEADLESS", "summary=True"),
        "vm": ("utmctl", "virsh", "docs/LAB-ISOLATION.md"),
        "mac-host": ("labhand-mac", "schemas"),
        "skills": ("skills/sync.py", "never edit"),
    }
    texts = {r.stem: r.read_text(encoding="utf-8") for r in RULES} | {"CLAUDE.md": _claude_md()}
    lost = [(place, n) for place, needles in kept.items() for n in needles if n not in texts.get(place, "")]
    assert not lost, f"rules no longer where they belong: {lost}"
