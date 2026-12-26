"""Docs and messages name only labhand tools that exist (survey 2026-11-17, finding A16).

A Brain reading CLAUDE.md, the README, a skill, a doc or a tool's own error message will try to
call the tool it names. These tests scan

  * CLAUDE.md, .claude/rules/*.md, README.md, skills/**/SKILL.md, docs/ and macos/ (*.md): every backticked call `name(...)`,
    every `mcp__labhand__<tool>`, every `<module>.<name>` of a labhand module, every fully
    qualified `labhand.<module>.<name>`, every name of an import line `from labhand[.<module>]
    import a, b`, and every tool-shaped bare name must resolve to an MCP tool of the server or
    an attribute of the package.

    Tool-shaped bare name (review F1, 2026-11-22): a snake_case word with at least one
    underscore whose first word is the first word of a real labhand MCP tool (today run_, read_,
    upload_, download_, win_, linux_, vm_, job_; derived from the server's tool list, so a new
    tool family is covered by itself). It counts backticked or not ("page it with `read_file`",
    "upload_file it first"), but not inside a longer token (`remote.win_run_bounded` is checked
    as a module attribute, `...-win_arm64.whl`, `_lh_ui_<session>` are file names). Why the
    first-word rule and not "any backticked snake_case name": the docs backtick ~60 snake_case
    names that are not labhand tools (Cua Driver tools `get_window_state`/`set_value`, beacon's
    tools, parameter names `max_minutes`/`script_args`, error codes); none of them starts with a
    labhand tool's first word except Cua's `run_steps`, which is allow-listed below;
  * the user-facing strings of labhand/**/*.py (string literals that are not docstrings): none
    may name one of the tools A16 found that never existed in labhand (`extract`, `triage`,
    `author_and_run`, `pdf_pages`, `pe_overview`, `peek`). On main windows.py said
    "(triage/extract do this)", "extract(...) it (WIM/zip/7z) first" and
    "triage uploads artifacts there".
"""
import ast
import asyncio
import importlib
import pathlib
import re

import pytest

import labhand

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODULES = ("shell", "windows", "linux", "linux_ui", "jobs", "utm", "remote", "hosts",
           "images", "safety", "output")

DOC_FILES = ([ROOT / "CLAUDE.md", ROOT / "README.md"]
             + sorted((ROOT / ".claude" / "rules").glob("*.md"))
             + sorted((ROOT / "skills").glob("**/SKILL.md"))
             + sorted((ROOT / "docs").glob("**/*.md"))
             + sorted((ROOT / "macos").glob("**/*.md")))

# names that look like calls / module attributes in the docs but are not labhand's
NOT_LABHAND = {
    # Frida JS and the linux_gdb helpers a script calls
    "send", "log", "rd", "wr", "u64", "u32", "f64", "reg", "cstr", "at", "hook", "starti",
    "cont", "run",
    # C / Java / Python in examples
    "malloc", "println", "print",
    # beacon's tools (the worker rules pasted into CLAUDE.md)
    "ledger_view", "problem_note", "add_node", "start_node", "attach_evidence", "set_status",
    "propose_done", "claim_near_done", "ask", "mark_waiting", "vm_check", "propose_problem",
    # Cua Driver's batch tool behind labhand-mac (`mcp__labhand-mac__run_steps`)
    "run_steps",
    # Volatility 3 plugin names passed to linux_vol (`windows.malfind`, `linux.pslist`)
    "windows.malfind", "windows.pslist", "windows.pstree", "windows.cmdline",
    "windows.netscan", "windows.dlllist", "windows.info", "linux.pslist", "linux.bash",
    "linux.pstree",
}
A16_PHANTOMS = ("extract", "triage", "author_and_run", "pdf_pages", "pe_overview", "peek")


def _mcp_tools():
    mcp_server = pytest.importorskip("labhand.mcp_server")
    return {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}


def _package_names():
    names = set()
    for m in MODULES:
        mod = importlib.import_module("labhand." + m)
        names |= {n for n in vars(mod) if not n.startswith("_")}
    return names | {n for n in vars(labhand) if not n.startswith("_")}


def _resolves_attr(mod, attr):
    """True if `labhand.<mod>` (or labhand itself) has `attr`: a name, or a module of a package, which is
    an attribute only once something imported it. mod may be dotted (`macos.utmctl`)."""
    full = "labhand" if mod == "labhand" else "labhand." + mod
    if hasattr(importlib.import_module(full), attr):
        return True
    try:
        importlib.import_module(f"{full}.{attr}")
        return True
    except ImportError:
        return False


def _tool_prefixes():
    """First words of the MCP tool names: the shape of a labhand tool name."""
    return sorted({t.split("_", 1)[0] for t in _mcp_tools() if "_" in t})


def doc_tool_refs(text, prefixes=None):
    """(kind, name, line) for every tool reference in a markdown text."""
    if prefixes is None:
        prefixes = _tool_prefixes()
    refs = []
    mods = "|".join(("labhand",) + MODULES)
    shaped = re.compile(r"(?<![\w.$/\-])((?:" + "|".join(map(re.escape, prefixes))
                        + r")_[a-z0-9]+(?:_[a-z0-9]+)*)(?![\w<]|\.\w)")
    for i, line in enumerate(text.splitlines(), 1):
        for m in re.finditer(r"mcp__labhand__(\w+)", line):
            refs.append(("mcp", m.group(1), i))
        for m in re.finditer(rf"(?<![\w.])({mods})\.([A-Za-z_]\w*)\b(?!\.)", line):
            if m.group(2) not in ("py", "md"):
                refs.append(("attr", m.group(1) + "." + m.group(2), i))
        # labhand.<module>.<name>, labhand.<package>.<module>.<name> (the pattern above skips them)
        for m in re.finditer(r"(?<![\w.])labhand((?:\.[A-Za-z_]\w*){2,})\b(?!\.\w)", line):
            if m.group(1).rsplit(".", 1)[1] not in ("py", "md"):
                refs.append(("qual", "labhand" + m.group(1), i))
        # from labhand[.<module>[.<module>]] import a, b as c
        m = re.search(r"\bfrom\s+labhand(?:\.([\w.]+))?\s+import\s+\(?([\w\s,]+)", line)
        if m:
            for part in m.group(2).split(","):
                words = part.split()
                if words:
                    refs.append(("import", (m.group(1) or "labhand", words[0]), i))
        for code in re.findall(r"`([^`]+)`", line):
            for m in re.finditer(r"(?<![\w.$])([a-z_][a-z0-9_]*)\(", code):
                refs.append(("call", m.group(1), i))
        for m in shaped.finditer(line):
            refs.append(("call", m.group(1), i))
    seen, out = set(), []
    for r in refs:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def missing_in_docs(text, tools, package):
    bad = []
    for kind, name, line in doc_tool_refs(text):
        if name in NOT_LABHAND:
            continue
        if kind == "mcp":
            ok = name in tools
        elif kind == "attr":
            ok = _resolves_attr(*name.split(".", 1))
        elif kind == "qual":
            mod, attr = name.split(".", 1)[1].rsplit(".", 1)
            try:
                ok = _resolves_attr(mod, attr)
            except ImportError:
                ok = False
        elif kind == "import":
            mod, name = name
            try:
                ok = _resolves_attr(mod, name)
            except ImportError:
                ok = False
        else:
            ok = name in tools or name in package
        if not ok:
            bad.append(f"{line}: {name}")
    return bad


def phantom_messages(source):
    """A16 phantom tool names in a module's non-docstring string literals."""
    tree = ast.parse(source)
    docs = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)):
            docs.add(id(body[0].value))
    pat = re.compile(r"\b(" + "|".join(A16_PHANTOMS) + r")\b")
    hits = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in docs):
            hits += [f"{node.lineno}: {m.group(0)}" for m in pat.finditer(node.value)]
    return hits


@pytest.mark.parametrize("path", DOC_FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_docs_tools_exist_in_docs(path):
    bad = missing_in_docs(path.read_text(encoding="utf-8"), _mcp_tools(), _package_names())
    assert not bad, f"{path.relative_to(ROOT)} names tools that do not exist: {bad}"


@pytest.mark.parametrize("path", sorted((ROOT / "labhand").glob("**/*.py")),
                         ids=lambda p: str(p.relative_to(ROOT / "labhand")))
def test_docs_tools_exist_in_messages(path):
    hits = phantom_messages(path.read_text(encoding="utf-8"))
    assert not hits, f"{path.name}: message names a tool labhand does not have: {hits}"


def test_docs_tools_exist_scanner_catches_phantoms():
    """The scanners themselves: a made-up tool is reported, real ones are not."""
    tools, package = _mcp_tools(), _package_names()
    text = ("call `extract(path)` then `windows.win_frida(...)`, `shell.peek`, "
            "`mcp__labhand__triage`, `win_dump`, and `run_cmd(\"x\")` / `linux_ui_tree`")
    bad = missing_in_docs(text, tools, package)
    assert sorted(b.split(": ")[1] for b in bad) == ["extract", "shell.peek", "triage", "win_dump"]
    src = ('"""a docstring may say triage"""\n'
           'def f():\n    return "Put it under samples/ (triage/extract do this) first."\n')
    assert phantom_messages(src) == ["3: triage", "3: extract"]


def test_docs_tools_exist_skill_copies_match():
    """skills/ is the single source; .claude/skills/ is its synced copy."""
    for src in sorted((ROOT / "skills").glob("**/SKILL.md")):
        copy = ROOT / ".claude" / "skills" / src.relative_to(ROOT / "skills")
        assert copy.read_text(encoding="utf-8") == src.read_text(encoding="utf-8"), copy


# review F1 (2026-11-22): the three doc forms the first scanner let through


def _bad(text):
    return sorted(b.split(": ", 1)[1] for b in missing_in_docs(text, _mcp_tools(),
                                                              _package_names()))


def test_docs_scanner_forms_backticked_bare_name():
    assert _bad("page it with `read_pages` (an underscore tool-like name)") == ["read_pages"]
    assert _bad("upload_filez it first, then `run_scripts`") == ["run_scripts", "upload_filez"]
    # real tools, and snake_case names that are not labhand tool-shaped, are not reported
    assert _bad("page it with `read_file`; upload_file it first; `max_minutes`, "
                "`get_window_state`, `run_steps`, `remote.win_run_bounded`, "
                "`frida-17-cp37-abi3-win_arm64.whl`, `samples/_lh_ui_<session>/`") == []


def test_docs_scanner_forms_fully_qualified():
    assert _bad("call labhand.shell.peekz on the host") == ["labhand.shell.peekz"]
    assert _bad("`labhand.nosuchmod.run_cmd`") == ["labhand.nosuchmod.run_cmd"]
    assert _bad("labhand.shell.run_cmd, labhand.jobs.job_poll, "
                "`labhand._result.public_tool`, labhand.utm.vm_stop., "
                "`labhand/shell.py`, see labhand.windows.py") == []


def test_docs_scanner_forms_subpackage():
    """labhand.macos: its modules resolve whether or not something imported them, phantoms do not."""
    assert _bad("`labhand.macos._utm_launchd`, labhand.macos.utmctl.utmctl_path, "
                "labhand.macos._utm_launchd.py") == []
    assert _bad("from labhand.macos.utmctl import utmctl_path") == []
    assert _bad("labhand.macos.nosuch and labhand.macos.utmctl.peekz") == [
        "labhand.macos.nosuch", "labhand.macos.utmctl.peekz"]
    assert _bad("from labhand.macos import nosuch") == ["nosuch"]
    assert _bad("from labhand.macos.utmctl import peekz") == ["peekz"]


def test_docs_scanner_forms_import_line():
    assert _bad("from labhand.shell import peekz2") == ["peekz2"]
    assert _bad("from labhand import shell, nosuchmod") == ["nosuchmod"]
    assert _bad("from labhand.shell import run_cmd, read_file as rf") == []
    assert _bad("from labhand import shell, windows, linux, jobs") == []


def test_docs_scanner_forms_demo_text():
    """The review's demo text, verbatim: all four phantoms reported."""
    text = ("Phantom A (control, backticked call): `triagez(path)`.\n"
            "Phantom B (backticked bare name, the form CLAUDE.md uses for \"page it with "
            "`read_file`\"): page it with `read_pages` (an underscore tool-like name).\n"
            "Phantom C (fully qualified): call labhand.shell.peekz on the host.\n"
            "Phantom D (import line): from labhand.shell import peekz2\n")
    assert _bad(text) == ["labhand.shell.peekz", "peekz2", "read_pages", "triagez"]
