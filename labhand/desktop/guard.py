"""What "hidden" means: the folder and environment of a hidden session, and the check that nothing else is used.

Every process of ours that opens a connection calls check() first, and check_address() on any address it was told.
Both compare strings and folders only, so a refusal comes before anything is connected. Standard library only: the
helper inside the session imports this file too.
"""
import os
import re
import stat

FOLDER = "labhand-desktop"
DISPLAY = "lh-wl"
MARK = "LABHAND_HIDDEN"                    # in the environment of every process of a session: its id
_ID = re.compile(r"s-[0-9a-z]{8}")
_PLAIN = re.compile(r"/[A-Za-z0-9_./-]+")   # characters that D-Bus takes as they are in an address
_BUS = re.compile(r"unix:path=(/[A-Za-z0-9_./-]+)(,guid=[0-9a-fA-F]+)?")
MAX_BASE = 70                              # a socket path holds 107 bytes; the session's own need up to 35
# names through which a program finds the user's own session, its screen or its credentials
FORBIDDEN = ("DISPLAY", "XAUTHORITY", "WAYLAND_SOCKET", "AT_SPI_BUS_ADDRESS", "DBUS_STARTER_ADDRESS",
             "PIPEWIRE_REMOTE", "PIPEWIRE_RUNTIME_DIR", "PULSE_COOKIE", "SSH_AUTH_SOCK", "SSH_AGENT_PID",
             "GNOME_KEYRING_CONTROL", "GPG_AGENT_INFO", "KRB5CCNAME", "SESSION_MANAGER", "XDG_SESSION_ID",
             "GNOME_SETUP_DISPLAY", "XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID")


class Refused(Exception):
    """This is not the hidden session, so nothing is connected."""


def new_state(base):
    """The names and addresses of the session whose folder is `base`."""
    run = base + "/run"
    return {"id": os.path.basename(base), "base": base, "runtime_dir": run, "wayland_display": DISPLAY,
            "bus": f"unix:path={run}/bus", "system_bus": f"unix:path={run}/sys"}


def environment(state):
    """The whole environment of a program in the session, built from nothing: what is not here is not inherited."""
    base, run = state["base"], state["runtime_dir"]
    home = base + "/home"
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "SHELL": "/bin/sh", MARK: state["id"],
        "USER": "hidden", "LOGNAME": "hidden", "HOME": home, "TMPDIR": base + "/tmp",
        "XDG_CONFIG_HOME": home + "/.config", "XDG_CACHE_HOME": home + "/.cache",
        "XDG_DATA_HOME": home + "/.local/share", "XDG_STATE_HOME": home + "/.local/state",
        "XDG_DATA_DIRS": "/usr/local/share:/usr/share", "XDG_CONFIG_DIRS": "/etc/xdg", "XDG_RUNTIME_DIR": run,
        "XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": state["wayland_display"],
        "DBUS_SESSION_BUS_ADDRESS": state["bus"], "DBUS_SYSTEM_BUS_ADDRESS": state["system_bus"],
        "PULSE_SERVER": f"unix:{run}/no-pulse", "GVFS_DISABLE_FUSE": "1",
        "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def _bus_path(address):
    """The socket path of an address in the one form a bus of ours has, else None. The D-Bus library decodes %xx and
    takes the last of two equal keys, so nothing but a plain path and a guid may be in it."""
    found = _BUS.fullmatch(address) if isinstance(address, str) else None
    return found and found[1]


def check_base(base):
    """Refuse a folder that is not a hidden session's private folder. A path that leads elsewhere is refused."""
    if (not isinstance(base, str) or not os.path.isabs(base) or not _ID.fullmatch(os.path.basename(base))
            or os.path.basename(os.path.dirname(base)) != FOLDER or os.path.realpath(base) != base
            or not _PLAIN.fullmatch(base)):
        raise Refused("the folder is not a hidden session's")


def check(state, env):
    """Refuse unless `state` describes a hidden session and `env` leads to that session and to nothing else."""
    base = state.get("base")
    check_base(base)
    wanted = new_state(base)
    for key, value in wanted.items():
        if state.get(key) != value:
            raise Refused(f"{key} is not the hidden session's")
    for name in FORBIDDEN:
        if name in env:
            raise Refused(f"{name} is set")
    for name, value in environment(wanted).items():
        if name.startswith(("XDG_", "DBUS_")) or name in (MARK, "HOME", "TMPDIR", "WAYLAND_DISPLAY", "PULSE_SERVER"):
            if env.get(name) != value:
                raise Refused(f"{name} is not the hidden session's")
    for folder in (os.path.dirname(base), base, wanted["runtime_dir"]):
        private_folder(folder)


def private_folder(path):
    """Refuse a folder that is a link, someone else's, or open to others."""
    try:
        st = os.lstat(path)
    except OSError as e:
        raise Refused(f"no private folder: {e.strerror}") from None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise Refused("the folder is not a private folder of ours")


def check_address(state, address):
    """Refuse a bus address (the accessibility bus is only told by the session bus) outside the session's folder."""
    path = _bus_path(address)
    if not path or not path.startswith(state["runtime_dir"] + "/") or os.path.realpath(path) != path:
        raise Refused("a bus address leads out of the hidden session")
    return address


def root_folder(env):
    """The folder that holds the sessions: under the user's runtime folder, else under the state folder."""
    for parent in (env.get("XDG_RUNTIME_DIR"), env.get("XDG_STATE_HOME"),
                   os.path.join(env.get("HOME") or os.path.expanduser("~"), ".local/state")):
        if parent and os.path.isabs(parent):
            if parent != env.get("XDG_RUNTIME_DIR"):
                os.makedirs(parent, mode=0o700, exist_ok=True)
            if os.path.isdir(parent) and os.access(parent, os.W_OK | os.X_OK):
                root = os.path.join(os.path.realpath(parent), FOLDER)
                break
    else:
        raise Refused("there is no runtime or state folder")
    try:
        os.mkdir(root, 0o700)
    except FileExistsError:
        pass
    private_folder(root)
    if not _PLAIN.fullmatch(root):
        raise Refused("the path of the runtime folder has characters that a bus address cannot hold as they are")
    if len(os.fsencode(root)) + 11 > MAX_BASE:
        raise Refused("the path of the runtime folder is too long for sockets")
    return root
