"""What the system tools refuse to stop, end or set. systemctl, the signal and /proc are fakes here: no test of this
file can reach a unit or process of the real session, also when the guard is broken."""
import os
import subprocess

import pytest

from labhand.desktop import procs, system_processes, system_run, system_settings
from labhand.desktop.system_guard import PROPERTIES
from labhand.desktop.system_processes import processes
from labhand.desktop.system_services import services
from labhand.desktop.system_settings import REFUSED, settings, why_not_set
from system_fakes import USER, Programs, Proc, unit

BUS = "ExecStart={ path=/usr/bin/dbus-daemon ; argv[]=/usr/bin/dbus-daemon --session ; ignore_errors=no }"
SHELL = "org.gnome.Shell@ubuntu.service"


def refused(answer, word="refused: "):
    assert answer["ok"] is False and answer["status"] == "refused" and word in answer["reason"], answer


@pytest.fixture
def fake(tmp_path, monkeypatch):
    runtime = tmp_path / "run"
    runtime.mkdir()
    (runtime / "bus").touch()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.delenv("LABHAND_HIDDEN", raising=False)
    return Programs(tmp_path, monkeypatch)


@pytest.fixture
def proc(tmp_path, monkeypatch):
    return Proc(tmp_path, monkeypatch)


# ---- units

@pytest.mark.parametrize("name", [
    SHELL, "org.gnome.Shell@wayland.service", "gnome-session-manager@ubuntu.service", "gdm-x.service",
    "graphical-session-x.service", "session-manager-x.service", "mutter-x.service", "user@1000.service",
    "systemd-exit.service", "dbus.service", "dbus.socket", "dbus-broker.service", "dbus-daemon.service",
    "at-spi-dbus-bus.service", "dconf.service", "pipewire.service", "pipewire.socket", "pipewire-pulse.service",
    "wireplumber.service", "wireplumber@main.service", "pulseaudio.service", "xdg-desktop-portal.service",
    "xdg-desktop-portal-gnome.service", "xdg-document-portal.service", "xdg-permission-store.service",
    "gnome-keyring-daemon.service", "gcr-ssh-agent.socket", "ssh-agent.service", "gpg-agent.service",
    "keyboxd.service", "polkit-agent.service", "ccbridge-board.service", "ccb-test-1-2.scope", "init.scope",
    "PipeWire.service"])
@pytest.mark.parametrize("action", ["stop", "restart"])
def test_units_of_the_session_are_refused_by_name(fake, proc, name, action):
    fake.systemctl(unit(name))
    refused(services(action, name, "user"))
    assert not fake.changes()


@pytest.mark.parametrize("typed", ["wireplumber", "wireplumber.service", "pipewire-session-manager.service",
                                   "pipewire-session-manager", "plain-looking"])
def test_other_spellings_mean_the_same_unit(fake, proc, typed):
    fake.systemctl(unit("wireplumber.service",
                        Names="wireplumber.service pipewire-session-manager.service plain-looking.service"))
    refused(services("stop", typed, "user"), "sound server")
    assert not fake.changes()


@pytest.mark.parametrize("typed", ["wireplumber*", "wire?lumber.service", "[w]ireplumber.service", "-wireplumber",
                                   "--all", "a b", "a\nb", "/x/y.service", "", "a,b", "a\u200bb"])
def test_names_that_are_not_one_unit(fake, proc, typed):
    fake.systemctl(unit("wireplumber.service"))
    refused(services("stop", typed, "user"), "unit ")
    assert not fake.calls()


def test_a_name_among_the_other_names_is_enough(fake, proc):
    fake.systemctl(unit("harmless.service", Names="harmless.service gnome-session-x.service"))
    refused(services("stop", "harmless", "user"), "graphical session")
    assert not fake.changes()


@pytest.mark.parametrize("more", [{"slice_": "session.slice"}, {"slice_": "ccb-jobs.slice"},
                                  {"active": False, "slice_": "session.slice"}, {"ExecStart": BUS[10:]}])
def test_units_are_refused_by_slice_and_program(fake, proc, more):
    fake.systemctl(unit("harmless.service", **more))
    refused(services("stop", "harmless", "user"), "carries")
    assert not fake.changes()


def test_a_unit_that_holds_a_program_of_the_session(fake, proc):
    proc.add(70, 50, f"{USER}/app.slice/harmless.service/sub", "/usr/bin/gnome-shell")
    fake.systemctl(unit("harmless.service"))
    refused(services("stop", "harmless", "user"), "desktop shell")
    proc.add(71, 50, f"{USER}/app.slice/editor.scope", "/usr/bin/python3", argv=["python3", "-m", "ccbridge.ptyhost", "0"])
    fake.systemctl(unit("editor.scope"))
    refused(services("stop", "editor.scope", "user"), "a part of ccbridge")
    assert not fake.changes()


@pytest.mark.parametrize("name", ["server-1.service", "terminal-1.scope"])
def test_the_unit_of_the_server_and_of_its_parents(fake, proc, name):
    """The command that the fake prints has an empty line and lines that look like Id and ControlGroup."""
    fake.systemctl(unit(name))
    refused(services("stop", name, "user"), "this server or one of its parents")
    assert not fake.changes()


@pytest.mark.parametrize("key", PROPERTIES)
@pytest.mark.parametrize("name", ["harmless.service", "other.service"])
def test_what_systemctl_does_not_tell_is_refused(fake, proc, key, name):
    """Of the unit itself, and of one that would be stopped with it."""
    fake.systemctl(unit("harmless.service", RequiredBy="other.service"), unit("other.service"))
    code = (fake.folder / "systemctl").read_text().split("\n", 1)[1]
    assert code.count("k in only and") == 1
    fake.add("systemctl", code.replace("k in only and", f"k in only and (k, n) != ({key!r}, {name!r}) and"))
    word = {"Id": "could not be read", "LoadState": "unknown" if name == "harmless.service" else key}.get(key, key)
    refused(services("stop", "harmless", "user"), word)
    assert not fake.changes()


def test_a_running_unit_without_a_control_group_is_refused(fake, proc):
    for name in ("harmless.service", "harmless.scope"):
        fake.systemctl(unit(name, ControlGroup=""))
        refused(services("stop", name, "user"), "control group of harmless")
        assert not fake.changes()
    for n, state in enumerate(("exited", "auto-restart"), 1):       # nothing of it runs
        fake.systemctl(unit("harmless.service", ControlGroup="", SubState=state))
        assert services("stop", "harmless", "user")["status"] == "confirmed" and len(fake.changes()) == n


def test_a_box_that_hides_our_own_unit_refuses_to_stop(fake, proc):
    proc.add(os.getpid(), 51, "/../..", "/usr/bin/python3")
    fake.systemctl(unit("harmless.service"))
    refused(services("stop", "harmless", "user"), "cannot be told")
    assert not fake.changes()


@pytest.mark.parametrize("way", ["RequiredBy", "BoundBy", "ConsistsOf", "PropagatesStopTo", "Triggers"])
def test_a_unit_whose_stop_reaches_the_session(fake, proc, way):
    middle = {"Names": "middle.service"} if way == "Triggers" else {"RequiredBy": SHELL}
    first = unit("harmless.socket", **{way: SHELL if way == "Triggers" else "middle.service"})
    fake.systemctl(first, unit("middle.service", False, **{k: v for k, v in middle.items() if k != "Names"}),
                   unit(SHELL, slice_="session.slice"))
    refused(services("stop", "harmless.socket", "user"), SHELL)
    assert not fake.changes()


def test_groups_of_units_are_refused(fake, proc):
    for name in ("app.slice", "basic.target", "graphical-session.target"):
        fake.systemctl(unit(name))
        refused(services("stop", name, "user"), "a group of units")
    assert not fake.changes()


@pytest.mark.parametrize("key", ["FailureAction", "SuccessAction", "StartLimitAction", "JobTimeoutAction"])
def test_a_unit_whose_end_is_the_end_of_the_session(fake, proc, key):
    fake.systemctl(unit("harmless.service", **{key: "exit"}))
    refused(services("stop", "harmless", "user"), key)
    assert not fake.changes()


@pytest.mark.parametrize("first, others", [
    (unit("a.service", False, Conflicts=SHELL), [unit(SHELL)]),
    (unit("a.service", False, ConflictedBy=SHELL), [unit(SHELL)]),
    (unit("a.service", False, Wants="b.service"), [unit("b.service", False, Conflicts=SHELL), unit(SHELL)]),
    (unit("a.service", False, Requires="exit.target"), [unit("exit.target", False)]),
    (unit("gnome-session-restart-dbus.service", False), []),
    (unit("a.service", False, ExecStart="{ path=/usr/bin/systemctl ; argv[]=systemctl --user exit ; }"), []),
])
def test_a_start_that_would_end_the_session(fake, proc, first, others):
    fake.systemctl(first, *others)
    refused(services("start", first["Names"], "user"))
    assert not fake.changes()


@pytest.mark.parametrize("name", ["gnome-session-x.service", "systemd-exit.service", "org.gnome.shell-disable-x.service",
                                  "exit.target", "shutdown.target"])
def test_a_start_that_pulls_in_an_end(fake, proc, name):
    fake.systemctl(unit("a.service", False, OnSuccess=name), unit(name, False))
    refused(services("start", "a", "user"), name)
    assert not fake.changes()


@pytest.mark.parametrize("way", ["Requires", "Wants", "BindsTo", "Upholds", "OnSuccess", "OnFailure"])
def test_every_way_to_pull_in_a_unit_is_followed(fake, proc, way):
    fake.systemctl(unit("a.service", False, **{way: "b.service"}), unit("b.service", False, Conflicts=SHELL), unit(SHELL))
    refused(services("start", "a", "user"), SHELL)
    assert not fake.changes()


@pytest.mark.parametrize("program", ["systemctl", "loginctl", "gnome-session-ctl", "gnome-session-quit", "shutdown",
                                     "reboot", "poweroff", "halt"])
def test_a_start_that_runs_an_end(fake, proc, program):
    fake.systemctl(unit("a.service", False, ExecStart=f"{{ path=/usr/bin/{program} ; argv[]=x ; ignore_errors=no }}"))
    refused(services("start", "a", "user"), program)
    assert not fake.changes()


@pytest.mark.parametrize("action", ["start", "stop", "restart"])
def test_system_units_are_read_only(fake, proc, action):
    fake.systemctl(unit("ssh.service", slice_="system.slice"))
    refused(services(action, "ssh", "system"), "read only")
    assert not fake.calls()
    assert services("status", "ssh", "system")["active"] == "active"
    assert "--system" in fake.calls()[0]


def test_other_units_are_started_and_stopped(fake, proc):
    """The guard is not a wall: the same fakes let a unit through that carries nothing."""
    fake.systemctl(unit("mine.service", Conflicts="shutdown.target", TriggeredBy="mine.timer"),
                   unit("shutdown.target", False), unit(SHELL))
    for action, state in (("stop", "inactive"), ("start", "active"), ("restart", "active")):
        r = services(action, "mine", "user")
        assert r["status"] == "confirmed" and r["active"] == state, r
    assert [c[-3:] for c in fake.changes()] == [[a, "--", "mine.service"] for a in ("stop", "start", "restart")]
    assert all("--no-ask-password" in c for c in fake.calls())


# ---- processes

@pytest.fixture
def victim(proc, monkeypatch):
    """A process of ours that `end` is aimed at while the fake /proc says that it is something else."""
    sent = []
    monkeypatch.setattr(system_processes, "_signal", sent.append)
    monkeypatch.setattr(system_processes, "END_S", 0.1)
    p = subprocess.Popen(["/usr/bin/sleep", "300"])

    def end(parent=50, group=f"{USER}/app.slice/some.scope", exe="/usr/bin/sleep", **more):
        proc.add(p.pid, parent, group, exe, **more)
        return processes("", "cpu", 20, f"{p.pid}:{procs.stat_of(p.pid)[2]}"), sent
    yield end
    p.kill()
    p.wait()


def test_an_ordinary_process_gets_the_signal(victim):
    answer, sent = victim()
    assert len(sent) == 1 and answer["status"] == "unverified" and "still runs" in answer["reason"]


@pytest.mark.parametrize("what, word", [
    ({"group": f"{USER}/init.scope", "exe": "/usr/bin/x"}, "service manager"),
    ({"exe": "/usr/lib/systemd/systemd"}, "service manager"),
    ({"group": f"{USER}/session.slice/{SHELL}", "exe": "/usr/bin/x"}, "session"),
    ({"group": f"{USER}/app.slice/{SHELL}", "exe": "/usr/bin/x"}, "desktop shell"),
    ({"group": f"{USER}/app.slice/ccbridge-board.service"}, "ccbridge"),
    ({"exe": "/usr/bin/gnome-shell"}, "desktop shell"),
    ({"exe": "/usr/bin/gnome-shell (deleted)"}, "desktop shell"),
    ({"exe": "/usr/bin/dbus-daemon"}, "session bus"), ({"exe": "/usr/bin/pipewire"}, "sound server"),
    ({"exe": "/usr/bin/wireplumber"}, "sound server"), ({"exe": "/usr/libexec/xdg-desktop-portal"}, "portal"),
    ({"exe": "/usr/bin/gnome-keyring-daemon"}, "keyring"), ({"exe": "/usr/libexec/gnome-session-binary"}, "session"),
    ({"exe": "/usr/bin/Xwayland"}, "desktop shell"), ({"exe": None}, "cannot be read"),
    ({"uid": 0}, "does not belong"), ({"uids": [os.getuid(), 0, 0, 0]}, "does not belong"),
    ({"group": "/"}, "cannot be told"), ({"group": "/../x.scope"}, "cannot be told"),
    ({"group": "/system.slice/x.service"}, "system service"),
    ({"group": "/user.slice/user-1.slice/session-3.scope", "parent": 60}, "first process of a login"),
    ({"argv": ["python3", "-m", "ccbridge.serve"]}, "ccbridge"),
])
def test_processes_of_the_session_are_refused(proc, victim, what, word):
    proc.add(60, 1, "/user.slice/user-1.slice/session-3.scope", None, uid=0)
    answer, sent = victim(**what)
    refused(answer, word)
    assert not sent


@pytest.mark.parametrize("name", [
    "systemd-executor", "gdm-wayland-session", "dbus-broker-launch", "pipewire-pulse", "pulseaudio",
    "xdg-desktop-portal-gnome", "xdg-document-portal", "xdg-permission-store", "gcr-ssh-agent", "ssh-agent",
    "gpg-agent", "polkit-mate-authentication-agent-1", "pkexec", "ccbridge"])
def test_other_programs_of_the_session_are_refused(victim, name):
    answer, sent = victim(exe="/usr/libexec/" + name)
    refused(answer, name)
    assert not sent


BOARD = f"{USER}/app.slice/ccbridge-board.service"


def test_in_a_unit_of_ccbridge_only_what_the_caller_started(proc, victim):
    """51 started this server; 50 is the user's service manager; 61 is a pane of somebody else."""
    proc.add(61, 50, BOARD, "/usr/bin/bash")
    proc.add(62, 51, BOARD, "/usr/bin/bash")
    for parent in (50, 61):
        answer, sent = victim(parent, BOARD)
        refused(answer, "ccbridge")
        assert not sent
    for more in ({"exe": "/usr/bin/gnome-shell"}, {"argv": ["python3", "-m", "ccbridge.serve"]}, {"uid": 0}):
        answer, sent = victim(51, BOARD, **more)
        refused(answer)
        assert not sent
    answer, sent = victim(51, f"{USER}/session.slice/{SHELL}")                # the exception is for ccbridge's units only
    refused(answer)
    assert not sent
    for count, parent in enumerate((51, 62), 1):
        answer, sent = victim(parent, BOARD)
        assert len(sent) == count and answer["status"] == "unverified", answer


@pytest.mark.parametrize("starter", [{"exe": "/usr/bin/bash", "argv": ["python3", "/x/ccbridge", "serve"]},
                                     {"exe": "/usr/lib/systemd/systemd"}, {"exe": None}])
def test_the_children_of_ccbridge_itself_are_not_the_callers(proc, victim, starter):
    proc.add(51, 50, BOARD, **starter)
    answer, sent = victim(51, BOARD)
    refused(answer, "ccbridge")
    assert not sent


def test_a_title_does_not_make_a_process_harmless_or_protected(victim):
    answer, sent = victim(exe="/usr/bin/gnome-shell", argv=["/usr/bin/sleep", "300"])
    refused(answer, "desktop shell")
    assert not sent
    answer, sent = victim(argv=["/usr/bin/gnome-shell"])
    assert len(sent) == 1


def test_the_server_its_parents_and_process_1(monkeypatch):
    """On the real /proc, with a signal function that only writes down."""
    sent = []
    monkeypatch.setattr(system_processes, "_signal", sent.append)
    monkeypatch.setattr(system_processes, "END_S", 0.1)
    for pid, word in ((os.getpid(), "its parents"), (os.getppid(), "its parents"), (1, "process 1")):
        refused(processes("", "cpu", 20, f"{pid}:{procs.stat_of(pid)[2]}"), word)
    assert not sent


def test_another_start_time_is_another_process(victim):
    answer, sent = victim()
    sent.clear()
    pid = answer["pid"]
    refused(processes("", "cpu", 20, f"{pid}:{procs.stat_of(pid)[2] + 1}"), "no process")
    for text in (str(pid), f"{pid}:", f"-{pid}:1", f"{pid}:1:1", "0:1", "x:1", f"{pid} :1", "9" * 30 + ":1"):
        refused(processes("", "cpu", 20, text), "end must")
    assert not sent


# ---- settings

LOCKED = [
    ("org.gnome.desktop.screensaver", "lock-enabled"), ("com.canonical.unity.desktop.screensaver", "lock-enabled"),
    ("org.gnome.desktop.session", "idle-delay"), ("org.gnome.SessionManager", "logout-prompt"),
    ("org.gnome.desktop.lockdown", "disable-lock-screen"), ("org.gnome.login-screen", "banner-message-text"),
    ("org.gnome.desktop.break-reminders.eyesight", "lock-screen"), ("org.gnome.desktop.notifications",
                                                                    "show-in-lock-screen"),
    ("org.gnome.desktop.screen-time-limits", "daily-limit-enabled"),
    ("org.gnome.settings-daemon.peripherals.smartcard", "removal-action"),
    ("org.gnome.settings-daemon.plugins.power", "sleep-inactive-ac-type"),
    ("org.gnome.settings-daemon.plugins.power", "lid-close-ac-action"),
    ("org.gnome.settings-daemon.plugins.power", "power-button-action"),
    ("org.gnome.desktop.privacy", "usb-protection-level"), ("org.gnome.desktop.remote-desktop.rdp", "enable"),
    ("org.gnome.Vino", "enabled"), ("org.gnome.settings-daemon.plugins.sharing", "active"),
    ("org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings"),
    ("org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/x/y/", "binding"),
    ("org.gnome.settings-daemon.plugins.media-keys", "screensaver"),
    ("org.gnome.settings-daemon.plugins.media-keys", "logout"),
    ("org.gnome.desktop.default-applications.terminal", "exec-arg"), ("org.gnome.desktop.default-applications", "x"),
    ("org.gnome.desktop.media-handling", "autorun-never"), ("org.gnome.desktop.thumbnailers", "disable"),
    ("org.gnome.desktop.a11y.applications", "screen-reader-enabled"), ("org.gnome.shell", "enabled-extensions"),
    ("org.gnome.shell", "development-tools"), ("org.gnome.shell", "looking-glass-history"),
    ("org.gnome.desktop.interface", "toolkit-accessibility"), ("org.gnome.Ptyxis.Profile:/a/", "custom-command"),
    ("org.example.any", "exec"), ("org.gnome.system.proxy", "mode"), ("org.gnome.crypto.pgp", "x"),
    ("org.gnome.seahorse", "x"), ("org.example.keyring", "x"), ("org.example.polkit", "x"),
    ("org.example.PolicyKit", "x"),
    # another schema that is put at the place of a refused one
    ("org.example.free:/org/gnome/desktop/screensaver/", "lock-enabled"),
    ("org.example.alias", "x"),
    ("org.example.free:/org/gnome/gnome-session/", "x"), ("org.example.free:/org/gnome/desktop/applications/x/", "x"),
    ("org.example.free:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/", "binding"),
]
GSETTINGS = """
import sys
open({log!r}, "a").write(repr(sys.argv[1:]) + "\\n")
if sys.argv[1] == "list-schemas":
    print("org.example.alias /org/gnome/desktop/lockdown/")
else:
    print("true")
"""


@pytest.mark.parametrize("schema, key", LOCKED)
def test_settings_that_open_the_machine_or_start_programs(fake, schema, key):
    fake.add("gsettings", GSETTINGS.format(log=str(fake.log)))
    refused(settings("set", schema, key, "true"))
    assert "'set'" not in (fake.log.read_text() if fake.log.exists() else "")
    assert settings("get", schema, key, "")["ok"]      # reading is allowed


def test_every_line_of_the_table_has_a_reason_and_is_needed(monkeypatch):
    paths = {"org.example.alias": "/org/gnome/desktop/lockdown/"}

    def reasons():
        return [why_not_set(s.partition(":")[0], s.partition(":")[2] or paths.get(s, ""), k) for s, k in LOCKED]
    assert all(why and why == why.strip() for _s, _k, why in REFUSED) and all(reasons())
    for line in REFUSED:
        monkeypatch.setattr(system_settings, "REFUSED", [x for x in REFUSED if x is not line])
        assert not all(reasons()), f"no test needs the line {line}"


def test_ordinary_settings_are_not_in_the_table():
    for schema, key in (("org.gnome.desktop.interface", "color-scheme"), ("org.gnome.desktop.sound", "event-sounds"),
                        ("org.gnome.settings-daemon.plugins.color", "night-light-enabled"),
                        ("org.gnome.settings-daemon.plugins.media-keys", "volume-up"),
                        ("org.gnome.desktop.notifications", "show-banners"), ("org.gnome.shell", "favorite-apps")):
        assert why_not_set(schema, "/" + schema.replace(".", "/") + "/", key) is None


def test_only_the_fixed_folders_are_searched_for_programs():
    assert system_run.FOLDERS == ("/usr/bin", "/bin")
