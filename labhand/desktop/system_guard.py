"""What the system tools never stop: whatever carries the user's session, ccbridge, and the caller itself.

The decision is made by what a thing is: the id and the other names that systemd gives a unit, its slice, its control
group, the executables in it; for a process its owner, its control group, its executable and its place above us. What
a process says of itself (its title, its arguments) can only add a refusal, never lift one. What cannot be told is
refused.
"""
import fnmatch
import os
import re

PROC, GROUPS = "/proc", "/sys/fs/cgroup"

# (pattern of a unit's name, any case; what it is). Slices count too: all in them is meant.
UNITS = (
    ("gnome-session*", "the graphical session"), ("graphical-session*", "the graphical session"),
    ("org.gnome.shell*", "the desktop shell"), ("gdm*", "the login of the session"),
    ("session-manager*", "the graphical session"), ("mutter*", "the desktop shell"),
    ("session.slice", "the session's own services"), ("init.scope", "the user's service manager"),
    ("user@*", "the user's service manager"), ("systemd-exit*", "the user's service manager"),
    ("dbus.*", "the session bus"), ("dbus-broker*", "the session bus"), ("dbus-daemon*", "the session bus"),
    ("at-spi-dbus-bus*", "the accessibility bus"), ("dconf*", "the store of the user's settings"),
    ("pipewire*", "the sound server"), ("wireplumber*", "the sound server"), ("pulseaudio*", "the sound server"),
    ("xdg-desktop-portal*", "the portal"), ("xdg-document-portal*", "the portal"),
    ("xdg-permission-store*", "the portal"), ("gnome-keyring*", "the keyring"), ("gcr-ssh-agent*", "the keyring"),
    ("ssh-agent*", "the keyring"), ("gpg-agent*", "the keyring"), ("keyboxd*", "the keyring"),
    ("polkit*", "the authorisation dialog"), ("ccbridge*", "ccbridge"), ("ccb-*", "ccbridge"),
)
# (pattern of an executable's file name; what it is)
PROGRAMS = (
    ("systemd", "the user's service manager"), ("systemd-executor", "the user's service manager"),
    ("gnome-shell", "the desktop shell"), ("Xwayland", "the desktop shell"),
    ("gnome-session*", "the graphical session"),
    ("gdm-*", "the login of the session"), ("dbus-daemon", "the session bus"), ("dbus-broker*", "the session bus"),
    ("pipewire*", "the sound server"), ("wireplumber", "the sound server"), ("pulseaudio", "the sound server"),
    ("xdg-desktop-portal*", "the portal"), ("xdg-document-portal", "the portal"),
    ("xdg-permission-store", "the portal"), ("gnome-keyring*", "the keyring"), ("gcr-ssh-agent", "the keyring"),
    ("ssh-agent", "the keyring"), ("gpg-agent", "the keyring"), ("polkit*", "the authorisation dialog"),
    ("pkexec", "the authorisation dialog"), ("ccbridge*", "ccbridge"),
)
# started by a unit, these end or change the session although the unit's name says nothing of it
ENDERS = ("systemctl", "loginctl", "gnome-session-ctl", "gnome-session-quit", "shutdown", "reboot", "poweroff",
          "halt")
STARTS_END = ("gnome-session*", "systemd-exit*", "org.gnome.shell-disable*", "exit.*", "shutdown.*")
KINDS = (".service", ".socket", ".timer", ".path", ".scope")
_ALL_KINDS = KINDS + (".target", ".slice", ".mount", ".automount", ".device", ".swap")
ACTIONS = ("FailureAction", "SuccessAction", "StartLimitAction", "JobTimeoutAction")
BACK = ("RequiredBy", "BoundBy", "ConsistsOf", "PropagatesStopTo")
FORTH = ("Requires", "Wants", "BindsTo", "Upholds", "OnSuccess", "OnFailure")
AGAINST = ("Conflicts", "ConflictedBy")
# none of these is free text: what a unit's author wrote (its command, its description) can look like a property
PROPERTIES = ("Id", "Names", "LoadState", "ActiveState", "SubState", "Slice", "ControlGroup", "Triggers",
              *ACTIONS, *BACK, *FORTH, *AGAINST)
GROUPED = (".service", ".socket", ".scope", ".slice", ".mount", ".swap")  # only these have a slice and a control group
NO_PROCESS = ("exited", "auto-restart", "auto-restart-queued", "dead-before-auto-restart")  # active, but nothing runs
MOST_UNITS = 600


class Untold(Exception):
    """Something that the decision needs is missing from what systemctl said."""


def _match(name, table):
    name = name.casefold()
    return next((what for pattern, what in table if fnmatch.fnmatchcase(name, pattern.casefold())), None)


def _read(pid, name):
    try:
        with open(f"{PROC}/{pid}/{name}", "rb") as f:
            return f.read()
    except OSError:
        return b""


def status(pid):
    """(parent id, the user ids it runs with) or None."""
    text = _read(pid, "status").decode("utf-8", "replace")
    parent = re.search(r"^PPid:\s+(\d+)$", text, re.M)
    uids = re.search(r"^Uid:\s+(.+)$", text, re.M)
    return (int(parent[1]), {int(x) for x in uids[1].split()}) if parent and uids else None


def group(pid):
    """The control group of a process, "" when it cannot be told."""
    lines = _read(pid, "cgroup").decode("utf-8", "replace").splitlines()
    return next((x[3:] for x in lines if x.startswith("0::")), "")


def program(pid):
    """The file name of its executable, None when that cannot be read."""
    try:
        return os.path.basename(os.readlink(f"{PROC}/{pid}/exe").removesuffix(" (deleted)"))
    except OSError:
        return None


def ourselves():
    """This server and all its parents, itself first."""
    out, pid = [], os.getpid()
    while pid and pid not in out:
        out.append(pid)
        st = status(pid)
        pid = st[0] if st else 0
    return out


def _known(path):
    """Does this control group name a unit? In a box the kernel shows only a part of the path."""
    return ".." not in path and any(x.endswith((".service", ".scope")) for x in path.split("/"))


def _parts(path):
    """(the units and slices of a control group below the user's manager, is it below one)."""
    parts = [x for x in path.split("/") if x]
    manager = next((n for n, x in enumerate(parts) if re.fullmatch(r"user@\d+\.service", x)), None)
    return (parts, False) if manager is None else (parts[manager + 1:], True)


def _is_ccbridge(pid):
    return any(os.path.basename(x).split(b".")[0] == b"ccbridge" for x in _read(pid, "cmdline").split(b"\0")[:4])


def _callers_own(pid):
    """Was it started by the program that started this server, or by a child of that? ccbridge keeps all its panes in
    one unit, so there the unit alone would also forbid the caller what it started itself. Never so when the starter
    is ccbridge or carries the session: its children are everybody's."""
    us = status(os.getpid())
    caller = us[0] if us else 0
    name = program(caller) if caller > 1 else None
    if name is None or _match(name, PROGRAMS) or _is_ccbridge(caller):
        return False
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        st = status(pid)
        pid = st[0] if st else 0
        if pid == caller:
            return True
    return False


def why_not_end(pid):
    """Why the process must not be ended, or None."""
    if pid == 1:
        return "it is process 1"
    st = status(pid)
    if not st:
        return "it cannot be read"
    if pid in ourselves():
        return "it is this server or one of its parents"
    if st[1] != {os.getuid()}:
        return "it does not belong to the user alone"
    path = group(pid)
    if not _known(path):
        return "the unit it belongs to cannot be told"
    parts, managed = _parts(path)
    for part in parts:
        if (what := _match(part, UNITS)) and not (what == "ccbridge" and _callers_own(pid)):
            return f"it belongs to {part}: {what}"
    if not managed:
        if not re.search(r"/session-[^/]+\.scope(/|$)", path):
            return "it belongs to a system service"
        above = status(st[0])
        if st[0] != 1 and (not above or above[1] != {os.getuid()}):
            return "it is the first process of a login"
    name = program(pid)
    if name is None:
        return "its executable cannot be read"
    if what := _match(name, PROGRAMS):
        return f"it runs {name}: {what}"
    if _is_ccbridge(pid):
        return "it is a part of ccbridge"
    return None


def _programs_of(unit, command):
    """The programs that a unit starts. command(id) gives its ExecStart, read apart from all properties."""
    if not unit["Id"].endswith(".service"):
        return []
    return [os.path.basename(x) for x in re.findall(r"\bpath=(\S+)", command(unit["Id"]))]


def _inside(path):
    """The process ids in a control group and all below it."""
    for folder, _names, files in os.walk(GROUPS + path):
        if "cgroup.procs" in files:
            try:
                with open(folder + "/cgroup.procs") as f:
                    yield from (int(x) for x in f.read().split())
            except OSError:
                pass


def carries(unit, command):
    """What of the session or of us a unit (its properties) carries, or None."""
    for name in {unit["Id"], *unit.get("Names", "").split()}:
        if what := _match(name, UNITS):
            return what
    path = unit.get("ControlGroup", "")
    if path and path != "/":
        for pid in ourselves():
            if (group(pid) + "/").startswith(path + "/"):
                return "this server or one of its parents"
    for part in {unit.get("Slice", ""), *_parts(path)[0]}:
        if what := _match(part, UNITS):
            return what
    names = _programs_of(unit, command)
    if path and path != "/":
        for pid in _inside(path):
            if _is_ccbridge(pid):          # its executable is only python
                return "a part of ccbridge"
            names.append(program(pid) or "")
    return next((what for name in names if (what := _match(name, PROGRAMS))), None)


def _reached(first, ways, show):
    """Every unit that a job on `first` reaches over the properties `ways`: {id: properties}."""
    known, todo = {first["Id"]: first}, [first]
    while todo:
        names = {n for unit in todo for way in ways for n in unit.get(way, "").split()} - set(known)
        if len(known) + len(names) > MOST_UNITS:
            return None
        todo = [u for u in (show(sorted(names)) if names else []) if u["Id"] not in known]
        known.update({u["Id"]: u for u in todo})
    return known


def _running(unit):
    return unit.get("ActiveState") not in ("inactive", "failed", "", None)


def _told(units):
    """The same units, when systemctl told all that the decision needs."""
    for unit in units:
        name = unit["Id"]
        for key in PROPERTIES:
            if key not in unit and (key not in ("Slice", "ControlGroup") or name.endswith(GROUPED)):
                raise Untold(f"systemctl did not tell {key} of {name}")
        if (_running(unit) and name.endswith((".service", ".scope")) and not unit["ControlGroup"]
                and unit["SubState"] not in NO_PROCESS):
            raise Untold(f"the control group of {name} cannot be told")
    return units


def why_not(action, unit, show, command):
    """Why start, stop or restart must not be done to the unit, or None. show(names) gives units' properties,
    command(name) the ExecStart of one."""
    try:
        return _why_not(action, _told([unit])[0], lambda names: _told(show(names)), command)
    except Untold as e:
        return str(e)


def _why_not(action, unit, show, command):
    name = unit["Id"]
    if not name.endswith(KINDS):
        return f"{name} stands for a group of units; name one of {', '.join(KINDS)}"
    for key in ACTIONS:
        if unit.get(key, "none") not in ("none", ""):
            return f"{name} has {key}={unit[key]}, which would act on the whole session"
    if action != "start":
        if not _known(group(os.getpid())):
            return "the unit of this server cannot be told, so it might be hit"
        if what := carries(unit, command):
            return f"{name} carries {what}"
        if (found := _reached(unit, BACK, show)) is None:
            return f"too many units depend on {name}"
        for other in [*found.values(), *_named(unit, ("Triggers",), show)]:
            if other is not unit and _running(other) and (what := carries(other, command)):
                return f"{other['Id']} would be hit too, and it carries {what}"
    if action != "stop":
        if (found := _reached(unit, FORTH, show)) is None:
            return f"{name} would start too many units"
        for other in found.values():
            if _running(other):
                continue
            if any(fnmatch.fnmatchcase(other["Id"].casefold(), x) for x in STARTS_END):
                return f"{other['Id']} would be started, which can end the session"
            if ended := [x for x in _programs_of(other, command) if x in ENDERS]:
                return f"{other['Id']} runs {ended[0]}, which can end the session"
        hit = {n for u in found.values() if not _running(u) for way in AGAINST for n in u.get(way, "").split()}
        for other in show(sorted(hit)) if hit else []:
            if _running(other) and (what := carries(other, command)):
                return f"{other['Id']} would be stopped by it, and it carries {what}"
    return None


def _named(unit, ways, show):
    names = {n for way in ways for n in unit.get(way, "").split()}
    return show(sorted(names)) if names else []


def full_name(name):
    """The unit name that systemctl makes of a typed one: without a known ending it is a service."""
    return name if name.endswith(_ALL_KINDS) else name + ".service"
