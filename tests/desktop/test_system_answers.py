"""The system tools when something is missing, slow or wrong: always an answer. The programs are fakes."""
import json
import os
import pathlib
import subprocess
import time

import pytest

from client import until
from labhand.desktop import system_processes, system_run, system_services, system_settings, system_sound
from labhand.desktop.system_mask import CUT, LIMIT, mask, mask_argv
from labhand.desktop.system_processes import processes
from labhand.desktop.system_services import journal, services
from labhand.desktop.system_settings import settings
from labhand.desktop.system_sound import audio, notify
from system_fakes import Programs, Proc, unit

I = "org.gnome.desktop.interface"
CALLS = {"notify": lambda: notify("t", "", "normal"), "audio": lambda: audio("status", "", ""),
         "services": lambda: services("list", "", "user"), "journal": lambda: journal("", "1h", "", "", 50, "user"),
         "settings": lambda: settings("get", I, "color-scheme", ""),
         "set": lambda: settings("set", I, "color-scheme", "'default'"),
         "stop": lambda: services("stop", "mine", "user"), "volume": lambda: audio("volume", "", "10")}
PROGRAMS = ("gdbus", "wpctl", "systemctl", "journalctl", "gsettings")
WPCTL = """
import json, sys
store, log = {store!r}, {log!r}
nodes, args = json.load(open(store)), sys.argv[1:]
with open(log, "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[0] == "status":
    key = "node" if "--name" in args else "name"
    print("PipeWire 'pipewire-0'\\n └─ Clients:\\n        33. x [1.6]\\n\\nAudio\\n ├─ Devices:\\n │      51. Card [alsa]\\n │  ")
    for part, kind in (("Sinks", "output"), ("Sources", "input")):
        print(" ├─ " + part + ":")
        for i, n in nodes.items():
            if n["kind"] == kind:
                print(" │  " + ("*" if n["default"] else " ") + f"{{i:>5}}. {{n[key]:35}} [vol: {{n['v']/100:.2f}}"
                      + (" MUTED]" if n["muted"] else "]"))
        print(" │  ")
    print(" ├─ Filters:\\n │  \\n └─ Streams:\\n        70. player\\n\\nVideo\\n ├─ Sources:\\n │  *   82. Camera\\n")
elif args[0] == "get-volume":
    n = nodes[args[1]]
    print(f"Volume: {{n['v']/100:.2f}}" + (" [MUTED]" if n["muted"] else ""))
elif not {stuck}:
    n = nodes[args[1]]
    if args[0] == "set-volume":
        n["v"] = int(args[2].rstrip("%"))
    elif args[0] == "set-mute":
        n["muted"] = args[2] == "1"
    else:
        for other in nodes.values():
            if other["kind"] == n["kind"]:
                other["default"] = other is n
    json.dump(nodes, open(store, "w"))
"""


def refused(answer, word):
    assert answer["ok"] is False and answer["status"] == "refused" and word in answer["reason"], answer


@pytest.fixture
def fake(tmp_path, monkeypatch):
    (tmp_path / "bus").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={tmp_path}/bus")
    monkeypatch.delenv("LABHAND_HIDDEN", raising=False)
    Proc(tmp_path, monkeypatch)
    return Programs(tmp_path, monkeypatch)


def sound(fake, stuck=False):
    nodes = {n: {"kind": k, "name": name, "node": node, "default": d, "v": 40, "muted": False} for n, k, name, node, d in (
        ("41", "output", "Speakers", "alsa.speakers", True), ("42", "output", "Head phones", "alsa.phones", False),
        ("43", "output", "Head phones", "alsa.phones2", False), ("44", "input", "Microphone", "alsa.mic", True))}
    fake.store.write_text(json.dumps(nodes))
    fake.add("wpctl", WPCTL.format(store=str(fake.store), log=str(fake.log), stuck=stuck))


# ---- nothing there, nothing allowed, nothing said

@pytest.mark.parametrize("call", CALLS)
def test_a_missing_program(fake, call):
    refused(CALLS[call](), "is not installed")


@pytest.mark.parametrize("call", CALLS)
def test_no_session_bus(fake, monkeypatch, call):
    for name in PROGRAMS:
        fake.add(name, "raise SystemExit('must not be started')")
    os.unlink(os.environ["XDG_RUNTIME_DIR"] + "/bus")
    refused(CALLS[call](), "there is no user session bus")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS")
    refused(CALLS[call](), "there is no user session bus")


def test_the_session_bus_is_found_without_its_variable(fake, monkeypatch):
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS")
    assert system_run.session_env()["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={os.environ['XDG_RUNTIME_DIR']}/bus"


def test_a_hidden_session_is_not_the_users(fake, monkeypatch, tmp_path):
    bus = tmp_path / "labhand-desktop/s-abcdefgh/run"
    bus.mkdir(parents=True)
    (bus / "bus").touch()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={bus}/bus")
    refused(CALLS["audio"](), "hidden session")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    monkeypatch.setenv("LABHAND_HIDDEN", "s-abcdefgh")
    refused(CALLS["audio"](), "hidden session")


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("said", ["Interactive authentication required.", "Access denied",
                                  "No journal files were opened due to insufficient permissions."])
def test_needs_authorisation(fake, call, said):
    for name in PROGRAMS:
        fake.add(name, f"raise SystemExit({said!r})")
    refused(CALLS[call](), "needs authorisation")


@pytest.mark.parametrize("call", ["notify", "audio", "services", "journal", "settings"])
def test_a_program_that_hangs_is_killed_with_its_children(fake, monkeypatch, tmp_path, call):
    monkeypatch.setattr(system_run, "CALL_S", 1)
    for name in PROGRAMS:
        fake.add(name, "import os, subprocess, time\n"
                 f"p = subprocess.Popen(['/usr/bin/sleep', '300'])\nopen({str(tmp_path / 'pids')!r}, 'w').write("
                 "f'{os.getpid()} {p.pid}')\ntime.sleep(300)")
    began = time.monotonic()
    answer = CALLS[call]()
    assert time.monotonic() - began < 15 and answer["ok"] is False, answer
    assert "gave no answer" in answer["reason"] and answer["status"] == ("unverified" if call == "notify" else "refused")
    pids = [int(x) for x in (tmp_path / "pids").read_text().split()]

    def gone(pid):
        try:
            return pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] in "ZX"
        except OSError:
            return True
    assert until(lambda: all(map(gone, pids)), 10), "the program or its child still runs"


def test_a_flood_of_output_ends(fake):
    fake.add("journalctl", "while True: print('{\"MESSAGE\": \"x\", \"__REALTIME_TIMESTAMP\": \"1\", \"_PID\": \"1\"}')")
    answer = CALLS["journal"]()
    assert answer["ok"] and "at least" in answer["reason"] and len(answer["lines"]) <= 50


def test_an_unexpected_error_is_an_answer(monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("password=hunter2")
    monkeypatch.setattr(system_processes, "_mine", broken)
    answer = processes("", "cpu", 20, "")
    assert answer["ok"] is False and "RuntimeError" in answer["reason"] and "hunter2" not in answer["reason"]


# ---- bad names and values

@pytest.mark.parametrize("call, word", [
    (lambda: services("kill", "x", "user"), "action"), (lambda: services("list", "", "root"), "scope"),
    (lambda: services("list", "-x", "user"), "begin with"), (lambda: services("status", "a\x1b", "user"), "control"),
    (lambda: journal("-x", "1h", "", "", 5, "user"), "begin with"), (lambda: journal("a*", "1h", "", "", 5, "user"), "unit"),
    (lambda: journal("", "--all", "", "", 5, "user"), "begin with"), (lambda: journal("", "soon", "", "", 5, "user"), "since"),
    (lambda: journal("", "", "", "", 5, "user"), "since"), (lambda: journal("", "1h", "9", "", 5, "user"), "priority"),
    (lambda: journal("", "1h", "", "-x", 5, "user"), "begin with"), (lambda: journal("", "1h", "", "", 0, "user"), "lines"),
    (lambda: journal("", "1h", "", "", 501, "user"), "lines"), (lambda: processes("", "name", 5, ""), "sort"),
    (lambda: processes("", "cpu", 0, ""), "limit"), (lambda: processes("-x", "cpu", 5, ""), "begin with"),
    (lambda: audio("louder", "", ""), "action"), (lambda: audio("volume", "", "101"), "0 to 100"),
    (lambda: audio("volume", "", "-1"), "0 to 100"), (lambda: audio("volume", "", "5%+"), "0 to 100"),
    (lambda: audio("volume", "", ""), "0 to 100"), (lambda: audio("mute", "", "toggle"), "on or off"),
    (lambda: audio("default", "", ""), "target"), (lambda: audio("default", "output", ""), "target"),
    (lambda: audio("status", "-x", ""), "begin with"), (lambda: audio("volume", "nope", "5"), "0 outputs"),
    (lambda: audio("volume", "Head phones", "5"), "2 outputs"),
    (lambda: settings("reset", I, "x", ""), "action"), (lambda: settings("get", "-x", "x", ""), "begin with"),
    (lambda: settings("get", "a b", "x", ""), "schema"), (lambda: settings("get", "a:/b//c/", "x", ""), "schema"),
    (lambda: settings("get", I, "", ""), "key"), (lambda: settings("get", I, "-x", ""), "begin with"),
    (lambda: settings("get", I, "a\n", ""), "control"), (lambda: settings("set", I, "x", ""), "value"),
    (lambda: settings("set", I, "x", "a\nb"), "value"), (lambda: notify("", "", "normal"), "title"),
    (lambda: notify("x", "", "loud"), "urgency"), (lambda: notify("x" * 201, "", "low"), "title"),
])
def test_bad_names_and_values(fake, call, word):
    sound(fake)
    refused(call(), word)
    assert not [c for c in fake.calls() if c[0].startswith("set")]


# ---- what is read back

@pytest.mark.parametrize("action, target, value, asked, key, old, new", [
    ("volume", "", "55", ["set-volume", "41", "55%"], "volume", 40, 55),
    ("volume", "alsa.mic", "0%", ["set-volume", "44", "0%"], "volume", 40, 0),
    ("mute", "input", "on", ["set-mute", "44", "1"], "muted", False, True),
    ("default", "alsa.phones", "", ["set-default", "42"], "default", "alsa.speakers", True)])
def test_sound_is_set_and_read_back(fake, action, target, value, asked, key, old, new):
    sound(fake)
    r = audio(action, target, value)
    assert r["status"] == "confirmed" and r["old"] == old and r["node"][key] == new, r
    assert [c for c in fake.calls() if c[0].startswith("set")] == [asked]


def test_sound_that_does_not_change_is_not_confirmed(fake, monkeypatch):
    monkeypatch.setattr(system_sound, "SETTLE_S", 0.2)
    sound(fake, stuck=True)
    for args in (("volume", "", "55"), ("mute", "", "on"), ("default", "42", "")):
        r = audio(*args)
        assert r["ok"] is False and r["status"] == "unverified" and "reads" in r["reason"], r
    assert [n["id"] for n in audio("status", "", "")["nodes"]] == [41, 42, 43, 44]     # no card, stream or camera


def test_a_service_that_does_not_follow(fake, monkeypatch):
    monkeypatch.setattr(system_services, "SETTLE_S", 0.2)
    fake.systemctl(unit("mine.service", Stuck=1))
    for action in ("stop", "restart"):
        r = services(action, "mine", "user")
        assert r["ok"] is False and r["status"] == "unverified" and r["active"] == "active", r
    fake.systemctl(unit("mine.service", Fails="Failed to stop: Interactive authentication required."))
    refused(services("stop", "mine", "user"), "needs authorisation")
    fake.systemctl(unit("mine.service", LoadState="masked"))
    refused(services("stop", "mine", "user"), "masked")
    refused(services("status", "other", "user"), "not-found")


def test_a_change_whose_state_cannot_be_read(fake, monkeypatch):
    monkeypatch.setattr(system_services, "SETTLE_S", 0.2)
    fake.systemctl(unit("mine.service"))
    code = (fake.folder / "systemctl").read_text()
    fake.add("systemctl", code.split("\n", 1)[1].replace("if verb ==", "if 'stop' in open(log).read() and verb == 'show':\n"
                                                         "    raise SystemExit('bus is gone')\nif verb ==", 1))
    r = services("stop", "mine", "user")
    assert r["ok"] is False and r["status"] == "unverified" and "bus is gone" in r["reason"], r


@pytest.mark.parametrize("said, status", [("(uint32 7,)", "confirmed"), ("(uint32 0,)", "unverified"),
                                          ("()", "unverified")])
def test_a_notification_needs_an_id(fake, said, status):
    fake.add("gdbus", f"print({said!r})")
    r = notify("t", "b", "low")
    assert r["status"] == status and r.get("id") == (7 if status == "confirmed" else None), r


def test_a_process_that_ignores_the_signal(tmp_path, monkeypatch):
    fake_proc = Proc(tmp_path, monkeypatch)
    monkeypatch.setattr(system_processes, "END_S", 0.3)
    p = subprocess.Popen(["/bin/sh", "-c", "trap '' TERM; echo ready; while :; do sleep 0.1; done"], stdout=subprocess.PIPE)
    try:
        p.stdout.readline()
        fake_proc.add(p.pid, 50, "/user.slice/user@1.service/app.slice/x.scope", "/usr/bin/dash")
        r = processes("", "cpu", 5, f"{p.pid}:{system_processes.stat_of(p.pid)[2]}")
        assert r["ok"] is False and r["status"] == "unverified" and p.poll() is None, r
    finally:
        p.kill()
        p.wait()
        p.stdout.close()


# ---- size

def test_long_lists_are_cut_and_counted(fake):
    fake.systemctl(*[unit(f"unit-number-{n:03}.service", Description="x" * 200) for n in range(300)])
    r = services("list", "", "user")
    assert len(json.dumps(r, ensure_ascii=False)) < 3000 and len(r["units"]) + r["left_out"] == 300 and str(r["left_out"]) in r["reason"]
    line = json.dumps({"MESSAGE": "y" * 500, "__REALTIME_TIMESTAMP": "1700000000000000", "_PID": "1", "_COMM": "c"})
    fake.add("journalctl", f"for n in range(120): print({line!r}.replace('yyy', str(n), 1))")
    r = journal("", "1h", "", "", 50, "user")
    assert len(json.dumps(r, ensure_ascii=False)) < 3000 and len(r["lines"]) + r["left_out"] == 120 and str(r["left_out"]) in r["reason"]
    numbers = [int(x.split(": ")[1].split("y")[0]) for x in r["lines"]]
    assert numbers == sorted(numbers, reverse=True) and numbers[-1] == 0        # the newest is the last line


def test_journal_text_is_searched_as_it_is_shown(fake):
    line = json.dumps({"MESSAGE": "login token=abc123 done", "__REALTIME_TIMESTAMP": "1", "_PID": "1"})
    fake.add("journalctl", f"import sys\nopen({str(fake.log)!r}, 'a').write(repr(sys.argv))\nprint({line!r})")
    assert len(journal("", "1h", "", "LOGIN", 5, "user")["lines"]) == 1
    assert journal("", "1h", "", "abc1", 5, "user")["lines"] == []             # a hidden value cannot be guessed at
    line = json.dumps({"MESSAGE": "x " * 20000 + "token=abc123 needle", "__REALTIME_TIMESTAMP": "1", "_PID": "1"})
    fake.add("journalctl", f"import sys\nopen({str(fake.log)!r}, 'a').write(repr(sys.argv))\nprint({line!r})")
    r = journal("", "1h", "", "needle", 5, "user")
    assert len(r["lines"]) == 1 and len(r["lines"][0]) < 400 and "'--all'" in fake.log.read_text(), r
    assert journal("", "1h", "", "abc1", 5, "user")["lines"] == []
    line = json.dumps({"MESSAGE": "x " * LIMIT + "needle", "__REALTIME_TIMESTAMP": "1", "_PID": "1"})
    fake.add("journalctl", f"import sys\nopen({str(fake.log)!r}, 'a').write(repr(sys.argv))\nprint({line!r})")
    r = journal("", "1h", "", "needle", 5, "user")
    assert r["lines"] == [] and "1 records left out: too long" in r["reason"], r
    journal("", "1h", "err", r"a.*\Eb", 5, "user")
    assert repr(r"--grep=\Qa.*\E\\E\Qb\E") in fake.log.read_text()


def test_records_that_there_was_no_time_for_are_said(fake, monkeypatch):
    line = json.dumps({"MESSAGE": "needle", "__REALTIME_TIMESTAMP": "1", "_PID": "1"})
    fake.add("journalctl", f"print({line!r})\nprint({line!r})")
    monkeypatch.setattr(system_services, "left", iter((9, 1)).__next__)
    r = journal("", "1h", "", "needle", 5, "user")
    assert len(r["lines"]) == 1 and "at least" in r["reason"], r


def test_a_part_of_the_journal_that_cannot_be_read_is_said(fake):
    fake.add("journalctl", "import sys\nprint('Hint: You are currently not seeing messages from other users.', "
             "file=sys.stderr)\nprint('{\"MESSAGE\": [104, 105], \"__REALTIME_TIMESTAMP\": \"1\"}\\n{broken')")
    r = journal("", "today", "", "", 5, "system")
    assert r["ok"] and r["status"] == "unverified" and "not seeing" in r["reason"] and "1 records" in r["reason"], r
    assert r["lines"][0].endswith(": hi")


# ---- secrets

@pytest.mark.parametrize("text", [
    "password=S3CR3T", "PASSWORD: S3CR3T", 'db_password = "S3CR3T S3CR3T"', "--token S3CR3T", "--api-key=S3CR3T",
    '{"apiKey": "S3CR3T", "n": 1}', '{\\"secret\\":\\"S3CR3T x\\"}', "AWS_SECRET_ACCESS_KEY=S3CR3T", "key: S3CR3T",
    "Authorization: Bearer S3CR3T", "bearer S3CR3T", "Authorization: Basic S3CR3T", "https://me:S3CR3T@host/x",
    "the password is S3CR3T", "passwd S3CR3T", "passphrase='S3CR3T S3CR3T'", "client-secret => S3CR3T",
    "Cookie: S3CR3T", "ssh_key: S3CR3T", "?access_token=S3CR3T&x=1",
    "-----BEGIN PRIVATE KEY-----\nS3CR3T\n-----END PRIVATE KEY-----"])
def test_secrets_are_masked(text):
    assert "S3CR3T" not in mask(text) and "***" in mask(text), mask(text)
    assert "S3CR3T" not in mask_argv(["prog", "-x", text]), mask_argv(["prog", "-x", text])


def test_known_forms_of_tokens_are_masked():
    for text in ("ghp_" + "a1" * 12, "sk-" + "a1" * 12, "AKIA" + "ABCD1234" * 2, "eyJhbGciOiJ9.eyJzdWIi.c2ln"):
        assert mask(f"got {text} here") == "got *** here"


def test_ordinary_text_is_left_alone():
    for text in ("monkey=2 author=x bypass=3 keyboard: us", "Accepted password for user", "Reached target Basic System.",
                 "Token expired", "/usr/bin/ssh-agent -D"):
        assert mask(text) == text


def test_arguments_with_blanks_and_a_very_long_line():
    assert mask_argv(["x", "--password", "a b c", "--pass=d e", "TOKEN=f g", "-v"]) == "x --password *** --pass=*** TOKEN=*** -v"
    for argv, want in ((["x", "--ask-password", "--password", "a b", "-v"], "x --ask-password --password *** -v"),
                       (["x", "--no-auth", "--token=a b", "c"], "x --no-auth --token=*** c"),
                       (["x", "--ask-password", "--no-auth", "--token", "a"], "x --ask-password --no-auth --token ***"),
                       (["x", "--password", "--dash-value", "c"], "x --password *** c"),
                       (["x", "--auth", "Bearer", "abc", "c"], "x --auth *** *** c"),
                       (["x", "--auth", "Bearer", "-abc", "c"], "x --auth *** *** c"),
                       (["x", "--auth", "basic", "--realm", "home"], "x --auth *** --realm home"),
                       (["x", "--auth", "digest", "-k", "home"], "x --auth *** -k home"),
                       (["x", "--type", "bearer", "--realm", "home"], "x --type bearer --realm home"),
                       (["x", "--auth", "basic", "--password", "a b"], "x --auth *** --password ***")):
        assert mask_argv(argv) == want
        assert "a b" in " ".join(argv) or "Bearer" in argv or mask(" ".join(argv)) == want       # a log line


# what the patterns name, and the pairs of it that were slow or are close to it
HOSTILE = ("a", "0", "_", ".", "-", "/", "\\", '"', "'", '\\"', " ", "\t", "\n", ":", "=", "@", "://", "a://", "*", "\u200b",
           "\0", "\r", "\x07", "\x0f", "\x1b", "\x1b[", "\x1b[0", "\x1b]", "\x1b]a", "\x1bP", "\x1bk", "\x1b(", "\x1b ", "\x90",
           "\x98", "\x9b", "\x9c", "\x9d", "\x9e", "\x9f", "\x9d\x07", "\x9da", "password", "pwd", "pwd\x9f",
           "token ", "secret=", "key:", "auth", "--a-","--", ".--", "--.", "-token ", "--token=", "bearer ", "basic ", "auth basic ", "--auth basic -", "password is ",
           "-----BEGIN ", "-----BEGIN PRIVATE KEY-----", "ghp_", "-ghp_", "sk-", "-sk-", "eyJ", "-eyJ", "--eyJ", "eyJ-", "eyJsk-",
           "-eyJaaaaaaaa.", "xoxb-", "AKIA", "glpat-", "http://a:")


def cpu(f, *args):
    """The least of three: another load on the machine only adds to it."""
    took = []
    for _ in range(3):
        began = time.thread_time()
        f(*args)
        took.append(time.thread_time() - began)
        if took[-1] < 0.1:
            break
    return min(took)


@pytest.mark.parametrize("piece", HOSTILE)
def test_no_text_is_slow_to_mask(piece):
    text = (piece * (100000 // len(piece) + 1))[:100000]
    assert cpu(mask, text) < 0.2
    assert cpu(mask_argv, ["x", text]) < 0.2
    assert cpu(mask_argv, [piece] * (100000 // len(piece))) < 0.2


def test_a_text_is_cut_before_the_rules_and_says_so():
    said = mask("x " * LIMIT)
    assert len(said) < LIMIT + 60 and said.endswith(f"{CUT}{LIMIT} more characters]"), said[-60:]
    assert CUT not in mask("x" * LIMIT) and CUT in mask("x" * (LIMIT + 1))
    long = "password=" + "a" * (LIMIT - 40) + " https://me:S3CR3T" + "b" * 60 + "@host"
    assert "S3CR3T" not in mask(long)                  # the cut leaves no half of a word
    assert mask_argv(["x"] * LIMIT).endswith("more arguments]")


@pytest.mark.parametrize("code", [chr(c) for c in (*range(32), *range(127, 160)) if chr(c) not in "\t\n"])
def test_no_control_character_parts_a_name_from_its_value(code):
    for text in (f"token{code}=S3CR3T", f"token={code}S3CR3T", f"token\x1b[m{code}=S3CR3T", f"x {code}key=S3CR3T"):
        if code not in "\x1b\x9b":             # with the "=" behind it that is a code: the terminal shows no "=" either
            assert "S3CR3T" not in mask(text), text
    assert mask(f"a{code}").isprintable()


def test_masked_in_the_list_of_processes():
    p = subprocess.Popen(["/usr/bin/python3", "-c", "import time; time.sleep(300)", "--token", "S3CR3T", "password=S3CR3T"])
    try:
        assert until(lambda: b"S3CR3T" in pathlib.Path(f"/proc/{p.pid}/cmdline").read_bytes(), 10)
        shown = processes("time.sleep(300)", "cpu", 200, "")
        assert any(x.startswith(f"{p.pid}:") for x in shown["processes"]) and "S3CR3T" not in str(shown)
    finally:
        p.kill()
        p.wait()


def test_masked_in_units_and_journal(fake):
    command = "{ path=/usr/bin/x ; argv[]=/usr/bin/x --token S3CR3T ; ignore_errors=no ; }"
    fake.systemctl(unit("mine.service", ExecStart=command, Description="/usr/bin/x --token S3CR3T"))
    for r in (services("list", "", "user"), services("status", "mine", "user")):
        assert r["ok"] and "S3CR3T" not in str(r) and "--token ***" in str(r)
    line = json.dumps({"MESSAGE": "z" * 280 + "\npassword=S3CR3T", "__REALTIME_TIMESTAMP": "1", "SYSLOG_IDENTIFIER": "a\x1b[1mb\x01"})
    fake.add("journalctl", f"print({line!r})")
    r = journal("", "1h", "", "", 5, "user")
    assert "S3CR" not in str(r) and "\x1b" not in r["lines"][0] and " ab[" in r["lines"][0], r
    for hidden in ("\x1b[0m\x1b[2m", "\x1b(B\x1b[m", "\x1b]0;title\x07", "\x1b]8;;http://x\x1b\\", "\u200b", "\x9b1m",
                   "\x1b[m\x0f", "\x1bktitle\x1b\\", "\x1bPq#0\x1b\\", "\x90q\x9c", "\x1b7", "\x1b>", "\x1b%G", "\x01\x7f"):
        said = f"login \x1b[3mtoken{hidden}={hidden}S3CR3T \x1b[31mdone\x1b[0m"
        line = json.dumps({"MESSAGE": list(said.encode()), "__REALTIME_TIMESTAMP": "1", "_PID": "1"})
        fake.add("journalctl", f"print({line!r})")
        assert journal("", "1h", "", "", 5, "user")["lines"][0].endswith(": login token=*** done"), hidden
        assert mask_argv([f"--token{hidden}", "S3CR3T"]) == "--token ***"


def test_settings_when_the_store_does_not_follow(fake, monkeypatch):
    monkeypatch.setattr(system_settings, "SETTLE_S", 0.2)
    fake.add("gsettings", "import os, sys\nverb = sys.argv[1]\n"
             "trial = os.environ.get('GSETTINGS_BACKEND') == 'keyfile'\n"
             "print({'get': \"'new'\" if trial else \"'old'\", 'writable': 'true'}.get(verb, ''))")
    r = settings("set", I, "color-scheme", "new")
    assert r["ok"] is False and r["status"] == "unverified" and (r["old"], r["value"]) == ("'old'", "'old'"), r
