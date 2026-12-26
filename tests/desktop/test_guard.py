"""The guard refuses every address that is not the hidden session's. Folders and strings only: nothing connects."""
import os
import stat

import pytest

from labhand.desktop import guard

UID = os.getuid()
REAL = {"XDG_RUNTIME_DIR": f"/run/user/{UID}", "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{UID}/bus",
        "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/run/dbus/system_bus_socket", "WAYLAND_DISPLAY": "wayland-0",
        "HOME": "/home/user", "XDG_CONFIG_HOME": "/home/user/.config", "PULSE_SERVER": f"unix:/run/user/{UID}/pulse",
        "DISPLAY": ":0", "XAUTHORITY": f"/run/user/{UID}/.xauth", "SSH_AUTH_SOCK": f"/run/user/{UID}/keyring/ssh",
        "AT_SPI_BUS_ADDRESS": f"unix:path=/run/user/{UID}/at-spi/bus", "PIPEWIRE_REMOTE": "pipewire-0",
        "GNOME_KEYRING_CONTROL": f"/run/user/{UID}/keyring", guard.MARK: ""}


@pytest.fixture
def hidden(tmp_path):
    """(state, environment) of a session whose folders exist."""
    base = os.path.realpath(tmp_path) + f"/{guard.FOLDER}/s-abcd1234"
    os.makedirs(base + "/run")
    for folder in (os.path.dirname(base), base, base + "/run"):
        os.chmod(folder, 0o700)
    state = guard.new_state(base)
    return state, guard.environment(state)


def refused(state, env):
    with pytest.raises(guard.Refused):
        guard.check(state, env)


def test_the_hidden_session_passes(hidden):
    guard.check(*hidden)


@pytest.mark.parametrize("name", REAL)
def test_each_real_value_alone_is_refused(hidden, name):
    state, env = hidden
    refused(state, {**env, name: REAL[name]})


@pytest.mark.parametrize("name", ["XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS", "HOME",
                                  "WAYLAND_DISPLAY", "PULSE_SERVER", guard.MARK])
def test_a_missing_value_is_refused(hidden, name):
    """Without it a program falls back to the address of the real session."""
    state, env = hidden
    refused(state, {k: v for k, v in env.items() if k != name})


def test_the_whole_real_environment_is_refused(hidden):
    state, env = hidden
    refused(state, {**env, **REAL})
    refused(state, dict(os.environ))


@pytest.mark.parametrize("name, value", [
    ("bus", REAL["DBUS_SESSION_BUS_ADDRESS"]), ("system_bus", REAL["DBUS_SYSTEM_BUS_ADDRESS"]),
    ("runtime_dir", REAL["XDG_RUNTIME_DIR"]), ("wayland_display", "wayland-0"), ("id", "s-other000"),
    ("base", REAL["XDG_RUNTIME_DIR"]), ("base", None)])
def test_a_state_that_names_another_session_is_refused(hidden, name, value):
    state, env = hidden
    refused({**state, name: value}, env)


def test_folders_open_to_others_or_leading_elsewhere_are_refused(hidden, tmp_path):
    state, env = hidden
    for folder in (state["runtime_dir"], state["base"], os.path.dirname(state["base"])):
        os.chmod(folder, 0o750)
        refused(state, env)
        os.chmod(folder, 0o700)
    guard.check(state, env)
    os.rename(state["base"], tmp_path / "elsewhere")
    os.symlink(tmp_path / "elsewhere", state["base"])
    refused(state, env)


@pytest.mark.parametrize("address", [
    REAL["AT_SPI_BUS_ADDRESS"], REAL["DBUS_SESSION_BUS_ADDRESS"], "", None, "tcp:host=localhost,port=1",
    "unix:abstract=/tmp/x", "HERE/run/at-spi/bus", "unix:path=HERE/run/at-spi/bus;" + REAL["AT_SPI_BUS_ADDRESS"],
    "unix:path=HERE/run/../../../bus", "unix:path=HERE/runner/bus", "unix:path=HERE/run/link",
    # GDBus decodes %2e and takes the last of two equal keys: each of these would connect outside
    "unix:path=HERE/run/%2e%2e/%2e%2e/%2e%2e/bus", "unix:path=HERE/run/x,path=/run/bus",
    "unix:path=HERE/run/x,guid=01,path=/run/bus", "unix:path=HERE/run/x,guid=01,guid=02",
    "unix:path=HERE/run/x,abstract=/run/bus", "unix:guid=01,path=HERE/run/x", "unix:path=HERE/run/x,guid=0g",
    "unix:path=HERE/run/x,", "unix:path=HERE/run/x\n", "UNIX:path=HERE/run/x"])
def test_an_accessibility_bus_elsewhere_is_refused(hidden, address):
    state, _ = hidden
    os.symlink("/run/bus", state["runtime_dir"] + "/link")
    with pytest.raises(guard.Refused):
        guard.check_address(state, address and address.replace("HERE", state["base"]))


def test_the_sessions_own_accessibility_bus_passes(hidden):
    state, _ = hidden
    address = f"unix:path={state['runtime_dir']}/at-spi/bus,guid=0123"
    assert guard.check_address(state, address) == address


@pytest.mark.parametrize("name", ["%2e%2e", "a,path=", "a;b", "a b"])
def test_a_folder_that_a_bus_address_would_change_is_refused(short, name):
    (short / name).mkdir()
    with pytest.raises(guard.Refused, match="characters"):
        guard.root_folder({"XDG_RUNTIME_DIR": str(short / name)})
    with pytest.raises(guard.Refused):
        guard.check_base(os.path.realpath(short / name) + f"/{guard.FOLDER}/s-abcd1234")


def test_the_environment_is_built_from_nothing(hidden, monkeypatch):
    for name, value in {**REAL, "MY_TOKEN": "secret"}.items():
        monkeypatch.setenv(name, value)
    env = guard.environment(hidden[0])
    assert not set(env) & set(guard.FORBIDDEN) and "MY_TOKEN" not in env
    assert not set(env.values()) & {v for v in REAL.values() if v}


def test_the_folder_of_the_sessions(short):
    state_home, run = short / "state", short / "run"
    run.mkdir()
    root = guard.root_folder({"XDG_RUNTIME_DIR": str(run), "XDG_STATE_HOME": str(state_home)})
    assert root == os.path.realpath(run) + "/labhand-desktop" and stat.S_IMODE(os.stat(root).st_mode) == 0o700
    assert guard.root_folder({"XDG_STATE_HOME": str(state_home)}).startswith(os.path.realpath(state_home))
    os.chmod(root, 0o755)
    with pytest.raises(guard.Refused):
        guard.root_folder({"XDG_RUNTIME_DIR": str(run)})
    (short / ("x" * 80)).mkdir()
    with pytest.raises(guard.Refused, match="too long"):
        guard.root_folder({"XDG_RUNTIME_DIR": str(short / ("x" * 80))})
