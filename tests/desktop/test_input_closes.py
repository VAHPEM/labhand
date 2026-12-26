"""Without GNOME: the server leaves with its client, also under an SDK that would go on (mcp 1.7 does)."""
import socket
import subprocess
import sys

import pytest

pytest.importorskip("mcp")

from client import ROOT  # noqa: E402

DEAF = """
import time
from labhand.desktop import server
def run():
    print("up", flush=True)
    time.sleep(900)
server.LEAVE_S = 0
setattr(getattr(server, "mcp"), "run", run)
server.main()
"""


@pytest.mark.parametrize("kind", ["pipe", "socket"])
def test_the_server_leaves_with_its_input(kind):
    ours, theirs = socket.socketpair() if kind == "socket" else (None, subprocess.PIPE)
    p = subprocess.Popen([sys.executable, "-c", DEAF], cwd=ROOT, stdin=theirs, stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline() == b"up\n"
        with pytest.raises(subprocess.TimeoutExpired):     # not before
            p.wait(0.3)
        if ours:
            theirs.close()
        (ours or p.stdin).close()
        assert p.wait(20) == 0
    finally:
        p.kill()
        p.wait()
        p.stdout.close()
