"""The system tools over MCP on this machine. The real session is only read. What is changed is ours: a transient unit
with a name of its own, the process in it, and settings in a key file. No sound is changed and no notification shown."""
import ast
import json
import os
import secrets
import subprocess
import sys

import pytest

pytest.importorskip("mcp")

from client import ROOT, Server, start_time, until  # noqa: E402
from test_answers import TOOLS  # noqa: E402

SYSTEM = {"sys_notify": {"title", "body", "urgency"}, "sys_audio": {"action", "target", "value"},
          "sys_services": {"action", "unit", "scope"}, "sys_processes": {"name", "sort", "limit", "end"},
          "sys_journal": {"unit", "since", "priority", "text", "lines", "scope"},
          "sys_settings": {"action", "schema", "key", "value"}}
INTERFACE = "org.gnome.desktop.interface"


def listed(server):
    return {t["name"]: t for t in server.request("tools/list", {})["tools"]}


def refused(answer, word):
    assert answer["ok"] is False and answer["status"] == "refused" and word in answer["reason"], answer


@pytest.fixture(scope="module")
def real():
    """The runtime folder of the user's own session."""
    folder = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if not os.path.exists(folder + "/bus"):
        pytest.skip("there is no user session bus")
    if subprocess.run(["systemctl", "--user", "show", "--property=Version"], capture_output=True, timeout=30).returncode:
        pytest.skip("there is no systemd user manager")
    return folder


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return tmp_path_factory.mktemp("config")


@pytest.fixture(scope="module")
def system(real, store):
    with Server(real, "--system", DBUS_SESSION_BUS_ADDRESS=f"unix:path={real}/bus", PIPEWIRE_REMOTE="pipewire-0",
                GSETTINGS_BACKEND="keyfile", XDG_CONFIG_HOME=str(store),
                DBUS_SYSTEM_BUS_ADDRESS="unix:path=/run/dbus/system_bus_socket") as s:
        yield s


@pytest.fixture
def mine(real):
    """A unit of ours, not running. Its timer, far away, is what keeps systemd from forgetting it."""
    name = f"labhand-test-{secrets.token_hex(6)}"
    subprocess.run(["systemd-run", "--user", "--quiet", "--on-active=1d", f"--unit={name}", "/usr/bin/sleep", "600"],
                   check=True, timeout=30)
    yield name
    subprocess.run(["systemctl", "--user", "stop", f"{name}.timer", f"{name}.service"], timeout=30, capture_output=True)


def test_without_the_option_the_tools_do_not_exist(short):
    with Server(short) as s:
        assert set(listed(s)) == set(TOOLS)
        for name in SYSTEM:
            line = _raw(s, s.post("tools/call", {"name": name, "arguments": {}}))
            assert "error" in line or line["result"].get("isError"), line
            assert "nknown tool" in json.dumps(line), line


def _raw(server, n):
    while True:
        while b"\n" not in server.buffer:
            server.buffer += os.read(server.p.stdout.fileno(), 65536)
        line, server.buffer = server.buffer.split(b"\n", 1)
        message = json.loads(line)
        if message.get("id") == n:
            return message


def test_with_the_option_there_are_six_more(short):
    with Server(short) as plain, Server(short, "--system") as s:
        without, tools = listed(plain), listed(s)
    assert {n: tools[n] for n in without} == without                       # the others are the same, word for word
    new = {n: t for n, t in tools.items() if n not in without}
    assert {n: set(t["inputSchema"]["properties"]) for n, t in new.items()} == SYSTEM
    for name, t in new.items():
        reads = name == "sys_journal"
        assert t["_meta"] == {"io.mast/channel": "untrusted", "io.mast/consequential": not reads}, name
        assert (t["annotations"]["readOnlyHint"], t["annotations"]["destructiveHint"]) == (reads, not reads), name
        assert 40 < len(t["description"]) < 300, name


def test_another_option_is_an_error():
    r = subprocess.run([sys.executable, "-m", "labhand.desktop", "--sys"], cwd=ROOT, capture_output=True, timeout=60)
    assert r.returncode == 2 and b"--sys" in r.stderr


def test_the_machine_is_read(system):
    calls = [("sys_services", {}), ("sys_services", {"scope": "system"}), ("sys_processes", {}),
             ("sys_processes", {"sort": "memory", "limit": 3}), ("sys_journal", {}),
             ("sys_settings", {"action": "list", "schema": INTERFACE})]
    for name, arguments in calls:
        r = system.call(name, **arguments)
        assert r["ok"] and len(json.dumps(r, ensure_ascii=False)) < 3000, (name, r)
    if os.access("/usr/bin/wpctl", os.X_OK):
        r = system.call("sys_audio")
        assert r["ok"] or "PipeWire" in r["reason"], r


def test_a_service_is_started_restarted_and_stopped(system, mine):
    def pid():
        return int(subprocess.run(["systemctl", "--user", "show", "--value", "--property=MainPID", f"{mine}.service"],
                                  capture_output=True, text=True, timeout=30).stdout)
    assert system.call("sys_services", action="status", unit=mine)["active"] == "inactive"
    r = system.call("sys_services", action="start", unit=mine)
    assert r["status"] == "confirmed" and r["was"] == "inactive" and r["pid"] == pid() > 0, r
    first = r["pid"]
    r = system.call("sys_services", action="restart", unit=f"{mine}.service")
    assert r["status"] == "confirmed" and r["pid"] == pid() != first, r
    assert any(mine in x for x in system.call("sys_services", unit=mine)["units"])
    assert until(lambda: system.call("sys_journal", unit=mine, since="10m")["lines"], 20)
    r = system.call("sys_services", action="stop", unit=mine)
    assert r["status"] == "confirmed" and r["was"] == "active" and r["active"] in ("inactive", "failed") and not pid(), r


def test_a_process_is_ended(system, mine):
    pid = system.call("sys_services", action="start", unit=mine)["pid"]
    lines = system.call("sys_processes", name="sleep", limit=200)["processes"]
    handle = next(x.split()[0] for x in lines if x.startswith(f"{pid}:"))
    assert handle == f"{pid}:{start_time(pid)}"
    refused(system.call("sys_processes", end=f"{pid}:{start_time(pid) + 1}"), "no process")
    assert start_time(pid)
    r = system.call("sys_processes", end=handle)
    assert r["status"] == "confirmed" and not start_time(pid), r
    refused(system.call("sys_processes", end=handle), "no process")


def test_a_setting_is_checked_set_and_read_back(system, store):
    if not os.access("/usr/bin/gsettings", os.X_OK) or not system.call(
            "sys_settings", action="get", schema=INTERFACE, key="text-scaling-factor")["ok"]:
        pytest.skip("no GNOME settings here")

    def own(key):
        env = {**os.environ, "GSETTINGS_BACKEND": "keyfile", "XDG_CONFIG_HOME": str(store)}
        return subprocess.run(["gsettings", "get", INTERFACE, key], env=env, capture_output=True, text=True).stdout.strip()

    def put(key, value):
        return system.call("sys_settings", action="set", schema=INTERFACE, key=key, value=value)
    before = own("text-scaling-factor")
    r = put("text-scaling-factor", "1.25")
    assert r["status"] == "confirmed" and (r["old"], r["value"]) == (before, "1.25") == (before, own("text-scaling-factor"))
    for key, value, word in (("text-scaling-factor", "99", "range d 0.5 3.0"), ("text-scaling-factor", "big", "range d"),
                             ("color-scheme", "purple", "'prefer-dark'"), ("no-such-key", "1", "No such key")):
        refused(put(key, value), word)
    assert own("text-scaling-factor") == "1.25"
    r = put("color-scheme", "prefer-dark")                                  # GLib writes it with its quotes
    assert r["status"] == "confirmed" and r["value"] == "'prefer-dark'" == own("color-scheme")
    assert put("text-scaling-factor", before)["value"] == before == own("text-scaling-factor")
    refused(system.call("sys_settings", action="set", schema="org.gnome.desktop.screensaver", key="lock-enabled",
                        value="false"), "locks or opens")


SERVER = """
import gi, sys
from gi.repository import Gio, GLib
X = '''<node><interface name="org.freedesktop.Notifications"><method name="Notify"><arg type="s" direction="in"/>
<arg type="u" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/>
<arg type="as" direction="in"/><arg type="a{sv}" direction="in"/><arg type="i" direction="in"/>
<arg type="u" direction="out"/></method></interface></node>'''
def call(c, sender, path, iface, method, args, reply):
    print(repr(args.unpack()), flush=True)
    reply.return_value(GLib.Variant("(u)", (41,)))
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
bus.register_object("/org/freedesktop/Notifications", Gio.DBusNodeInfo.new_for_xml(X).interfaces[0], call)
Gio.bus_own_name_on_connection(bus, "org.freedesktop.Notifications", 0, lambda *a: print("ready", flush=True), None)
GLib.MainLoop().run()
"""


@pytest.fixture
def bus(short):
    """(address, environment) of a session bus of our own, with a home of its own. The user sees nothing of it."""
    home = short / "home"                  # not the runtime folder: dconf keeps a file of the same name in both
    home.mkdir()
    env = {"PATH": "/usr/bin:/bin", "DBUS_SESSION_BUS_ADDRESS": f"unix:path={short}/bus", "XDG_RUNTIME_DIR": str(short),
           **{k: str(home) for k in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")}}
    p = subprocess.Popen(["dbus-daemon", "--session", "--nofork", f"--address=unix:path={short}/bus", "--print-address"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
    assert p.stdout.readline()
    yield env
    p.kill()
    p.wait()
    p.stdout.close()


def test_a_notification_arrives_word_for_word(_gi, short, bus):
    shown = subprocess.Popen(["/usr/bin/python3", "-c", SERVER], stdout=subprocess.PIPE, text=True, env=bus)
    try:
        assert shown.stdout.readline() == "ready\n"
        with Server(short, "--system", **bus) as s:
            title, body = "It's \\ \"x\" <b> -1 ü", "one\n'two' <b>&\\n"
            r = s.call("sys_notify", title=title, body=body, urgency="critical")
        assert r["status"] == "confirmed" and r["id"] == 41, r
        assert ast.literal_eval(shown.stdout.readline()) == (
            "labhand", 0, "", title, "one\n'two' &lt;b&gt;&amp;\\n", [], {"urgency": 2}, -1)
    finally:
        shown.kill()
        shown.wait()
        shown.stdout.close()


def test_a_setting_goes_through_dconf(short, bus):
    """The store that GNOME really uses, in a home of our own."""
    if not os.path.exists("/usr/libexec/dconf-service"):
        pytest.skip("no dconf service")
    with Server(short, "--system", **bus) as s:
        r = s.call("sys_settings", action="set", schema=INTERFACE, key="text-scaling-factor", value="1.5")
        assert r["status"] == "confirmed" and r["old"] != r["value"] == "1.5", r
        assert (short / "home/dconf/user").stat().st_size                    # it is in our store, not in the user's
        assert s.call("sys_settings", action="get", schema=INTERFACE, key="text-scaling-factor")["value"] == "1.5"
