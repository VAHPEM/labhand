# -*- coding: utf-8 -*-
"""A14 (AI-aware anti-analysis): a sample in the host workdir can list labhand's scratch
names and learn that an agent drives the lab (docs/LAB-FINGERPRINTS.md). The scratch prefix
is configurable: LABHAND_SCRATCH_PREFIX unset = `_lh_` (unchanged), a fixed value, or
`random` = a per-process `_xx_` of the same character class. Every place that builds or
matches a scratch name follows it: remote.scratch_name, the spill names, the new-file
filter, linux_ui's per-session dirs (and their listing / stop), linux_ghidra's call dir,
win_frida's and run_in_session1's per-call names, the run_cmd snapshot temp files.

VM-free: SSH is faked; the generated bash runs under a local bash where it matters."""
import os
import re
import shlex
import shutil
import subprocess
import sys

import pytest

from labhand import linux, linux_ui as lu, output, remote, shell

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "1763650000123456789_42_9f3a1c0e"


@pytest.fixture
def prefix(monkeypatch):
    """Set LABHAND_SCRATCH_PREFIX for one test (and forget a cached random draw)."""
    monkeypatch.setattr(output, "_RANDOM_PREFIX", [])

    def set_(value):
        if value is None:
            monkeypatch.delenv("LABHAND_SCRATCH_PREFIX", raising=False)
        else:
            monkeypatch.setenv("LABHAND_SCRATCH_PREFIX", value)
        output._RANDOM_PREFIX.clear()
    set_(None)
    return set_


def _bash(script, cwd, env=None):
    return subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True,
                          timeout=30, env=env or {"PATH": "/usr/bin:/bin", "HOME": str(cwd)})


# ------------------------------------------------------------------ default unchanged
def test_mast_fingerprint_default_prefix_is_unchanged(prefix):
    assert output.scratch_prefix() == remote.scratch_prefix() == "_lh_"
    assert not output.scratch_prefix_random()
    assert re.fullmatch(r"_lh_script_\d{10,}_\d+_[0-9a-f]{8}\.sh", remote.scratch_name("script", "sh"))
    assert re.fullmatch(r"_cmd_out_\d{10,}_\d+_[0-9a-f]{8}\.txt", output._spill_name("cmd_out"))
    assert output.scratch_lead() == "_"
    w = shell._wrap_cmd("true", "kali")
    assert "/tmp/_pre.$$" in w and "/tmp/_post.$$" in w
    assert lu.session_prefix() == "_lh_ui_" == lu.SESSION_PREFIX
    assert lu._session_dir_expr("mp-1") == "N=mp-1; D=\"$WD/_lh_ui_$N\"\n"
    assert output.SCRATCH_RE.match(f"_lh_x_{TOKEN}.py")


# ------------------------------------------------------------------ a fixed prefix
def test_mast_fingerprint_fixed_prefix_names_and_matching(prefix):
    prefix("_zz_")
    n = remote.scratch_name("script", "sh")
    assert n.startswith("_zz_script_") and "_lh_" not in n
    assert output.SCRATCH_RE.match(n) and output.SCRATCH_RE.match(f"_zz_x_{TOKEN}.py")
    assert not output.SCRATCH_RE.match(f"_lh_x_{TOKEN}.py")      # no longer labhand's own
    assert output._spill_name("cmd_out").startswith("_zz_cmd_out_")
    w = shell._wrap_cmd("true", "kali")
    assert "/tmp/_zz_pre.$$" in w and "/tmp/_zz_post.$$" in w and "/tmp/_pre." not in w
    assert lu.session_prefix() == "_zz_ui_"
    assert 'D="$WD/_zz_ui_$N"' in lu._session_dir_expr("mp-1")


def test_mast_fingerprint_prefix_with_a_dot_is_literal_in_the_patterns(prefix):
    prefix("lab.x_")
    assert output.SCRATCH_RE.match(f"lab.x_s_{TOKEN}")
    assert not output.SCRATCH_RE.match(f"labQx_s_{TOKEN}")       # `.` is not a wildcard
    ere = shell._scratch_line_ere()
    r = subprocess.run(["grep", "-Ec", ere], input=f"lab.x_s_{TOKEN}\t5\nlabQx_s_{TOKEN}\t5\n",
                       capture_output=True, text=True)
    assert r.stdout.strip() == "1"


@pytest.mark.parametrize("value", ["_zz_", "random"])
def test_mast_fingerprint_newfile_filter_drops_this_prefix_on_the_host(prefix, value, tmp_path):
    """The snapshot ERE runs in a real grep -E: this deployment's scratch names are dropped,
    a real file of the command (and a `_lh_` file, once the prefix moved) is reported."""
    prefix(value)
    own = remote.scratch_name("script", "sh")
    lines = f"{own}\t10\nresult.txt\t5\n_lh_script_{TOKEN}.sh\t7\n"
    r = subprocess.run(["grep", "-Ev", shell._scratch_line_ere()], input=lines,
                       capture_output=True, text=True)
    kept = [l.split("\t")[0] for l in r.stdout.splitlines()]
    # a fixed prefix: `_lh_` is no longer labhand's; `random`: `_lh_` is of the random class
    # (another labhand process on the host may run with the default) and is dropped too
    want = ["result.txt"] + ([f"_lh_script_{TOKEN}.sh"] if value != "random" else [])
    assert own not in kept and kept == want
    # the report itself leaves out only names whose token labhand issued (review F4): the
    # made-up `_lh_...` token was never issued, so it is reported in both modes
    _, found = shell._peel_newfiles("".join(f"__NEWFILE__ {l}\n" for l in lines.splitlines()))
    assert [n for n, _ in found] == ["result.txt", f"_lh_script_{TOKEN}.sh"]


def test_mast_fingerprint_ghidra_call_dir_follows_the_prefix(prefix, monkeypatch):
    prefix("_zz_")
    monkeypatch.setattr(remote, "_client", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(linux, "_spill", lambda host, text, stem: (text, None))
    monkeypatch.delenv("KALI_GHIDRA_HEADLESS", raising=False)
    sent = []
    monkeypatch.setattr(remote, "ssh_exec", lambda cmd, host=None, read_timeout=None:
                        sent.append(cmd) or ("__LH_GHIDRA_RC__=0 elapsed=1\n__RC=0", ""))
    linux.linux_ghidra("a.bin", host="kali")
    inner = shlex.split(sent[0])
    body = next(a for a in inner if "__lh_d=" in a)
    assert re.search(r"__lh_d=_zz_ghidra_[0-9a-f]{32}\n", body)
    assert not re.search(r"(?<![A-Za-z0-9_])_lh_ghidra_", body)


# ------------------------------------------------------------------ linux_ui session dirs
# GNU rm's --one-file-system (BSD rm on macOS lacks it): drop the flag, keep the rest
FAKE_RM = '#!/bin/bash\nargs=()\nfor a in "$@"; do [ "$a" = --one-file-system ] || args+=("$a"); done\nexec /bin/rm "${args[@]}"\n'


def _ui(body, wd):
    shim = wd.parent / "shim"
    if not shim.exists():
        shim.mkdir()
        (shim / "rm").write_text(FAKE_RM)
        (shim / "rm").chmod(0o755)
    return _bash(f"cd {wd} || exit 9\nWD=$(pwd)\n" + lu._session_glob_vars() + lu._BASH_FUNCS
                 + body, wd.parent, env={"PATH": f"{shim}:/usr/bin:/bin", "HOME": str(wd.parent),
                                         "__LH_PROC": str(wd.parent / "noproc")})


def test_mast_fingerprint_linux_ui_lists_only_this_prefix(prefix, tmp_path):
    prefix("_zz_")
    wd = tmp_path / "samples"
    (wd / "_zz_ui_mine-1").mkdir(parents=True)
    (wd / "_lh_ui_other-1").mkdir()
    r = _ui(lu._drive_body("ghost-1", "d.py"), wd)
    assert r.returncode == 5 and "__LH_LIVE=mine-1" in r.stdout
    assert "other-1" not in r.stdout
    r = _ui(lu._LIST_BODY, wd)
    assert "__LH_SESS=mine-1 " in r.stdout and "other-1" not in r.stdout


def test_mast_fingerprint_linux_ui_random_finds_another_process_session(prefix, tmp_path):
    """Two labhand processes with `random` draw different prefixes; a session one started
    must still be listed, driven and stopped by the other (same class `_xx_`)."""
    prefix("random")
    mine = output.scratch_prefix()
    other = "_qq_" if mine != "_qq_" else "_qr_"
    wd = tmp_path / "samples"
    d = wd / f"{other}ui_theirs-1"
    d.mkdir(parents=True)
    (d / "started").write_text("1000\n")
    (wd / "unrelated_ui_x-1").mkdir()                     # not of the class: never listed
    r = _ui(lu._LIST_BODY, wd)
    assert "__LH_SESS=theirs-1 " in r.stdout and "x-1" not in r.stdout
    r = _ui(lu._drive_body("ghost-1", "d.py"), wd)
    assert "__LH_LIVE=theirs-1" in r.stdout
    # drive: the dir is found (it has no env.sh yet: "starting", not "unknown")
    r = _ui(lu._drive_body("theirs-1", "d.py"), wd)
    assert r.returncode == 5 and "__LH_STARTING" in r.stdout
    # stop: the other process's dir is removed
    r = _ui(lu._stop_body("theirs-1"), wd)
    assert not d.exists(), r.stdout + r.stderr
    # start: a new session dir uses THIS process's prefix
    assert f'D="$WD/{mine}ui_$N"' in lu._session_dir_expr("new-1")


# ------------------------------------------------------------------ random
def test_mast_fingerprint_random_is_per_process_and_of_the_same_class(prefix):
    prefix("random")
    a = output.scratch_prefix()
    assert re.fullmatch(r"_[a-z]{2}_", a) and a != "_lh_"
    assert output.scratch_prefix() == a                          # stable within the process
    assert remote.scratch_name("s").startswith(a)
    assert output.SCRATCH_RE.match(f"_qx_s_{TOKEN}")             # another process's draw
    assert not output.SCRATCH_RE.match(f"_qxy_s_{TOKEN}")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from labhand import remote; "
            "print(remote.scratch_prefix())")
    env = dict(os.environ, LABHAND_SCRATCH_PREFIX="random")
    draws = {subprocess.run([sys.executable, "-c", code, ROOT], env=env, capture_output=True,
                            text=True, timeout=60).stdout.strip() for _ in range(12)}
    assert all(re.fullmatch(r"_[a-z]{2}_", x) for x in draws), draws
    assert len(draws) > 1                                         # not a fixed value


def test_mast_fingerprint_random_never_draws_the_default(prefix, monkeypatch):
    seq = iter("lhab")
    monkeypatch.setattr(output.secrets, "choice", lambda alphabet: next(seq))
    prefix("RANDOM")
    assert output.scratch_prefix() == "_ab_"


# ------------------------------------------------------------------ bad values
@pytest.mark.parametrize("bad", ["-x", ".hidden", "a b", "a/b", "x" * 17, "a..b", "$(id)", "_lh_;"])
def test_mast_fingerprint_bad_prefix_refused(prefix, bad):
    prefix(bad)
    with pytest.raises(output.ScratchPrefixError):
        remote.scratch_name("s")


def test_mast_fingerprint_bad_prefix_is_ok_false_from_a_tool(prefix, monkeypatch):
    prefix("a b")
    monkeypatch.setattr(remote, "ssh_exec", lambda *a, **k: ("__RC=0", ""))
    monkeypatch.setattr(remote, "write_remote", lambda *a, **k: None)
    r = shell.run_script("echo hi", host="kali", kind="bash")
    assert not r.ok and "LABHAND_SCRATCH_PREFIX" in r.summary


@pytest.mark.parametrize("value", ["", "_lh_", "lab_", "Z9-"])
def test_mast_fingerprint_good_prefixes(prefix, value):
    prefix(value)
    assert remote.scratch_name("s").startswith(value or "_lh_")


# ------------------------------------------------------------------ every builder, end to end
@pytest.mark.parametrize("value", ["_zz_", "random"])
def test_mast_fingerprint_scratch_unique_suite_under_prefix(value):
    """tests/test_scratch_unique.py (every tool that writes a scratch file: run_script,
    the Windows launcher, gdb, gui_run, session-1 tasks, screenshots, Frida, image
    conversion, cleanup) re-run with the prefix set: names follow it, cleanup still finds
    them, and no default `_lh_` name is written or sent anywhere (its lab fixture checks)."""
    env = dict(os.environ, LABHAND_SCRATCH_PREFIX=value)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        os.path.join(ROOT, "tests", "test_scratch_unique.py")],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert " passed" in r.stdout


# ------------------------------------------------------------------ session-1 task names (P4)
# Every win_* GUI call creates a scheduled task in session 1; its name used to start with the
# literal word `labhand` (a zero-false-positive A14 check for a sample that lists tasks).
# It now follows the scratch prefix: `<prefix><stem>_<token>`.
# With the variable unset the name stays `labhand_<stem>_<token>` (review F3: backward compatible).
@pytest.mark.parametrize("value, lead", [(None, "labhand_"), ("_zz_", "_zz_"), ("lab.x", "lab_x")])
def test_mast_fingerprint_task_name_follows_the_prefix(prefix, value, lead):
    prefix(value)
    for stem in ("gui", "uitree", "frida_launch", "labhand_key", ""):
        name = remote.session1_task_name(stem, TOKEN)
        assert name.startswith(lead) and name.endswith("_" + TOKEN), name
        if value:
            assert "labhand" not in name.lower(), name
        assert re.fullmatch(r"[A-Za-z0-9_-]+", name), name
    assert remote.session1_task_name("labhand_key", TOKEN) == f"{lead}key_{TOKEN}"
    assert remote.session1_task_name(None, TOKEN) == f"{lead}gui_{TOKEN}"


def test_mast_fingerprint_task_name_random_is_of_the_class(prefix):
    prefix("random")
    name = remote.session1_task_name("uiclick", TOKEN)
    assert re.fullmatch(r"_[a-z]{2}_uiclick_" + TOKEN, name) and not name.startswith("_lh_")


def test_mast_fingerprint_task_name_bad_prefix_refused(prefix):
    prefix("a b")
    with pytest.raises(output.ScratchPrefixError):
        remote.session1_task_name("gui", TOKEN)


def _drive_session1(monkeypatch, call):
    """Run one session-1 call against a fake host; return the task names the driver and
    the fallback cleanup used."""
    files, cmds = {}, []
    monkeypatch.setattr(remote, "win_samples", lambda host=None: "C:\\Users\\t\\samples")
    monkeypatch.setattr(remote, "write_remote", lambda path, data, host=None: files.__setitem__(path, data))
    monkeypatch.setattr(remote, "remove_quiet", lambda names, host=None: None)

    def ssh(cmd, host=None, read_timeout=None):
        cmds.append(cmd)
        return ("", "(TIMEOUT)") if "-File" in cmd else ("", "")   # the driver never ends
    monkeypatch.setattr(remote, "ssh_exec", ssh)
    call()
    drv = next(v for k, v in files.items() if "guidrv_" in k)
    drv = drv.decode() if isinstance(drv, bytes) else drv
    task = re.search(r'^\$T = "([^"]+)"$', drv, re.M).group(1)
    fallback = [c for c in cmds if c.startswith("schtasks")]
    return task, fallback


@pytest.mark.parametrize("value", [None, "_zz_", "random"])
def test_mast_fingerprint_task_name_in_driver_and_fallback(prefix, monkeypatch, value):
    """The name formatted into the driver (`schtasks /create /tn $T`) and the one the
    fallback deletes when the driver did not finish are the same prefixed name."""
    prefix(value)
    from labhand import windows_ui
    task, fallback = _drive_session1(
        monkeypatch, lambda: remote.run_in_session1("Write-Output 1", host="windows"))
    # unset: the unchanged `labhand_` lead (review F3); set: the prefix, no `labhand`
    pre = output.scratch_prefix() if value else "labhand_"
    assert task.startswith(pre + "gui_") and (not value or "labhand" not in task)
    assert fallback and all(f'/tn "{task}"' in c for c in fallback)
    # a tool's own stem (win_key -> `key`) reaches the task name
    task2, _ = _drive_session1(monkeypatch, lambda: windows_ui.win_key("a", host="windows"))
    assert task2.startswith(pre + "key_") and (not value or "labhand" not in task2)


# ------------------------------------------------------------------ review F3 (round 2)
def test_mast_fingerprint_review_lh_f3_unset_task_name_is_unchanged(prefix):
    """Review F3: with LABHAND_SCRATCH_PREFIX unset every session-1 task keeps the exact name
    earlier versions gave it, `labhand_<stem>_<token>` (callers passed `labhand_<stem>`)."""
    prefix(None)
    for stem in ("gui", "uitree", "uiclick", "uitype", "key", "uiseq", "frida", "frida_launch"):
        assert remote.session1_task_name(stem, TOKEN) == f"labhand_{stem}_{TOKEN}"
    assert remote.session1_task_name("labhand_uitree", TOKEN) == f"labhand_uitree_{TOKEN}"
    prefix("_zz_")                          # only a set prefix changes it
    assert remote.session1_task_name("uitree", TOKEN) == f"_zz_uitree_{TOKEN}"


# ------------------------------------------------------------------ review F2 (round 2)
def test_mast_fingerprint_review_lh_f2_random_own_session_dir_wins(prefix, tmp_path):
    """Review F2: under `random` a session resolves to THIS process's own `<prefix>ui_<N>`
    when it exists; a same-session dir under another prefix of the class (planted by the app,
    which knows N from LABHAND_UI_SESSION, or left by another process) sorting first in glob
    order must not win. The class match is only the fallback when the own dir is missing."""
    prefix("random")
    output._RANDOM_PREFIX[:] = ["_qe_"]
    wd = tmp_path / "samples"
    n = "xclock-1a2b3c4d"
    own, planted = wd / f"_qe_ui_{n}", wd / f"_aa_ui_{n}"
    own.mkdir(parents=True)
    planted.mkdir()
    (planted / "env.sh").write_text("export DISPLAY=:0\n")
    script = (f'WD="{wd}"\n' + lu._session_glob_vars() + lu._session_dir_expr(n)
              + 'echo "$D"\n')
    assert _bash(script, str(tmp_path)).stdout.strip() == str(own)
    # fallback: without the own dir, another process's dir of this session is found
    own.rmdir()
    assert _bash(script, str(tmp_path)).stdout.strip() == str(planted)


# ------------------------------------------------------------------ review F4 (round 2)
@pytest.mark.parametrize("value", [None, "random"])
def test_mast_fingerprint_review_lh_f4_sample_file_of_scratch_shape_is_reported(prefix, value):
    """Review F4: the new-file report leaves out only scratch names labhand on this machine
    issued. A sample's drop named in the scratch shape (default `_lh_...`, under `random` any
    `_??_...`) is reported; labhand's own name (this process) is not."""
    prefix(value)
    own = remote.scratch_name("script", "py")
    lead = "_lh_" if value is None else "_qz_"
    evil = f"{lead}payload_1763650000123456789_1_deadbeef.exe"
    assert output.SCRATCH_RE.match(evil)                # it has the shape
    text = f"hi\n__NEWFILE__ {evil}\t4096\n__NEWFILE__ {own}\t9\n__NEWFILE__ real.bin\t10"
    _, found = shell._peel_newfiles(text)
    assert found == [(evil, 4096), ("real.bin", 10)]
    assert output.scratch_owned(own) and not output.scratch_owned(evil)


def test_mast_fingerprint_review_lh_f4_live_token_in_another_name_is_reported(prefix):
    """A sample that polls the workdir sees a live `<prefix>script_<tok>.py` and drops
    `<prefix>payload_<same tok>.exe` while the call runs: ownership is by exact name, so the
    drop is reported. Names built by hand from scratch_token (session-1, win_frida) are
    registered through own_names."""
    prefix("random")
    own = remote.scratch_name("script", "py")
    tok = own.split("script_", 1)[1][:-3]
    evil = f"{output.scratch_prefix()}payload_{tok}.exe"
    assert output.SCRATCH_RE.match(evil) and not output.scratch_owned(evil)
    _, found = shell._peel_newfiles(f"__NEWFILE__ {evil}\t1\n__NEWFILE__ {own}\t2")
    assert found == [(evil, 1)]
    t2 = remote.scratch_token()
    hand = f"{output.scratch_prefix()}guiout_{t2}.txt"
    assert not output.scratch_owned(hand)
    output.own_names([hand])
    assert output.scratch_owned(hand)


@pytest.mark.skipif(not shutil.which("comm"), reason="needs comm")
def test_mast_fingerprint_review_lh_f4_host_segment_passes_shape_names_on(prefix, tmp_path):
    """The host side no longer drops shape names: they come after the 15 real slots (so
    concurrent calls' scratch files cannot push a real file out, R2-C2) and Python decides."""
    prefix("random")
    seg = shell._wrap_cmd("true", "kali", 20)
    inner = shlex.split(seg.split("; echo __RC=$?")[0])[-1]
    line = next(l for l in inner.splitlines() if l.startswith("comm -13"))
    pre, post = tmp_path / "pre", tmp_path / "post"
    pre.write_text("")
    own = [remote.scratch_name("script", "sh") for _ in range(20)]
    evil = "_qz_payload_1763650000123456789_1_deadbeef.exe"
    rows = sorted([f"{n}\t5" for n in own] + [f"{evil}\t4096", "zz_real.txt\t42"])
    post.write_text("\n".join(rows) + "\n")
    line = re.sub(r"/tmp/\S*pre\.\$\$", shlex.quote(str(pre)), line)
    line = re.sub(r"/tmp/\S*post\.\$\$", shlex.quote(str(post)), line)
    p = subprocess.run(["bash", "-c", "set -o pipefail\n" + line], capture_output=True,
                       text=True, timeout=30)
    _, found = shell._peel_newfiles(p.stdout)
    assert [n for n, _ in found] == ["zz_real.txt", evil], p.stdout
    # nothing at all changed: no stray `__NEWFILE__ ` line
    pre.write_text("a\t1\n")
    post.write_text("a\t1\n")
    p = subprocess.run(["bash", "-c", "set -o pipefail\n" + line], capture_output=True,
                       text=True, timeout=30)
    assert p.stdout == "", p.stdout


def test_mast_fingerprint_review_lh_f4_owned_across_processes_and_released(prefix, monkeypatch, tmp_path):
    """Another labhand process's name is owned through the private marker dir; after the
    call's cleanup (remote.remove_quiet -> release_names) it stays owned only for the grace."""
    prefix("random")
    d = tmp_path / "own"
    d.mkdir(mode=0o700)
    monkeypatch.setattr(output, "_OWN_DIR", [str(d)])
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from labhand import output; "
            "output._OWN_DIR[:] = [sys.argv[2]]; print(output.scratch_name('script', 'sh'))")
    r = subprocess.run([sys.executable, "-c", code, ROOT, str(d)], capture_output=True,
                       text=True, timeout=60, env=dict(os.environ, LABHAND_SCRATCH_PREFIX="random"))
    other = r.stdout.strip()
    assert other and output.scratch_owned(other), r.stderr
    monkeypatch.setattr(remote, "_sftp_op", lambda *a, **k: None)
    remote.remove_quiet([other], host="kali")
    assert output.scratch_owned(other)                  # inside the grace
    monkeypatch.setattr(output, "_OWN_GRACE", -1.0)
    assert not output.scratch_owned(other)              # replayed later: reported
    mine = remote.scratch_name("x", "sh")
    remote.remove_quiet([mine], host="kali")
    assert not output.scratch_owned(mine)


def test_mast_fingerprint_review_lh_f4_untrusted_marker_dir_is_ignored(monkeypatch, tmp_path):
    """A marker dir that is a symlink or open to others is never trusted (shared /tmp)."""
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(output, "_OWN_DIR", [])
    real = tmp_path / "elsewhere"
    real.mkdir(mode=0o777)
    os.chmod(real, 0o777)
    (tmp_path / f"labhand-scratch-{os.getuid()}").symlink_to(real)
    assert output._own_dir() is None
    monkeypatch.setattr(output, "_OWN_DIR", [])
    (tmp_path / f"labhand-scratch-{os.getuid()}").unlink()
    loose = tmp_path / f"labhand-scratch-{os.getuid()}"
    loose.mkdir()
    os.chmod(loose, 0o777)
    assert output._own_dir() is None


# ------------------------------------------------------------------ review F1 (round 2)
def test_mast_fingerprint_review_lh_f1_doc_does_not_overclaim_random(prefix):
    """Review F1: under `random` every name labhand writes still matches one public regex
    (676-value prefix class, fixed stems, structured token), so docs/LAB-FINGERPRINTS.md must
    not call fingerprint #1 mitigated: heading, summary row and bottom line say "partly" /
    literal-grep only, and the residual names the shape check and the Mac pid/clock leak."""
    prefix("random")
    shape = re.compile(r"^_[a-z]{2}_[a-z_]+_\d{19}_\d+_[0-9a-f]{8}(\.[a-z0-9]+)?$")
    names = [remote.scratch_name("script", "py"), output._spill_name("cmd_out"),
             remote.session1_task_name("uitree", remote.scratch_token())]
    still_shaped = all(shape.match(n) for n in names)
    doc = open(os.path.join(ROOT, "docs", "LAB-FINGERPRINTS.md"), encoding="utf-8").read()
    lines = doc.splitlines()
    row = [l for l in lines if l.startswith("| 1 |")]
    head = [l for l in lines if l.startswith("### 1. ")]
    assert len(row) == 1 and len(head) == 1
    if still_shaped:                       # a code fix that breaks the shape may claim more
        assert "**mitigated**" not in row[0] and "partly mitigated" in row[0]
        assert "(mitigated" not in head[0] and "partly mitigated" in head[0]
        assert "zero-false-positive" in row[0]
        bottom = doc[doc.index("Bottom line for A14"):]
        assert "removes the cheapest, zero-false-positive check" not in bottom
        sec1 = doc[doc.index("### 1. "):doc.index("### 2. ")]
        assert "still a zero-false-positive check" in sec1
        assert "pid on the Mac" in sec1 and "clock" in sec1
