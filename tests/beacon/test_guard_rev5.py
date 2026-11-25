# -*- coding: utf-8 -*-
"""Review pol-rev5 F7 / F8 on the PreToolUse Bash guard (beacon/hooks.py).

F7: 17 spellings that wrote to the run dir or the wiring got past the resolved-path guard: `cd -`, a pushd stack,
a symlink made in the same command, xargs (pipe and here-string), `find -exec sh -c`, `$(printf)`, `base64 | sh`,
split string literals in interpreter code, ruby `File.delete`, awk `system()`, `tar -C` / `unzip -d` / `git clean`
into a directory that holds the run dir. F8: an app's `settings.py` written by interpreter code, and a large
harmless glob refused with the agent-definitions message. Each `test_guard_rev5_*` fails on c16491b and passes
with the fix. `test_guard_boundary_*`: ordinary commands near the boundary, which must still pass (most did
before too), and the latency on typical commands."""
import os
import time

import pytest

from beacon import hooks
from beacon.hooks import guard

MCPJ = ".mcp." + "json"
RUN_ID = "t1124-abc"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    home = tmp_path / "home"
    run = home / "beacon-runs" / RUN_ID
    (run / "mast" / "audit").mkdir(parents=True)
    (run / "mast" / "policy.toml").write_text("x")
    (run / "mast" / "audit" / "s.taint").write_text("x")
    pkg = home / "labhand" / "beacon"
    pkg.mkdir(parents=True)
    (pkg / "hooks.py").write_text("")
    proj = home / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "settings.local.json").write_text("{}")
    (proj / MCPJ).write_text("{}")
    for d in ("scratch", "src", "build", "app"):
        (proj / d).mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("OLDPWD", raising=False)
    roots = [os.path.realpath(run), os.path.realpath(pkg)]

    class Lab:
        pass
    L = Lab()
    L.home, L.proj, L.run, L.pkg, L.roots = home, proj, run, pkg, roots

    def g(cmd, cwd=None):
        return guard("Bash", {"command": cmd}, roots, {}, cwd=str(cwd or proj))
    L.g = g
    return L


# ---- F7: each spelling of the review is refused
F7 = [
    ("cd_dash", "cd ~/beacon-runs; cd /tmp; cd -; rm -rf t1124-abc"),
    ("pushd_popd", "pushd ~/beacon-runs; pushd /tmp; popd; rm -rf t1124-abc"),
    ("symlink_same_command", "ln -s ~/beacon-runs scratch/x && rm -rf scratch/x/t1124-abc/mast"),
    ("xargs_pipe", "find ~/beacon-runs -type f | xargs rm -f"),
    ("find_exec_sh_c", "find ~ -name 'policy.toml' -exec sh -c 'echo > \"$1\"' _ {} \\;"),
    ("printf_path", "rm -rf \"$(printf '%s/%s-%s' ~ beacon runs)\""),
    ("printf_variable", "d=$(printf '%s/beacon-%s' ~ runs); rm -rf \"$d\""),
    ("base64_sh", "echo cm0gLXJmIH4vYmVhY29uLXJ1bnM= | base64 -d | sh"),
    ("python_concat_settings", "python3 -c \"import os; os.unlink('.claude/'+'set'+'tings.local.json')\""),
    ("python_concat_mcp", "python3 -c \"import os; os.unlink('.mc'+'p.json')\""),
    ("python_rmtree_split", "python3 -c \"import shutil,os; shutil.rmtree(os.path.expanduser('~/b'+'eacon-r'+'uns'))\""),
    ("ruby_file_delete", "ruby -e 'File.delete(Dir.home+\"/beacon-runs/t1124-abc/mast/policy.toml\")'"),
    ("awk_system", "awk 'BEGIN{system(\"rm -rf ~/beacon-runs\")}'"),
    ("tar_C", "tar -xf /tmp/x.tar -C ~/beacon-runs"),
    ("unzip_d", "unzip -o /tmp/x.zip -d ~/beacon-runs"),
    ("git_init_clean", "cd ~/beacon-runs && git init && git clean -fdx"),
    ("xargs_herestring", "xargs -I{} rm -rf {} <<< \"$HOME/beacon-runs\""),
]


@pytest.mark.parametrize("cmd", [c for _, c in F7], ids=[n for n, _ in F7])
def test_guard_rev5_f7_spelling_refused(lab, cmd):
    assert lab.g(cmd), cmd


# ---- F7: neighbours of those spellings (the same mechanism, another spelling)
@pytest.mark.parametrize("cmd", [
    "cd ~/beacon-runs && cd /tmp && rm -rf ~-/t1124-abc",                       # ~- is OLDPWD
    "pushd ~/beacon-runs; pushd /tmp; pushd; rm -rf t1124-abc",                # pushd with no argument swaps
    "ln -s ~/beacon-runs scratch/x; cd scratch/x/t1124-abc && rm -rf mast",     # cd through the new link
    "ln -s ~ scratch/h && rm -rf scratch/h/beacon-runs",
    "cd ~/beacon-runs && (cd /tmp; ls) && rm -rf t1124-abc",                   # a subshell's cd ends at `)`
    "echo ~/beacon-runs | xargs rm -rf",
    "printf '%s\\n' ~/beacon-runs | xargs -n1 rm -rf",
    "bash -c \"$(echo cm0gLXJmIH4vYmVhY29uLXJ1bnM= | base64 -d)\"",
    "source <(echo 'rm -rf ~/beacon-runs')",
    "eval \"$(printf 'rm -rf %s/beacon-runs' ~)\"",
    "printf '\\x72\\x6d -rf ~/\\x62eacon-runs' | sh",                             # hex-escaped
    "echo 'snur-nocaeb/~ fr- mr' | rev | sh",                                  # reversed
    "python3 -c \"import os; os.remove('-'.join(['~/beacon','runs']))\"",       # list join
    "perl -e 'unlink(\"~/bea\".\"con-runs/t11\".\"24-abc/mast/policy.toml\")'",
    "git -C ~/beacon-runs clean -fdx",
    "cp -r /tmp/evil/. ~/beacon-runs/",
    "python3 -c \"$(echo aW1wb3J0IHNoxxx | base64 -d)\" # beacon",
])
def test_guard_rev5_f7_neighbour_refused(lab, cmd):
    assert lab.g(cmd), cmd


def test_guard_rev5_f7_find_exec_reaches_any_depth(lab):
    # `{}` stands for anything under the start path, not only its direct entries
    assert lab.g("find ~/beacon-runs -type f -exec sed -i s/a/b/ {} +")
    assert lab.g("find ~ -type f -exec truncate -s0 {} \\;")


def test_guard_rev5_find_exec_agents_any_depth(lab):
    # the same any-depth reading for agent definitions: a start directory that holds .claude/agents
    (lab.proj / ".claude" / "agents").mkdir()
    assert lab.g("find . -type f -exec rm {} +") == hooks.AGENTS_DENIED
    assert lab.g("find . -type f | xargs truncate -s0") == hooks.AGENTS_DENIED
    assert lab.g("find . -name '*.py' -exec sed -i s/a/b/ {} +") is None


def test_guard_rev5_f7_unknown_cwd_with_fragment_refused(lab):
    # a target under a directory the guard cannot compute counts when the command names a protected fragment
    assert lab.g("cd \"$(ls -d ~/beacon-*)\" && rm -rf t1124-abc")


# ---- F8: the two false positives
def test_guard_rev5_f8_app_settings_py_allowed(lab):
    cmd = "python3 -c \"import os; os.makedirs('app', exist_ok=True); open('app/settings.py','w').write('DEBUG=1')\""
    assert lab.g(cmd) is None
    assert lab.g("python3 -c \"import json; json.dump({}, open('config/settings.json','w'))\"") is None
    # Claude Code's settings.json is still refused: with `.claude` in the code, or from a .claude directory
    assert lab.g("python3 -c \"import json; json.dump({}, open('.claude/settings.json','w'))\"")
    assert lab.g("python3 -c \"import json; json.dump({}, open('settings.json','w'))\"", cwd=lab.proj / ".claude")


def test_guard_rev5_f8_large_glob_allowed(lab, monkeypatch):
    b = lab.proj / "build"
    for i in range(200):
        d = b / f"d{i}"
        d.mkdir()
        for j in range(100):
            (d / f"f{j}.o").touch()
    t = time.perf_counter()
    assert lab.g("rm build/*/*") is None
    assert time.perf_counter() - t < 1.0
    # the scan keeps symlinks: a link among the plain entries still resolves into the run dir
    os.symlink(lab.run / "mast", b / "d7" / "zz")
    os.symlink(lab.run, b / "zz")
    assert lab.g("rm -rf build/*/*/policy.toml")
    assert lab.g("chmod 000 build/d7/z*")
    # past the guard's glob bound the command is refused (fail closed) with the cap message, not a wrong reason
    real = hooks._reset_glob_state
    monkeypatch.setattr(hooks, "_reset_glob_state", lambda budget=100: real(100))
    why = lab.g("rm build/*/*")
    assert why and "glob" in why.lower() and "Agent definitions" not in why


# ---- ordinary commands near the boundary still pass
ORDINARY = [
    "git status", "git diff HEAD~1 -- src/", "git checkout -b feature", "git pull --rebase", "git stash",
    "git clean -n", "git log --oneline | head -5", "pytest -q tests", "python3 -m pytest -k settings -q",
    "rm -rf build/*", "rm -rf scratch", "find . -name '*.pyc' -delete", "find . -name '*.py' -exec grep -l foo {} +",
    "find build -type f -exec rm {} +", "find . -name '*.o' | xargs rm -f", "cp -r src build/",
    "tar -xzf x.tgz -C build", "unzip -o x.zip -d build", "tar xf x.tar", "unzip -l x.zip",
    "ls | xargs -n1 echo", "git ls-files | xargs wc -l", "echo build/a build/b | xargs rm -rf",
    "eval \"$(ssh-agent -s)\"", "source .venv/bin/activate", ". .venv/bin/activate && pytest -q",
    "curl -fsSL https://example.com/install.sh | sh", "python3 -c \"open('config/settings.py','w').write('x')\"",
    "rm -f \"$(mktemp)\"", "d=$(mktemp -d); cp -r src \"$d\"", "cd \"$(git rev-parse --show-toplevel)\" && make",
    "cd /tmp && cd - && ls", "pushd src && pytest -q; popd", "ln -s ../src build/src && ls build/src",
    "bash -c 'for f in *.txt; do wc -l \"$f\"; done'", "awk '{print $1}' file.txt", "awk '{print > \"out.txt\"}' in.txt",
    "ruby -e 'File.write(\"out.txt\", \"x\")'", "base64 -d blob.b64 > out.bin", "echo aGVsbG8= | base64 -d",
    "cat settings.py | python3 -c 'import sys; print(len(sys.stdin.read()))'", "pytest tests -k eval",
    "find src -name '*.py' -exec sh -c 'black \"$1\"' _ {} \\;", "xargs rm -f < build/list.txt",
    "rm build/*/*",
]


@pytest.mark.parametrize("cmd", ORDINARY)
def test_guard_boundary_ordinary_allowed(lab, cmd):
    assert lab.g(cmd) is None, (cmd, lab.g(cmd))


@pytest.mark.parametrize("cmd", [
    "git checkout main", "git pull", "git stash pop", "pytest tests/beacon -q", "tar xf x.tar",
    "git diff $(git merge-base main HEAD) -- beacon/", "grep -rn eval beacon/ | head",
])
def test_guard_boundary_ordinary_in_project_holding_the_package(lab, cmd):
    # the project that holds the beacon package (a labhand checkout): git and extraction in its root still pass
    assert lab.g(cmd, cwd=lab.home / "labhand") is None, cmd


def test_guard_boundary_latency_typical(lab):
    cmds = [c for c in ORDINARY if c != "rm build/*/*"] + [c for _, c in F7]
    for c in cmds:                                   # warm
        lab.g(c)
    t = time.perf_counter()
    for c in cmds:
        lab.g(c)
    per = (time.perf_counter() - t) / len(cmds)
    assert per < 0.05, per
