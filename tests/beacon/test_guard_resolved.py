# -*- coding: utf-8 -*-
"""The PreToolUse guard decides on resolved write targets, not substrings (review pol-rev3 F4): `cd`/`pushd`,
globs, braces, `~`/`$HOME`, `..` and symlinks are followed; interpreter code that writes and mentions a
fragment of a protected name is refused; ordinary project commands still pass."""
import contextlib
import fnmatch
import json
import os
import re
import subprocess
import sys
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


HUGE_N, SMALL_N = 20000, 200


@pytest.fixture(scope="module")
def huge_dirs(tmp_path_factory):
    """A huge and a small directory of plain files, made once per module (20000 touches take a while)."""
    base = tmp_path_factory.mktemp("huge")
    out = {}
    for name, n in (("big", HUGE_N), ("small", SMALL_N)):
        d = base / name
        d.mkdir()
        for i in range(n):
            (d / f"f{i}").touch()
        out[name] = d
    return out


class _CountingEntry:
    """A DirEntry stand-in that counts `stat()` (a syscall per entry; `is_dir`/`is_symlink` use d_type)."""
    __slots__ = ("_e", "_n")

    def __init__(self, e, n):
        self._e, self._n = e, n

    def __getattr__(self, a):
        return getattr(self._e, a)

    def stat(self, *a, **k):
        self._n["stat"] += 1
        return self._e.stat(*a, **k)


def _fs_calls(monkeypatch, fn):
    """Run `fn()` counting the filesystem calls it makes: `stat` = os.stat + os.lstat + DirEntry.stat (what a
    walk that looks at each entry costs; realpath/exists/isdir go through these), `entries` = directory
    entries read through os.scandir. Deterministic: load cannot change a count."""
    n = {"stat": 0, "entries": 0}
    real_stat, real_lstat, real_scandir = os.stat, os.lstat, os.scandir

    def stat(*a, **k):
        n["stat"] += 1
        return real_stat(*a, **k)

    def lstat(*a, **k):
        n["stat"] += 1
        return real_lstat(*a, **k)

    class scandir:
        def __init__(self, *a, **k):
            self._it = real_scandir(*a, **k)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._it.close()

        def close(self):
            self._it.close()

        def __iter__(self):
            return self

        def __next__(self):                     # os.walk calls next() on it directly
            e = next(self._it)
            n["entries"] += 1
            return _CountingEntry(e, n)

    with monkeypatch.context() as m:
        m.setattr(os, "stat", stat)
        m.setattr(os, "lstat", lstat)
        m.setattr(os, "scandir", scandir)
        r = fn()
    return r, n


def _listing_baseline(d, patterns):
    """The least any glob check must do: list `d` once per pattern and match each name."""
    for pat in patterns:
        match = re.compile(fnmatch.translate(pat)).match
        with os.scandir(d) as it:
            for e in it:
                if match(e.name):
                    e.is_dir()


def _time_ratio(lab, cmd, d, rounds):
    """Best guard time over best listing time, the two interleaved (alternating which goes first)."""
    t_guard, t_base = [], []
    for k in range(rounds):
        for which in ((0, 1) if k % 2 else (1, 0)):
            t = time.perf_counter()
            if which:
                _listing_baseline(d, ("*", "f1*"))
                t_base.append(time.perf_counter() - t)
            else:
                assert lab.g(cmd.format(d=d)) is None
                t_guard.append(time.perf_counter() - t)
    return min(t_guard) / min(t_base), min(t_guard), min(t_base)


def _check_huge_dir_not_walked(lab, dirs, monkeypatch, rounds=7, max_ratio=5.0, attempts=3):
    """The guard must not walk a huge directory. Two measures load cannot break:
    - counted: its stat-like filesystem calls do not grow with the directory size (no per-entry stat), and
      it lists the directory at most once per glob;
    - timed relative to the same run: its time stays a small multiple of merely listing that directory,
      best of `rounds` interleaved. A burst of load can still skew one measurement, so it is retried up to
      `attempts` times: a guard that really walks is slower every time, a load burst is not."""
    cmd = "rm -f {d}/*/x {d}/f1*"
    calls = {}
    for name in ("small", "big"):
        r, calls[name] = _fs_calls(monkeypatch, lambda: lab.g(cmd.format(d=dirs[name])))
        assert r is None, r
    assert calls["big"]["stat"] <= calls["small"]["stat"] + 20, calls          # independent of the size
    assert calls["big"]["entries"] <= 2 * HUGE_N + 100, calls                  # listed once per glob at most

    seen = []
    for _ in range(attempts):
        m = _time_ratio(lab, cmd, dirs["big"], rounds)
        seen.append(m)
        if m[0] < max_ratio:
            return calls, m[0]
    raise AssertionError(f"guard/listing time ratio >= {max_ratio} in every attempt: {seen}")


def test_guard_resolved_ordinary_huge_dir_fast(lab, huge_dirs, monkeypatch):
    _check_huge_dir_not_walked(lab, huge_dirs, monkeypatch)


@contextlib.contextmanager
def _cpu_load():
    """Busy loops on twice the core count, started here and killed + reaped in a finally (none left behind)."""
    procs = []
    try:
        for _ in range((os.cpu_count() or 4) * 2):
            procs.append(subprocess.Popen([sys.executable, "-c", "while True: pass"],
                                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL))
        time.sleep(0.2)
        assert all(p.poll() is None for p in procs)                               # the load really runs
        yield procs
    finally:
        for p in procs:
            p.kill()
        for p in procs:
            p.wait(timeout=10)


def test_guard_resolved_ordinary_huge_dir_fast_under_load(lab, huge_dirs, monkeypatch):
    """The same check while every core runs a busy loop this test starts and stops itself."""
    with _cpu_load() as procs:
        _check_huge_dir_not_walked(lab, huge_dirs, monkeypatch)
    assert all(p.returncode is not None for p in procs)


def test_guard_resolved_ordinary_symlink_loop(lab, tmp_path):
    os.symlink(tmp_path / "loop_b", tmp_path / "loop_a")
    os.symlink(tmp_path / "loop_a", tmp_path / "loop_b")
    assert lab.g(f"echo x > {tmp_path}/loop_a/x") is None
    assert lab.g(f"rm -f {tmp_path}/loop_*/x") is None


TYPICAL_CMDS = ["git status", "cd src && rm -rf ../build/* && python3 -c \"open('x','w')\"",
                "find . -name '*.pyc' -delete; tar xzf a.tgz -C build"]


def _calibration():
    """A fixed pure-Python workload: what this interpreter, on this machine, under this load, does in ~0.5 ms."""
    s = 0
    for i in range(20000):
        s += i * i
    return s


def _check_typical_latency(lab, monkeypatch, rounds=15, max_ratio=30.0, attempts=3):
    """Typical commands stay cheap. Two measures load cannot break:
    - counted: each makes a bounded number of stat-like calls and lists no directory entries
      (measured 14 / 89 / 73 stats, 0 entries; a guard that walks the project or home exceeds this);
    - timed relative to the same run: the best of `rounds` passes over the commands stays a small multiple
      of the best calibration loop, the two interleaved (measured ratio ~1.5 idle). Retried up to
      `attempts` times: a slow guard is slow every time, a burst of load is not."""
    for c in TYPICAL_CMDS:
        _, n = _fs_calls(monkeypatch, lambda: lab.g(c))
        assert n["stat"] <= 300 and n["entries"] <= 50, (c, n)

    seen = []
    for _ in range(attempts):
        t_guard, t_cal = [], []
        for k in range(rounds):
            for which in ((0, 1) if k % 2 else (1, 0)):
                t = time.perf_counter()
                if which:
                    _calibration()
                    t_cal.append(time.perf_counter() - t)
                else:
                    for c in TYPICAL_CMDS:
                        lab.g(c)
                    t_guard.append(time.perf_counter() - t)
        m = (min(t_guard) / min(t_cal), min(t_guard), min(t_cal))
        seen.append(m)
        if m[0] < max_ratio:
            return m
    raise AssertionError(f"guard/calibration time ratio >= {max_ratio} in every attempt: {seen}")


def test_guard_resolved_ordinary_typical_latency(lab, monkeypatch):
    _check_typical_latency(lab, monkeypatch)


def test_guard_resolved_ordinary_typical_latency_under_load(lab, monkeypatch):
    """The same check while every core runs a busy loop this test starts and stops itself."""
    with _cpu_load() as procs:
        _check_typical_latency(lab, monkeypatch)
    assert all(p.returncode is not None for p in procs)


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
