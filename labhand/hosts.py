# -*- coding: utf-8 -*-
"""labhand.hosts — the named inventory of lab hosts.

Read from the environment (the `.env` labhand loads):

    LABHAND_HOSTS=kali,windows,win2         # names, in order; the first is the default host
    KALI_HOST=192.168.64.5                  # per host <NAME>_HOST, <NAME>_USER, <NAME>_OS
    KALI_USER=analyst
    KALI_OS=linux                           # linux | windows
    KALI_PYTHON=/home/analyst/venv/bin/python3  # optional: interpreter for run_script / jobs
    KALI_UTM_VM=Kali Linux                  # optional: the UTM VM name (snapshots)
    KALI_LIBVIRT_VM=kali                    # instead of _UTM_VM: the libvirt domain name
    KALI_GHIDRA_HEADLESS=/opt/g/support/analyzeHeadless  # optional, linux: for linux_ghidra (setting())

<NAME> is the host name upper-cased, with `-` turned into `_` (`win-2` -> `WIN_2_HOST`).

Without LABHAND_HOSTS the inventory is built from the pre-inventory keys, so an existing
`.env` works unchanged: `kali` from KALI_HOST / KALI_USER (linux, KALI_PYTHON) and, when
WIN_HOST is set, `windows` from WIN_HOST / WIN_USER (windows, WIN_PYTHON_EXE). When
KALI_PYTHON / WIN_PYTHON_EXE is unset, the interpreter is derived from that host's user
(legacy_python()), and a "not found" error says which key to set.

Every tool branches on a host's OS, never on its name. An unknown name is refused
before any connection is made, naming the hosts that exist.
"""
import os
import re
from typing import NamedTuple

from dotenv import load_dotenv

_HERE = os.path.dirname(os.path.abspath(__file__))


def env_path(new, old, default):
    """LABHAND_* wins; the pre-rename DUALVM_* name still works as a fallback."""
    return os.environ.get(new) or os.environ.get(old) or default


# The .env is loaded here, the first module that reads the environment.
load_dotenv(env_path("LABHAND_ENV", "DUALVM_ENV", os.path.join(_HERE, "..", ".env")))

OSES = ("linux", "windows")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def legacy_python(osname, user):
    """The interpreter a pre-inventory `.env` gets when it sets none: the original two-VM
    lab's location inside the SSH user's home on that VM."""
    if not user:
        return "python" if osname == "windows" else "python3"
    if osname == "windows":
        return rf"C:\Users\{user}\AppData\Local\Programs\Python\Python314\python.exe"
    home = "/root" if user == "root" else f"/home/{user}"
    return f"{home}/analysis-venv/bin/python3"


def missing_python_hint(h, cmd, out, err):
    """One line naming the key to set when running `cmd` showed that `h`'s derived
    interpreter is not there; "" otherwise (including for a configured interpreter)."""
    if not h.python_key:
        return ""
    if h.is_windows:
        # cmd.exe and PowerShell name a program they cannot start, but when its folder is
        # gone cmd.exe only says "cannot find the path". PowerShell wraps long lines, so
        # whitespace is ignored. A command that ran under the interpreter ends in __RC=,
        # and may print either message for a path of its own.
        unwrapped = re.sub(r"\s+", "", out + err)
        named = re.search(re.escape(re.sub(r"\s+", "", h.python)) + r"""["']*isnotrecognized""",
                          unwrapped)
        missing = "__RC=" not in out and (
            named or (h.python in cmd and "cannot find the path specified" in err))
    else:
        missing = re.search(re.escape(h.python) + r"['\u2019]?: (No such file or directory|not found)",
                            out + "\n" + err)
    if not missing:
        return ""
    return python_hint(h)


def python_hint(h):
    return (f"labhand: no interpreter at {h.python} (the default when {h.python_key} is unset); "
            f"set {h.python_key}=<full path of python on that VM> in .env")


class Host(NamedTuple):
    name: str
    address: str
    user: str
    os: str            # "linux" | "windows"
    python: str        # interpreter for run_script / job scripts on this host
    utm_vm: str = ""   # UTM VM name, "" if not given
    libvirt_vm: str = ""   # libvirt domain name, "" if not given; never together with utm_vm
    python_key: str = ""   # set when `python` is a derived default: the .env key to set

    @property
    def is_windows(self):
        return self.os == "windows"


class HostError(ValueError):
    """An unknown host name or a broken inventory; the message is meant for the caller."""


_WD_OK = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")


def workdir():
    """The working directory of every tool on every host, relative to the SSH user's home:
    $LABHAND_WORKDIR, default `samples` (both OSes). Letters, digits, `._-` and `/` only, so
    it needs no quoting in bash, cmd.exe or PowerShell. Raises HostError if invalid."""
    wd = os.environ.get("LABHAND_WORKDIR", "").strip().replace("\\", "/").rstrip("/") or "samples"
    if not _WD_OK.match(wd) or any(part in (".", "..") for part in wd.split("/")):
        raise HostError(f"LABHAND_WORKDIR={wd!r}: must be a relative path inside the home "
                        "directory, made of letters, digits, '.', '_', '-' and '/' (no '..')")
    return wd


def workdir_win():
    """workdir() with Windows separators."""
    return workdir().replace("/", "\\")


def prefix(name):
    return re.sub(r"[^A-Za-z0-9]", "_", name).upper()


def setting(name, key, env=None):
    """An optional per-host key `<NAME>_<KEY>` (e.g. KALI_GHIDRA_HEADLESS), stripped; "" when
    unset. Read at call time, so it works for both the named and the pre-inventory layout."""
    env = os.environ if env is None else env
    return str(env.get(f"{prefix(name)}_{key}", "") or "").strip()


def _one_backend(name, utm, libvirt):
    """(utm, libvirt) as given; HostError when both are set."""
    if utm and libvirt:
        raise HostError(f"host {name!r} has both a UTM VM (..._UTM_VM={utm!r}) and a libvirt domain "
                        f"(..._LIBVIRT_VM={libvirt!r}); set only one")
    return utm, libvirt


def load(env=None):
    """Build the inventory {name: Host} (insertion order = LABHAND_HOSTS order) from `env`."""
    env = os.environ if env is None else env
    names = env.get("LABHAND_HOSTS", "").strip()
    if not names:
        return _legacy(env)
    inv = {}
    for raw in names.split(","):
        name = raw.strip().lower()
        if not name:
            continue
        if not _NAME.match(name):
            raise HostError(f"LABHAND_HOSTS: bad host name {raw.strip()!r} "
                            "(letters, digits, '-' and '_', starting with a letter or digit)")
        if name in inv:
            raise HostError(f"LABHAND_HOSTS names {name!r} twice")
        p = prefix(name)
        vals = {k: env.get(f"{p}_{k}", "").strip() for k in ("HOST", "USER", "OS", "PYTHON", "UTM_VM",
                                                        "LIBVIRT_VM")}
        missing = [f"{p}_{k}" for k in ("HOST", "USER", "OS") if not vals[k]]
        if missing:
            raise HostError(f"host {name!r} is listed in LABHAND_HOSTS but {', '.join(missing)} "
                            "is not set")
        osname = vals["OS"].lower()
        if osname not in OSES:
            raise HostError(f"{p}_OS={vals['OS']!r}: must be one of {', '.join(OSES)}")
        inv[name] = Host(name, vals["HOST"], vals["USER"], osname,
                         vals["PYTHON"] or ("python" if osname == "windows" else "python3"),
                         *_one_backend(name, vals["UTM_VM"], vals["LIBVIRT_VM"]))
    if not inv:
        raise HostError("LABHAND_HOSTS is set but names no host")
    return inv


def _legacy(env):
    def host(name, address, user, osname, key, utm, libvirt):
        set_python = env.get(key, "").strip()
        python = set_python or legacy_python(osname, user)
        derived = "" if set_python or not user else key
        return Host(name, address, user, osname, python, *_one_backend(name, utm, libvirt), derived)

    inv = {}
    if env.get("KALI_HOST", "").strip():
        inv["kali"] = host("kali", env["KALI_HOST"].strip(), env.get("KALI_USER", "").strip(),
                           "linux", "KALI_PYTHON", env.get("KALI_UTM_VM", "").strip(),
                           env.get("KALI_LIBVIRT_VM", "").strip())
    if env.get("WIN_HOST", "").strip():
        inv["windows"] = host("windows", env["WIN_HOST"].strip(), env.get("WIN_USER", "").strip(),
                              "windows", "WIN_PYTHON_EXE", env.get("WIN_UTM_VM", "").strip(),
                              (env.get("WIN_LIBVIRT_VM") or env.get("WINDOWS_LIBVIRT_VM")
                               or "").strip())
    return inv


_CACHE = {}


def inventory():
    """The inventory, read once from os.environ (reload() re-reads it). Raises HostError if
    the configuration is broken."""
    if "inv" not in _CACHE:
        try:
            _CACHE["inv"] = load()
        except HostError as e:
            _CACHE["inv"] = e
    inv = _CACHE["inv"]
    if isinstance(inv, HostError):
        raise inv
    return inv


def reload(env=None):
    """Re-read the inventory (tests, or after the environment changed)."""
    _CACHE.clear()
    if env is not None:
        try:
            _CACHE["inv"] = load(env)
        except HostError as e:
            _CACHE["inv"] = e        # tools now report it, as they would for a broken .env
    return inventory()


def names():
    return list(inventory())


def _known():
    try:
        inv = inventory()
    except HostError as e:
        return f"(inventory broken: {e})"
    return ", ".join(inv) or "(none configured: set LABHAND_HOSTS or KALI_HOST / WIN_HOST in .env)"


def default(os_name=None):
    """Name of the default host: the first in the inventory, or the first with OS `os_name`."""
    for h in inventory().values():
        if os_name is None or h.os == os_name:
            return h.name
    raise HostError(f"no {os_name or ''} host in the inventory; known hosts: {_known()}".replace("  ", " "))


def get(name=None, os_name=None):
    """The Host called `name` (None: the default host, of OS `os_name` if given). Raises
    HostError naming the known hosts when `name` is not one of them, or has the wrong OS."""
    inv = inventory()
    if name is None or name == "":
        name = default(os_name)
    key = str(name).strip().lower()
    h = inv.get(key)
    if h is None:
        raise HostError(f"unknown host {name!r}; known hosts: {_known()}")
    if os_name is not None and h.os != os_name:
        others = [x.name for x in inv.values() if x.os == os_name]
        raise HostError(f"host {h.name!r} runs {h.os}, this tool needs a {os_name} host"
                        + (f" ({', '.join(others)})" if others else " and there is none"))
    return h


def check(name, tool, os_name=None):
    """(Host, None) when `name` resolves, else (None, VMResult(ok=False)) for the tool to
    return as is. Nothing connects to anything here."""
    from ._result import VMResult
    try:
        workdir()                     # a broken LABHAND_WORKDIR is refused here, too
        return get(name, os_name), None
    except HostError as e:
        return None, VMResult(False, f"{tool}: {e}")
