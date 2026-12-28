"""The user's command labhand-desktop-real, against a home folder of the test's own. GSettings writes there too, into a
plain file and not over a bus."""
import os
import pathlib
import subprocess
import sys

import pytest
from client import ROOT
from real_kit import Rig

from labhand.desktop import guard, real_command, real_target

KEYS = "enabled-extensions", "disabled-extensions"


@pytest.fixture
def home(tmp_path):
    if not os.path.exists("/usr/share/glib-2.0/schemas/org.gnome.shell.gschema.xml"):
        pytest.skip("no GNOME shell here")
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / ".config"),
           "XDG_DATA_HOME": str(tmp_path / ".local/share"), "GSETTINGS_BACKEND": "keyfile"}
    return real_command.Home(str(tmp_path), env)


def ours(folder):
    """Whatever carries our name, in names and in contents."""
    return [str(p) for p in pathlib.Path(folder).rglob("*") if "labhand" in str(p.relative_to(folder)) or
            p.is_file() and b"labhand" in p.read_bytes()]


@pytest.mark.parametrize("others", [[], ["a@b", "c@d"]], ids=["none", "others"])
def test_install_status_remove(home, others):
    if others:
        home._put(KEYS[0], others)
        home._put(KEYS[1], ["x@y", real_command.UUID])
    before = [home.names(k) for k in KEYS]
    assert home.status()[:2] == ["extension: not installed", "enabled: no"]
    assert "log out and in again" in home.install()[0]
    assert home.names(KEYS[0]) == [*others, real_command.UUID] and real_command.UUID not in home.names(KEYS[1])
    assert home.status() == ["extension: installed", "enabled: yes", "running in the shell: no", "halted: no"]
    assert sorted(os.listdir(home.folder)) == ["extension.js", "metadata.json"]
    home.install()                         # a second time changes nothing
    assert home.names(KEYS[0]) == [*others, real_command.UUID]
    with open(home.folder + "/extension.js", "a") as f:
        f.write("//\n")
    assert "another version" in home.status()[0]
    home.halt()                            # its file is ours too
    assert "halted: by the user's command" in home.status() and ours(home.home)
    assert home.resume() == ["the halt is over"] and home.resume() == ["there was no halt"]
    home.remove()
    assert ours(home.home) == []
    assert home.names(KEYS[0]) == before[0] and home.names(KEYS[1]) == [n for n in before[1] if n != real_command.UUID]
    assert len(said := home.remove()) == 1 and said[0].startswith("removed; the running shell forgets it at the next login")


def test_remove_leaves_the_lock_of_a_running_server(home):
    """Else the next server would make a lock of its own, and two would act."""
    first, second = real_target.Lock(home.target), real_target.Lock(home.target)
    assert first.take() == ""
    home.halt()
    assert any("in use by the labhand-desktop server" in line for line in home.remove())
    assert sorted(os.listdir(home.target.folder)) == ["halt", "lock"] and second.take()
    first.free()
    home.resume()
    assert len(home.remove()) == 1 and ours(home.home) == []


def test_remove_never_ends_a_halt(home):
    """Not when no server runs either; it holds over a new install, and only `resume` ends it."""
    home.install()
    home.halt()
    for _ in range(2):
        assert any("`labhand-desktop-real resume` clears it" in line for line in home.remove())
        assert os.listdir(home.target.folder) == ["halt"] and "halted: by the user's command" in home.status()
    assert any("still holds" in line for line in home.install()) and home.target.halted()
    assert home.resume() == ["the halt is over"] and not any("halt is in force" in line for line in home.install())
    assert len(home.remove()) == 1 and ours(home.home) == []


@pytest.mark.parametrize("halted", [True, False])
def test_remove_keeps_the_halt_while_a_server_has_the_screen(home, halted):
    """Else that server would act again, without the user having said so."""
    server = real_target.Lock(home.target)
    assert server.take() == ""
    if halted:
        home.halt()
    said = home.remove()
    assert home.target.halted() == halted and any("labhand-desktop-real resume" in line for line in said) == halted, said
    server.free()


@pytest.fixture
def halted_rig(home, runtime):
    """A session with a server, and the user's command for the same session."""
    with Rig(runtime, False) as rig:
        theirs = real_command.Home(str(rig.stage.home), {**home.env, "XDG_DATA_HOME": str(rig.stage.home / ".local/share")})
        assert theirs.target.folder == rig.target.folder
        yield rig, theirs


def still_halted(rig, theirs):
    theirs.halt()
    said = theirs.remove()
    assert theirs.target.halted() and any("resume` clears it" in line for line in said), said
    r = rig.act("type", "x")
    assert r["status"] == "refused" and "halted" in r["reason"], r
    rig.real.close()
    assert theirs.resume() == ["the halt is over"]
    theirs.remove()
    assert not os.path.exists(theirs.target.folder)


def test_remove_keeps_the_halt_while_a_server_has_no_helper(halted_rig):
    """As after a call that was not answered in time: the server ends its helper and starts another at the next call."""
    rig, theirs = halted_rig
    assert rig.windows() is not None
    rig.real.helper.close(0)
    rig.real.helper = None
    still_halted(rig, theirs)


def test_remove_keeps_the_halt_for_a_server_that_was_not_asked_yet(halted_rig):
    rig, theirs = halted_rig
    assert rig.real.helper is None
    still_halted(rig, theirs)


def test_a_lock_whose_file_was_deleted_is_taken_anew(home):
    first, second = real_target.Lock(home.target), real_target.Lock(home.target)
    assert first.take() == ""
    os.unlink(home.target.folder + "/lock")
    assert second.take() == "" and first.take() != ""


def test_nothing_is_copied_when_the_settings_cannot_be_read(home):
    home.env["XDG_DATA_DIRS"] = home.home              # no schema of the shell there
    with pytest.raises(guard.Refused, match="gsettings"):
        home.install()
    assert not os.path.exists(home.folder)


def test_only_the_user_runs_it():
    """The command itself is blocked in a test run, and no module of the server uses it."""
    done = subprocess.run([sys.executable, "-m", "labhand.desktop.real_command", "status"], cwd=ROOT, capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 1 and "blocked in a test run" in done.stderr
    for path in (ROOT / "labhand/desktop").glob("*.py"):
        if path.name != "real_command.py":
            assert "real_command" not in path.read_text(encoding="utf-8"), path
