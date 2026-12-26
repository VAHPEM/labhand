# -*- coding: utf-8 -*-
"""labhand runs utmctl as a transient launchd job (labhand.macos._utm_launchd), VM-free: a fake launchctl that
starts the job itself and a fake utmctl. Why the route exists: macos/docs/UTM.md (responsible process, -1743)."""
import json
import os
import plistlib
import sys
import tempfile
import time

import pytest

from labhand import utm
from labhand.macos import _utm_launchd

FAKE_LAUNCHCTL = r'''#!%(py)s
import json, os, plistlib, signal, subprocess, sys
st = os.environ["FAKE_LC_DIR"]
with open(os.path.join(st, "calls.log"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
cmd = sys.argv[1]
def path(label, ext):
    return os.path.join(st, label + ext)
if cmd == "bootstrap":
    rc = int(os.environ.get("FAKE_LC_BOOTSTRAP_RC", "0"))
    if rc:
        print("Bootstrap failed: 5: Input/output error"); sys.exit(rc)
    for plist in sys.argv[3:]:
        with open(plist, "rb") as f:
            job = plistlib.load(f)
        with open(path(job["Label"], ".plist"), "wb") as f:
            plistlib.dump(job, f)
        if os.environ.get("FAKE_LC_SPAWN_FAIL") and not job["Label"].endswith(".watch"):
            open(path(job["Label"], ".spawnfail"), "w").close()   # launchd cannot exec the program
            continue
        wrap = 'out=$1; err=$2; rcf=$3; shift 3; "$@" >"$out" 2>"$err"; echo $? >"$rcf.tmp"; mv "$rcf.tmp" "$rcf"'
        env = dict(os.environ, FAKE_UNDER_LAUNCHD="1")
        p = subprocess.Popen(["/bin/sh", "-c", wrap, "sh", job.get("StandardOutPath", "/dev/null"),
                              job.get("StandardErrorPath", "/dev/null"), path(job["Label"], ".rc"),
                              *job["ProgramArguments"]], start_new_session=True, env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        open(path(job["Label"], ".pid"), "w").write(str(p.pid))
    import time; time.sleep(float(os.environ.get("FAKE_LC_BOOTSTRAP_HANG", "0")))   # a busy launchd
elif cmd == "print":
    label = sys.argv[2].split("/")[-1]
    if os.path.exists(path(label, ".spawnfail")):            # measured text, macOS 15.5
        print("\tstate = spawn scheduled\n\truns = 1\n\tlast exit code = 78: EX_CONFIG"); sys.exit(0)
    if not os.path.exists(path(label, ".pid")):
        print('Could not find service "%%s"' %% label); sys.exit(113)
    if os.path.exists(path(label, ".rc")):
        rc = open(path(label, ".rc")).read().strip()
        print("\tstate = not running\n\truns = 1\n\tlast exit code = " + (rc + ": EX_CONFIG" if rc == "78" else rc))
    else:
        print("\tstate = running\n\tlast exit code = (never exited)")
elif cmd == "bootout":
    label = sys.argv[2].split("/")[-1]
    if os.path.exists(path(label, ".spawnfail")):
        os.remove(path(label, ".spawnfail")); sys.exit(0)
    if not os.path.exists(path(label, ".pid")):
        print("Boot-out failed: 3: No such process"); sys.exit(3)
    pid = int(open(path(label, ".pid")).read())
    os.remove(path(label, ".pid"))          # first: a job booting itself out kills this process too
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass
'''

FAKE_UTMCTL = r'''#!/bin/sh
echo "$FAKE_UNDER_LAUNCHD" >> "$FAKE_LC_DIR/utmctl.runs"
if [ -n "$FAKE_UNDER_LAUNCHD" ] && [ -n "$FAKE_DENY_LAUNCHD" ]; then
  echo "Error from event: The operation couldn't be completed. (OSStatus error -1743.)"; exit 0
fi
if [ -z "$FAKE_UNDER_LAUNCHD" ] && [ -n "$FAKE_DENY_DIRECT" ]; then
  echo "Error from event: The operation couldn't be completed. (OSStatus error -1743.)"
  echo "UUID Status Name"; exit 0
fi
case "$1" in
  status) echo "started"; exit 0;;
  warn) echo "out"; echo "a warning" >&2; exit 0;;
  sleep) echo $$ > "$FAKE_LC_DIR/utmctl.pid"; exec sleep 30;;
  fail) echo "boom" >&2; exit 3;;
  exit78) echo "config" >&2; exit 78;;
  nap) sleep 2; echo "napped"; exit 0;;
  *) echo "UUID Status Name"; exit 0;;
esac
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    st = tmp_path / "lc"
    st.mkdir()
    lc = tmp_path / "launchctl"
    lc.write_text(FAKE_LAUNCHCTL % {"py": sys.executable})
    lc.chmod(0o755)
    exe = tmp_path / "utmctl"
    exe.write_text(FAKE_UTMCTL)
    exe.chmod(0o755)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    monkeypatch.setenv("FAKE_LC_DIR", str(st))
    monkeypatch.setenv("LABHAND_LAUNCHCTL", str(lc))
    monkeypatch.delenv("LABHAND_UTM_LAUNCHD", raising=False)
    for v in ("FAKE_LC_BOOTSTRAP_RC", "FAKE_LC_SPAWN_FAIL", "FAKE_LC_BOOTSTRAP_HANG", "FAKE_DENY_LAUNCHD", "FAKE_DENY_DIRECT", "FAKE_UNDER_LAUNCHD"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(utm, "utmctl_path", lambda: str(exe))

    class F:
        utmctl = str(exe)
        tmpdir = tmp
        state = st

        @staticmethod
        def runs():
            p = st / "utmctl.runs"
            return ["launchd" if x else "direct" for x in p.read_text().splitlines()] if p.exists() else []

        @staticmethod
        def loaded():
            return sorted(p.stem for p in st.glob("*.pid")) + sorted(p.stem for p in st.glob("*.spawnfail"))

        @staticmethod
        def calls():
            p = st / "calls.log"
            return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    return F


def test_utm_launchd_runs_utmctl_as_a_gui_job_with_output_and_exit_code(fake):
    """Fails without the change: utmctl would run directly, launchctl never called."""
    rc, out = utm._utmctl(["status", "Kali Linux"])
    assert (rc, out) == (0, "started")
    calls = fake.calls()
    domain = f"gui/{os.getuid()}"
    assert calls[0][0] == "bootstrap" and calls[0][1] == domain and len(calls[0]) == 4   # job + its watcher
    assert calls[-1][0] == "bootout" and calls[-1][1].startswith(domain + "/")
    assert fake.runs() == ["launchd"]
    job = plistlib.load(open(next(p for p in fake.state.glob("*.plist") if ".watch" not in p.name), "rb"))
    assert job["ProgramArguments"] == [fake.utmctl, "status", "Kali Linux"]
    assert job["RunAtLoad"] is True and "KeepAlive" not in job
    assert job["Label"].startswith("com.labhand.utmctl.")
    assert list(fake.tmpdir.iterdir()) == []                  # temp plist / output files removed
    assert utm._utmctl(["fail"]) == (3, "boom")                # non-zero exit code reaches the caller
    assert utm._utmctl(["warn"]) == (0, "out\na warning")     # stdout then stderr, as subprocess.run gave


def test_utm_launchd_vm_status_goes_through_the_job(fake, monkeypatch):
    monkeypatch.setenv("FAKE_DENY_DIRECT", "1")                # a direct call is denied, like under node
    monkeypatch.setattr(utm, "_vm", lambda host, tool, vm=None: ("kali", "Kali Linux", None))
    r = utm.vm_status("kali")
    assert r.ok and "started" in r.summary, r


def test_utm_launchd_timeout_kills_the_job_and_cleans_up(fake):
    t = time.monotonic()
    rc, out = utm._run_utmctl(fake.utmctl, ["sleep"], 1)
    assert rc is None and out == "utmctl sleep did not finish in 1s"
    assert time.monotonic() - t < 10
    assert fake.calls()[-1][0] == "bootout"
    pid = int((fake.state / "utmctl.pid").read_text())
    time.sleep(0.2)
    with pytest.raises(OSError):
        os.kill(pid, 0)                                         # utmctl is gone
    assert list(fake.tmpdir.iterdir()) == []


def test_utm_launchd_unavailable_falls_back_to_a_direct_call(fake, monkeypatch):
    monkeypatch.setenv("FAKE_LC_BOOTSTRAP_RC", "5")             # no GUI domain (SSH session, before login)
    assert utm._utmctl(["status", "x"]) == (0, "started")
    assert [c[0] for c in fake.calls()] == ["bootstrap", "bootout", "bootout"]
    assert fake.runs() == ["direct"]
    assert list(fake.tmpdir.iterdir()) == []
    monkeypatch.setenv("LABHAND_LAUNCHCTL", str(fake.tmpdir / "missing"))
    assert utm._utmctl(["status", "x"])[0] == 0                 # no launchctl at all (Linux)
    monkeypatch.setenv("LABHAND_UTM_LAUNCHD", "0")
    assert _utm_launchd.run(fake.utmctl, ["list"], 5) is None   # switched off


def test_utm_launchd_refused_falls_back_and_names_the_real_cause(fake, monkeypatch):
    monkeypatch.setenv("FAKE_DENY_LAUNCHD", "1")                # the job is refused, a direct call works
    assert utm._utmctl(["status", "x"]) == (0, "started")
    monkeypatch.setenv("FAKE_DENY_DIRECT", "1")                 # both refused
    rc, out = utm._utmctl(["list"])
    assert rc == 1 and out.startswith(utm.AUTOMATION_DENIED) and "-1743" in out
    for words in ("responsible", "node", "launchd", "tccd"):
        assert words in utm.AUTOMATION_DENIED
    assert "or run labhand from Terminal.app" not in utm.AUTOMATION_DENIED   # the old, wrong advice


def test_utm_launchd_exit_code_from_real_launchctl_print_text():
    """Text measured from `launchctl print gui/502/<label>` on macOS 15.5."""
    assert _utm_launchd._exit_code("\tstate = not running\n\truns = 1\n\tlast exit code = 1\n") == 1
    assert _utm_launchd._exit_code("\tstate = not running\n\tlast terminating signal = Killed: 9\n") == -9
    assert _utm_launchd._exit_code("\tstate = running\n\tpid = 79594\n\tlast exit code = (never exited)\n") is None
    # launchd writes "N: NAME" for some codes; measured for a spawn failure and for a real `exit 78`
    assert _utm_launchd._exit_code("\tstate = spawn scheduled\n\truns = 1\n\tlast exit code = 78: EX_CONFIG\n") == 78


def test_utm_launchd_spawn_failure_is_reported_at_once_and_goes_direct(fake, monkeypatch):
    """P4. Fails without the fix: `78: EX_CONFIG` did not parse, so run() polled the whole timeout and said
    'did not finish'. launchd could not exec utmctl, so it provably never ran: the direct call may go."""
    monkeypatch.setenv("FAKE_LC_SPAWN_FAIL", "1")
    t = time.monotonic()
    assert _utm_launchd.run(fake.utmctl, ["status", "x"], 20) is None
    assert utm._run_utmctl(fake.utmctl, ["status", "x"], 20) == (0, "started")
    assert time.monotonic() - t < 8
    assert fake.runs() == ["direct"]
    assert fake.loaded() == [] and list(fake.tmpdir.iterdir()) == []


def test_utm_launchd_exit_78_reaches_the_caller_at_once(fake):
    """P4: a real `exit 78` (launchd prints `78: EX_CONFIG`) is an exit code, not a timeout, and not rerun."""
    t = time.monotonic()
    assert utm._run_utmctl(fake.utmctl, ["exit78"], 20) == (78, "config")
    assert time.monotonic() - t < 8 and fake.runs() == ["launchd"]


def test_utm_launchd_bootstrap_without_answer_never_runs_utmctl_twice(fake, monkeypatch):
    """P6. Fails without the fix: a bootstrap that timed out counted as 'route unavailable' and utmctl
    ran a second time directly (start / stop twice)."""
    monkeypatch.setattr(_utm_launchd, "_CTL_TIMEOUT", 1)
    monkeypatch.setenv("FAKE_LC_BOOTSTRAP_HANG", "3")           # loads + starts the job, answers late
    rc, out = utm._run_utmctl(fake.utmctl, ["status", "x"], 20)
    assert rc is None and "launchctl bootstrap gave no answer" in out and "not retried" in out
    assert fake.runs() == ["launchd"]
    assert "bootout" in [c[0] for c in fake.calls()]
    assert list(fake.tmpdir.iterdir()) == []


def test_utm_launchd_killed_caller_leaves_no_job_and_its_temp_dir_is_swept(fake, monkeypatch):
    """P5. Fails without the fix: cleanup lived only in the caller's finally, so a SIGTERM'd caller left the
    job loaded and its temp dir behind. The watcher job unloads both; the next call sweeps the dir."""
    import signal
    import subprocess
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from labhand.macos import _utm_launchd as L; "
            "print(L.run(sys.argv[2], ['nap'], 30))")
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p = subprocess.Popen([sys.executable, "-c", code, root, fake.utmctl], env=dict(os.environ, TMPDIR=str(fake.tmpdir)))
    deadline = time.monotonic() + 5
    while len(fake.loaded()) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(fake.loaded()) == 2                               # utmctl's job + its watcher
    p.send_signal(signal.SIGTERM)
    p.wait(5)
    deadline = time.monotonic() + 10
    while fake.loaded() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert fake.loaded() == []                                   # unloaded once utmctl ended
    left = [d.name for d in fake.tmpdir.iterdir()]
    assert left and all(n.startswith(f"labhand-utmctl-{p.pid}-") for n in left)
    assert _utm_launchd.run(fake.utmctl, ["status", "x"], 20) == (0, "started")
    assert list(fake.tmpdir.iterdir()) == []                     # the dead caller's dir was swept


def test_utm_launchd_sweep_keeps_live_callers_dirs(fake):
    import subprocess
    dead = subprocess.Popen(["/usr/bin/true"])
    dead.wait()
    (fake.tmpdir / f"labhand-utmctl-{dead.pid}-abc").mkdir()
    (fake.tmpdir / f"labhand-utmctl-{os.getppid()}-abc").mkdir()
    (fake.tmpdir / "unrelated").mkdir()
    _utm_launchd._sweep()
    assert sorted(d.name for d in fake.tmpdir.iterdir()) == sorted([f"labhand-utmctl-{os.getppid()}-abc", "unrelated"])
