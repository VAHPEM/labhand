"""Tests of labhand-desktop. Those with a real hidden session take the `runtime` fixture and skip, with the reason,
where GNOME or the system Python's gi is missing. They give the server a runtime folder of their own."""
import os
import pathlib
import shutil
import subprocess
import tempfile

import pytest

from client import Server


@pytest.fixture(scope="session")
def _gi():
    try:
        r = subprocess.run(["/usr/bin/python3", "-c", "import gi; gi.require_version('Gtk', '4.0')"],
                           capture_output=True, timeout=60)
    except OSError as e:
        pytest.skip(f"no system Python: {e}")
    if r.returncode:
        pytest.skip("the system's Python has no gi with GTK 4")


@pytest.fixture(scope="session")
def _gnome(_gi):
    pytest.importorskip("mcp")
    for program in ("gnome-shell", "dbus-daemon", "pipewire", "wireplumber"):
        if not os.access("/usr/bin/" + program, os.X_OK):
            pytest.skip(f"/usr/bin/{program} is not installed")


@pytest.fixture
def short():
    """A folder with a short path: the server refuses one that leaves no room for the names of sockets."""
    folder = tempfile.mkdtemp(prefix="lht-", dir="/tmp")
    yield pathlib.Path(folder)
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="module")
def runtime(_gnome):
    parent = os.environ.get("XDG_RUNTIME_DIR")
    folder = tempfile.mkdtemp(prefix="lht-", dir=parent if parent and os.path.isdir(parent) else None)
    yield pathlib.Path(folder)
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def server(runtime):
    with Server(runtime) as s:
        yield s


@pytest.fixture(scope="module")
def shared(runtime):
    """One server with a running session for the tests of a module."""
    with Server(runtime) as s:
        assert s.call("desktop_start")["status"] == "confirmed"
        yield s
