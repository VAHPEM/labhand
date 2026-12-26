"""Stand-ins for the system: programs in a folder of their own, and a /proc of our making. A guard is only ever tried
on these: a broken one hits a script that writes down what it was asked, never the session of whoever runs the tests."""
import json
import os
import sys

from labhand.desktop import system_guard, system_run

USER = "/user.slice/user-1.slice/user@1.service"
# what systemctl prints of every unit when it is asked for it, in its order, empty or not
TOLD = ("Id", "Names", "Requires", "Wants", "BindsTo", "Upholds", "RequiredBy", "BoundBy", "ConsistsOf", "Conflicts",
        "ConflictedBy", "OnSuccess", "OnFailure", "Triggers", "PropagatesStopTo", "FailureAction", "SuccessAction",
        "StartLimitAction", "JobTimeoutAction", "LoadState", "ActiveState", "SubState", "Job", "InvocationID")
GROUPED = (".service", ".scope", ".socket", ".slice")
# an empty line, and a line that looks like a property
COMMAND = ("{ path=/usr/bin/sh ; argv[]=/usr/bin/sh -c echo a\n\nId=other.service\nControlGroup=/x\n\necho b ; "
           "ignore_errors=no ; pid=0 }")
SYSTEMCTL = """
import json, sys
store, log = {store!r}, {log!r}
units, args = json.load(open(store)), sys.argv[1:]
with open(log, "a") as f:
    f.write(json.dumps(args) + "\\n")
verb = next(a for a in args if not a.startswith("-"))
names = args[args.index("--") + 1:] if "--" in args else []
def find(name):
    for u, p in units.items():
        if name == u or name in p.get("Names", "").split():
            return u
if verb == "list-units":
    print(json.dumps([dict(unit=u, load="loaded", active=p["ActiveState"], sub=p["SubState"],
                           description=p.get("Description", u)) for u, p in units.items()]))
elif verb == "show":
    for n in names:
        u = find(n)
        p = dict(units[u], Id=u) if u else dict(Id=n, Names=n, LoadState="not-found", ActiveState="inactive")
        p = {{**dict.fromkeys({told!r}, ""), "SubState": "dead", **p}}
        name = p["Id"]
        if name.endswith(".service"):
            p.setdefault("ExecStart", {command!r})
        if not name.endswith({grouped!r}):
            p["Slice"] = p["ControlGroup"] = None
        elif not u:
            p.update(Slice="", ControlGroup="")
        only = next(a for a in args if a.startswith("--property=")).split("=", 1)[1].split(",")
        p = {{k: p[k] for k in sorted(p, key=("Slice", "ControlGroup").__contains__) if k in only and p[k] is not None}}
        print("\\n".join(v if "--value" in args else k + "=" + v for k, v in p.items()) + ("" if n == names[-1] else "\\n"))
else:
    p = units[find(names[0])]
    if p.get("Fails"):
        sys.exit(p["Fails"])
    if not p.get("Stuck"):
        up = verb != "stop"
        p.update(ActiveState="active" if up else "inactive", SubState="running" if up else "dead")
        if up:
            p["InvocationID"] = p.get("InvocationID", "") + "x"
    json.dump(units, open(store, "w"))
"""


def unit(name, active=True, slice_="app.slice", **more):
    return {"Names": name, "LoadState": "loaded", "ActiveState": "active" if active else "inactive",
            "SubState": "running" if active else "dead", "Slice": slice_, "InvocationID": "a", "Job": "",
            "ControlGroup": f"{USER}/{slice_}/{name}" if active else "", "Result": "success", "Type": "simple", **more}


class Programs:
    """The folder in which the tools look for programs, holding only what a test put there."""

    def __init__(self, folder, monkeypatch):
        self.folder = folder / "bin"
        self.folder.mkdir()
        self.log, self.store = folder / "log", folder / "units"
        monkeypatch.setattr(system_run, "FOLDERS", (str(self.folder),))

    def add(self, name, code):
        path = self.folder / name
        path.write_text(f"#!{sys.executable} -IS\n{code}\n", encoding="utf-8")
        path.chmod(0o700)

    def systemctl(self, *units):
        self.store.write_text(json.dumps({u["Names"].split()[0]: u for u in units}))
        self.add("systemctl", SYSTEMCTL.format(
            store=str(self.store), log=str(self.log), told=TOLD, command=COMMAND, grouped=GROUPED))

    def calls(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def changes(self):
        """What the fake systemctl was asked to do, beyond telling."""
        return [c for c in self.calls() if {"start", "stop", "restart"} & set(c)]


class Proc:
    """A /proc and a tree of control groups for the guard. We and our parents are in it: server <- shell <- manager."""

    def __init__(self, folder, monkeypatch):
        self.folder, self.groups = folder / "proc", folder / "cgroup"
        self.folder.mkdir()
        self.groups.mkdir()
        monkeypatch.setattr(system_guard, "PROC", str(self.folder))
        monkeypatch.setattr(system_guard, "GROUPS", str(self.groups))
        self.add(1, 0, "/init.scope", "/usr/lib/systemd/systemd", uid=0)
        self.add(50, 1, f"{USER}/init.scope", "/usr/lib/systemd/systemd")
        self.add(51, 50, f"{USER}/app.slice/terminal-1.scope", "/usr/bin/bash")
        self.add(os.getpid(), 51, f"{USER}/app.slice/server-1.service", "/usr/bin/python3")

    def add(self, pid, parent, group, exe, uid=None, uids=None, argv=("x",)):
        """exe None: it may not be read."""
        uid = os.getuid() if uid is None else uid
        folder = self.folder / str(pid)
        folder.mkdir(exist_ok=True)
        ids = "\t".join(map(str, uids or [uid] * 4))
        (folder / "status").write_text(f"Name:\tx\nPPid:\t{parent}\nUid:\t{ids}\n")
        (folder / "cgroup").write_text(f"0::{group}\n")
        (folder / "cmdline").write_bytes(b"\0".join(x.encode() for x in argv) + b"\0")
        link = folder / "exe"
        if link.is_symlink():
            link.unlink()
        if exe:
            link.symlink_to(exe)
        inside = self.groups / group.strip("/")
        inside.mkdir(parents=True, exist_ok=True)
        with open(inside / "cgroup.procs", "a") as f:
            f.write(f"{pid}\n")
