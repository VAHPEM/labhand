"""CLAUDE.md stays a compact entry point (token budget, 2026-11-23).

Every Claude Code session loads CLAUDE.md on every turn, so its size is paid per turn. The
detail lives in docs/*.md files CLAUDE.md names. These tests check:

  * CLAUDE.md (without beacon's worker-rules block, which beacon appends during a run and
    removes at finish) is at most 10 KB;
  * every repo path CLAUDE.md names in backticks exists (moving text must not leave a dangling
    pointer);
  * every MCP tool the server publishes is documented in docs/TOOLS.md as a call `name(` (so
    moving text cannot silently drop a tool), and docs/TOOLS.md points to the split-out docs.
"""
import asyncio
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIMIT = 10 * 1024
BEACON_BLOCK = re.compile(r"<!-- beacon:worker-rules:begin -->.*?<!-- beacon:worker-rules:end -->\n?",
                          re.S)
# a backticked token that looks like a repo path: starts with a top-level repo dir, or is a
# root-level file name with a doc / code / config extension
_TOP = ("labhand/", "docs/", "tests/", "skills/", "scripts/", ".claude/")
_PATHLIKE = re.compile(r"`([^`\s]+)`")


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
    (`skills/<name>/SKILL.md`) must match at least one existing path."""
    if "<" in tok:
        return any(ROOT.glob(re.sub(r"<[^>]*>", "*", tok)))
    if (ROOT / tok).exists():
        return True
    if "/" not in tok:
        return any((ROOT / d / tok).exists() for d in ("labhand", "docs"))
    return False


def test_claude_md_size_limit():
    size = len(_claude_md().encode("utf-8"))
    assert size <= LIMIT, f"CLAUDE.md is {size} bytes without the beacon block (limit {LIMIT})"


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


def test_claude_md_names_split_docs():
    text = _claude_md()
    for doc in ("docs/TOOLS.md", "docs/LINUX-UI.md", "docs/UTM.md", "docs/DESIGN.md",
                "docs/MAC-HOST.md", "docs/LAB-ISOLATION.md", "docs/LAB-FINGERPRINTS.md"):
        assert f"`{doc}`" in text or doc.split("/")[1] in text, doc
        assert (ROOT / doc).is_file(), doc


def _mcp_tools():
    mcp_server = pytest.importorskip("labhand.mcp_server")
    return sorted(t.name for t in asyncio.run(mcp_server.mcp.list_tools()))


def test_claude_md_every_mcp_tool_in_tools_doc():
    docs = {p: p.read_text(encoding="utf-8")
            for p in (ROOT / "docs" / "TOOLS.md", ROOT / "docs" / "LINUX-UI.md",
                      ROOT / "docs" / "UTM.md")}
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
    for doc in ("docs/LINUX-UI.md", "docs/UTM.md", "docs/MAC-HOST.md"):
        assert doc in tools_md


def test_claude_md_every_mcp_tool_in_claude_md():
    text = _claude_md()
    missing = [t for t in _mcp_tools() if t not in text
               and not (t.startswith("linux_ui_") and "linux_ui_start/tree/click/type/screenshot/stop" in text)]
    assert not missing, f"CLAUDE.md tool groups leave out: {missing}"


def test_claude_md_keeps_token_rules_and_invariants():
    text = _claude_md()
    for needle in ("## Token rules", "rg -n", "-k <keyword>", "tail -n 20", "Subagents",
                   "one third", "## Design invariants", "No interpretation", "tree-killing",
                   "WMI", "session 1", "spills", "per call", "pooled SSH", "ok=False",
                   "network isolation", "never commit", "skills/sync.py"):
        assert needle in text, needle
