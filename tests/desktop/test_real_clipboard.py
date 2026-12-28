"""Reading the user's clipboard from a shell that refuses a read which comes too soon after another one."""
import subprocess

import pytest
from client import ROOT
from real_kit import PYTHON

READS = """import sys, types
sys.path.insert(0, sys.argv[1])
from gi.repository import Gio, GLib
import real_engine
from windows import Refuse
busy, asked = int(sys.argv[2]), []
class Shell:                               # it still ends the last read, so often as told
    def call_with_unix_fd_list_sync(self, name, path, interface, method, body, *_):
        asked.append(body.unpack()[0])
        if len(asked) <= busy:
            raise GLib.Error.new_literal(Gio.dbus_error_quark(), "read in parallel", Gio.DBusError.LIMITS_EXCEEDED)
        r, w = real_engine.os.pipe()
        real_engine.os.write(w, asked[-1].encode())
        real_engine.os.close(w)
        return GLib.Variant("(h)", (0,)), types.SimpleNamespace(get=lambda i: r)
e = real_engine.RealEngine.__new__(real_engine.RealEngine)
e.con, e.session, e.back, e.ours, e.types = Shell(), "/s", None, False, ("text/plain", "text/html")
try:
    kept = e._saved()
    print(kept == {"text/plain": b"text/plain", "text/html": b"text/html"}, len(asked) - busy)
except Refuse as why:
    print("refused:", why)
"""


@pytest.mark.parametrize("busy, said", [(0, "True 2"), (3, "True 2"), (10 ** 6, "refused: the user's clipboard could not")])
def test_a_read_that_comes_too_soon_is_asked_again(_gi, busy, said):
    """Else a paste ended in an error of the bus now and then, and nothing told that nothing had been sent."""
    done = subprocess.run([PYTHON, "-c", READS, str(ROOT / "labhand/desktop"), str(busy)], capture_output=True, text=True,
                          timeout=30)
    assert done.stdout.startswith(said), done
