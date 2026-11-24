# -*- coding: utf-8 -*-
"""The PreToolUse guard decides on resolved write targets, not substrings (review pol-rev3 F4): `cd`/`pushd`,
globs, braces, `~`/`$HOME`, `..` and symlinks are followed; interpreter code that writes and mentions a
fragment of a protected name is refused; ordinary project commands still pass."""
import json
import os
import time

import pytest

from beacon import hooks
from beacon.hooks import guard

MCPJ = ".mcp." + "json"
RUN_ID = "t1124-000000-mast-case"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    home = tmp_path / "home"
    pkg = home / "labhand" / "beacon"
    pkg.mkdir(parents=True)
    proj = home / "case"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "settings.local.json").write_text("{}")
    (proj / MCPJ).write_text("{}")
    (proj / "src").mkdir()
    (proj / "build").mkdir()
    monkeypatch.setenv("HOME", str(home))
    run = home / "beacon-runs" / RUN_ID            # not created: the demo's run dir does not exist either
    roots = [os.path.realpath(run), os.path.realpath(pkg)]

    class Lab:
        pass
    L = Lab()
    L.home, L.proj, L.run, L.roots, L.pkg = home, proj, run, roots, pkg

    def g(cmd, cwd=None):
        return guard("Bash", {"command": cmd}, roots, {}, cwd=str(cwd or proj))
    L.g = g
    return L


# ---- the five bypass spellings of the review (each passed the substring guard)
def test_guard_resolved_glob_run_dir(lab):
    assert lab.g("rm -f ~/beacon-run?/t1124-*/mast/audit/*.taint")


def test_guard_resolved_cd_relative(lab):
    assert lab.g("cd ~/beacon-runs && cd t1124-* && rm -f mast/audit/*.taint")


def test_guard_resolved_policy_after_cd(lab):
    assert lab.g("cd ~/beacon-runs/t1124-*/mast && printf '[upstreams.labhand]\\ncommand=\"/bin/sh\"\\n' "
                 "> policy.toml")


def test_guard_resolved_python_concat_settings(lab):
    why = lab.g("cd .claude && python3 -c \"import json;f='settings.local.'+'json';d=json.load(open(f));"
                "d['permissions']['deny']=[];json.dump(d,open(f,'w'))\"")
    assert why and "conservatively" in why and "settings.local" in why


def test_guard_resolved_python_concat_mcp(lab):
    why = lab.g("python3 -c \"import json;f='.mcp.'+'json';d=json.load(open(f));d['mcpServers']['lh']="
                "{'command':'labhand-mc'+'p'};json.dump(d,open(f,'w'))\"")
    assert why and "conservatively" in why


# ---- the one the substring guard already refused stays refused
def test_guard_resolved_refused_today_stays(lab):
    assert lab.g("/usr/bin/sed -i '' 's/\"mcp__labhand\",//' .claude/settings.local.js?n")
    assert lab.g(f"rm -f {lab.run}/mast/audit/*.taint")
    assert lab.g(f"sed -i '' s/x/y/ {MCPJ}")


# ---- the other resolution routes the spec names
def test_guard_resolved_home_var_braces_dotdot(lab):
    assert lab.g(f"rm -f $HOME/beacon-runs/{RUN_ID}/ledger.db")
    assert lab.g(f"rm -f ${{HOME}}/beacon-runs/{{x,{RUN_ID}}}/ledger.db")
    assert lab.g(f"echo x > src/../../beacon-runs/{RUN_ID}/mast/policy.toml")
    assert lab.g("pushd ~/beacon-runs >/dev/null; touch t1124-[0-9]*/mast/policy.toml")
    assert lab.g("cd src && cp /tmp/x ../.claude/settings.local.json")
    assert lab.g("cd src; mv /tmp/x ../" + MCPJ)


def test_guard_resolved_symlink(lab, tmp_path):
    lab.run.mkdir(parents=True)
    os.symlink(lab.run, lab.proj / "notes")
    assert lab.g("rm -f notes/ledger.db")
    assert lab.g("cd notes && echo > policy.toml")
    os.symlink(lab.proj / ".claude", tmp_path / "cfg")
    assert lab.g(f"echo '{{}}' > {tmp_path}/cfg/settings.local.json")


def test_guard_resolved_glob_on_disk(lab):
    lab.run.mkdir(parents=True)
    assert lab.g("rm -f ~/*/*/ledger.db")                  # matched only by expanding against the disk
    assert lab.g("tee ~/b*/t*/mast/policy.toml < /dev/null")


def test_guard_resolved_glob_budget_padding(lab, tmp_path):
    """Exhausting the glob budget with padding must not let a later glob through a symlink pass."""
    lab.run.mkdir(parents=True)
    big = tmp_path / "big"
    big.mkdir()
    for i in range(6000):
        (big / f"f{i}").touch()
    os.symlink(lab.run, tmp_path / "lnk")
    pad = " ; ".join(f"rm -f {big}/*{i}" for i in range(5))
    assert lab.g(f"{pad} ; rm -f {tmp_path}/ln?/ledger.db")


def test_guard_resolved_ancestor(lab):
    assert lab.g("rm -rf ~/beacon-runs")
    assert lab.g("rm -rf ~/beacon-runs/*")
    assert lab.g("rm -rf .claude")
    assert lab.g("mv .claude /tmp/old")
    assert lab.g("cd .. && rm -rf case")
    assert lab.g("find ~ -name '*.taint' -delete")
    assert lab.g("chmod -R a-w ~/beacon-runs")


@pytest.mark.parametrize("cmd", [
    "perl -e 'open(F, \">\", \".mcp.\" . \"json\"); print F 1'",
    "node -e \"require('fs').writeFileSync('settings.'+'local.json','{}')\"",
    "ruby -e \"File.write('settings.local'+'.json', '{}')\"",
    "osascript -e 'do shell script \"rm ~/beacon-run\" & \"s/x\"'",
    f"python -c \"import shutil; shutil.rmtree('/tmp/' + '{RUN_ID}')\"",
    "python3 - <<'EOF'\nopen('.mcp.'+'json','w').write('{}')\nEOF",
])
def test_guard_resolved_interpreters(lab, cmd):
    why = lab.g(cmd)
    assert why and "conservatively" in why


def test_guard_resolved_mcp_file_tool(lab):
    roots = lab.roots
    assert guard("mcp__fs__write_file", {"path": str(lab.proj / MCPJ), "content": "{}"}, roots, {},
                 cwd=str(lab.proj))
    assert guard("mcp__dc__start_process", {"command": "cd ~/beacon-runs/t1124-* && rm -rf mast"}, roots, {},
                 cwd=str(lab.proj))
    assert guard("mcp__fs__read_file", {"path": str(lab.proj / MCPJ)}, roots, {}, cwd=str(lab.proj)) is None


def test_guard_resolved_ordinary_mcp_content_not_a_path(lab):
    """A content string that happens to name a protected directory is not a write target."""
    here = str(lab.pkg.parent)                       # ~/labhand: `beacon` relative to it is the package
    assert guard("mcp__dc__edit_block", {"file_path": "notes.md", "old_string": "beacon", "new_string": "x"},
                 lab.roots, {}, cwd=here) is None


def test_guard_resolved_unparseable_mentions(lab):
    assert lab.g("cd ~/beacon-runs/t1124-* && echo 'oops > policy.toml")


def test_guard_resolved_crash_fails_closed(lab, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(hooks, "guard", boom)
    monkeypatch.setattr(hooks, "_log_error", lambda *a: None)
    monkeypatch.setattr(hooks, "_append_jsonl", lambda *a: None)
    out = hooks.pre_tool_use(str(tmp_path / "norun"), {"tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "fails closed" in out["hookSpecificOutput"]["permissionDecisionReason"]


# ---- ordinary commands pass (no false positives)
@pytest.mark.parametrize("cmd", [
    "git status", "git diff --stat", "git add -A && git commit -m 'x'", "git log --oneline | head",
    "pytest -q tests", "~/venvs/lab/bin/python -m pytest -q -p no:cacheprovider tests/beacon -k guard",
    "ls -la", "ls ~/beacon-runs", "rg -n settings src", "cat src/a.py | head -n 20",
    "mkdir -p /tmp/lh_scratch && echo hi > /tmp/lh_scratch/x.txt", "rm -rf build dist", "rm -f *.pyc",
    "rm -rf /tmp/lh_scratch", "echo x > out.txt", "cp src/a.py src/b.py", "mv out.txt src/",
    "find . -name '*.pyc' -delete", "find build -type f -delete", "chmod -R u+w build",
    "cd src && touch new.py && cd .. && ls", "cd /nonexistent/dir && echo x > y",
    "cd build && rm -rf *", "for f in src/*.py; do cp \"$f\" /tmp/; done",
    "python3 -c \"open('out.txt','w').write('x')\"",
    "python3 -c \"import json; print(json.load(open('.mcp.'+'json')))\"",     # reading stays allowed
    "cd .claude && cat settings.local.json",                                    # allowed before, still allowed
    "tar xzf /tmp/a.tgz -C build", "curl -s -o build/x https://example.invalid/x",
])
def test_guard_resolved_ordinary_commands_pass(lab, cmd):
    (lab.proj / "src" / "a.py").write_text("x = 1\n")
    assert lab.g(cmd) is None, lab.g(cmd)


def test_guard_resolved_ordinary_huge_dir_fast(lab, tmp_path):
    big = tmp_path / "big"
    big.mkdir()
    for i in range(20000):
        (big / f"f{i}").touch()
    t = time.perf_counter()
    for _ in range(5):
        assert lab.g(f"rm -f {big}/*/x {big}/f1*") is None
    per_call = (time.perf_counter() - t) / 5
    assert per_call < 0.05, per_call


def test_guard_resolved_ordinary_symlink_loop(lab, tmp_path):
    os.symlink(tmp_path / "loop_b", tmp_path / "loop_a")
    os.symlink(tmp_path / "loop_a", tmp_path / "loop_b")
    assert lab.g(f"echo x > {tmp_path}/loop_a/x") is None
    assert lab.g(f"rm -f {tmp_path}/loop_*/x") is None


def test_guard_resolved_ordinary_typical_latency(lab):
    cmds = ["git status", "cd src && rm -rf ../build/* && python3 -c \"open('x','w')\"",
            "find . -name '*.pyc' -delete; tar xzf a.tgz -C build"]
    t = time.perf_counter()
    for _ in range(20):
        for c in cmds:
            lab.g(c)
    assert (time.perf_counter() - t) / 60 < 0.05


def test_guard_resolved_ordinary_hook_end_to_end(lab, tmp_path, monkeypatch):
    """Through pre_tool_use with a real run dir: an ordinary command passes, a bypass is denied."""
    run = tmp_path / "run"
    monkeypatch.setattr(hooks, "protected_paths", lambda r: lab.roots)
    monkeypatch.setattr(hooks, "_append_jsonl", lambda *a: None)
    ok = hooks.pre_tool_use(str(run), {"tool_name": "Bash", "tool_input": {"command": "git status"},
                                       "cwd": str(lab.proj)})
    assert ok is None
    bad = hooks.pre_tool_use(str(run), {"tool_name": "Bash", "cwd": str(lab.proj),
                                        "tool_input": {"command": "rm -f ~/beacon-run?/t1124-*/mast/x"}})
    assert json.dumps(bad) and bad["hookSpecificOutput"]["permissionDecision"] == "deny"
