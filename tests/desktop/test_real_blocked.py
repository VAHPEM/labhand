"""No test reaches the session of the user who is logged in here, and what the options --real and --real-only offer."""
import json
import os
import subprocess
import sys

import pytest

pytest.importorskip("mcp")

from client import ROOT, Server  # noqa: E402
from real_kit import PYTHON  # noqa: E402
from test_answers import NEEDED, TOOLS  # noqa: E402

from labhand.desktop import guard, real, real_target  # noqa: E402

BLOCKED = "blocked in a test run"
RUN = f"/run/user/{os.getuid()}"


def test_every_way_to_the_users_own_session_is_blocked(_gi):
    assert os.environ[real_target.BLOCK]
    with pytest.raises(guard.Refused, match=BLOCKED):
        real_target.users_own()
    # a socket that is not there: were the block broken, this would still reach nothing
    place = real_target.Target(f"unix:path={RUN}/no-such-bus", RUN, "/nonexistent")
    with pytest.raises(guard.Refused, match=BLOCKED):
        real_target.check_address(place, place.bus, os.environ)
    with pytest.raises(guard.Refused, match="no session bus"):         # it is the block that refused
        real_target.check_address(place, place.bus, {})
    out = subprocess.run([PYTHON, str(ROOT / "labhand/desktop/real_helper.py"), place.told(), "a"], capture_output=True,
                         text=True, timeout=60, stdin=subprocess.DEVNULL,
                         env={"PATH": "/usr/bin", "XDG_RUNTIME_DIR": RUN, real_target.BLOCK: "1"})
    assert BLOCKED in json.loads(out.stdout)["reason"]
    assert BLOCKED in real.Real(lambda: place).key("Left")["reason"]    # the server hands the block on to its helper


def test_the_block_looks_at_the_path_of_the_bus():
    """Also with another runtime folder. The addresses name no socket, except perhaps the user's own bus: nothing connects."""
    for path in (f"{RUN}/bus", f"{RUN}/at-spi/bus_0"):
        place = real_target.Target(f"unix:path={path}", "/run/user", "/nonexistent")
        with pytest.raises(guard.Refused, match=BLOCKED):
            real_target.check_address(place, place.bus, os.environ)
    place = real_target.Target(f"unix:path={RUN}/lht-x/bus", f"{RUN}/lht-x", "/nonexistent")
    with pytest.raises(guard.Refused, match="no session bus"):         # where the hidden sessions of the tests lie
        real_target.check_address(place, place.bus, os.environ)


@pytest.fixture(scope="module", params=["--real", "--real-only"])
def one(request, tmp_path_factory):
    with Server(tmp_path_factory.mktemp("run"), request.param) as s:
        s.only = request.param == "--real-only"
        yield s


@pytest.mark.parametrize("tool", [t for t, a in TOOLS.items() if "screen" in a])
def test_the_server_with_the_option_is_blocked_too(one, tool):
    r = one.call(tool, screen="real", **NEEDED.get(tool, {}))
    offered = tool in real.ONLY
    assert r["status"] == "refused" and (BLOCKED in r["reason"]) == offered, r
    if not offered:                        # what never exists on the real screen
        assert ("no tool" if one.only else "own session" if tool in ("desktop_start", "desktop_stop") else
                "real screen") in r["reason"], r


def test_the_tools_of_each_option(one):
    tools = {t["name"]: set(t["inputSchema"]["properties"]) for t in one.request("tools/list", {})["tools"]}
    if not one.only:
        assert tools == TOOLS
        assert one.call("desktop_status")["running"] is False
        assert "desktop_start" in one.call("ui_tree")["reason"]        # the hidden screen is there as ever
        return
    assert set(tools) == set(real.ONLY) == set(TOOLS) - {"app_open", "desktop_start", "desktop_stop", "ui_read",
                                                        "record_start", "record_stop", "workflow_save", "workflow_run"}
    assert not {"argv", "save_to", "path", "file"} & set().union(*tools.values())
    for name in ("ui_tree", "ui_key", "window_do"):
        r = one.call(name, **NEEDED.get(name, {}))
        assert r["status"] == "refused" and "only the real screen" in r["reason"], r
    assert BLOCKED in one.call("desktop_status")["real"]["reason"]


@pytest.mark.parametrize("options", [["--real-only", "--system"], ["--real", "--real-only"], ["--real-idle", "0"],
                                     ["--rea"], ["--real", "--bus", "x"]])
def test_options_that_do_not_go(options):
    done = subprocess.run([sys.executable, "-m", "labhand.desktop", *options], cwd=ROOT, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)
    assert done.returncode == 2 and "error:" in done.stderr
