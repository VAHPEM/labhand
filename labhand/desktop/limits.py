"""Is there room for a hidden session? And the settings, read from the environment of the server."""
import os
import resource

IDLE_MINUTES, MIN_MEMORY_MB, MIN_PROCESSES = 30, 1500, 400


class BadSetting(Exception):
    pass


def setting(name, default, low, high):
    """The number in LABHAND_DESKTOP_<name>, or the default."""
    name = "LABHAND_DESKTOP_" + name
    text = os.environ.get(name, "").strip()
    try:
        value = float(text) if text else default
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise BadSetting(f"{name} must be a number from {low:g} to {high:g}")
    return value


def program(name, default):
    """The path of a program in LABHAND_DESKTOP_<name>, or the default."""
    path = os.environ.get("LABHAND_DESKTOP_" + name, "").strip() or default
    if not os.path.isabs(path):
        raise BadSetting(f"LABHAND_DESKTOP_{name} must be a full path")
    return path


def _number(path):
    try:
        with open(path) as f:
            return int(f.read())
    except (OSError, ValueError):          # `max` is no limit, a missing file neither
        return None


def _groups():
    """The control group folders of this process, from its own up to the root."""
    try:
        with open("/proc/self/cgroup") as f:
            path = next((x.strip()[3:] for x in f if x.startswith("0::")), "")
    except OSError:
        path = ""
    while path.strip("/"):
        yield "/sys/fs/cgroup" + path
        path = os.path.dirname(path)


def _reclaimable(group):
    """Bytes in memory.current that the kernel takes back before it calls the group full. Not the line `file`: it
    also counts shared memory, which cannot simply be dropped."""
    try:
        with open(group + "/memory.stat") as f:
            stat = dict(line.split() for line in f)
        return sum(int(stat.get(key, 0)) for key in ("active_file", "inactive_file", "slab_reclaimable"))
    except (OSError, ValueError):
        return 0


def free_memory_mb():
    """What the machine and every control group above this process still have."""
    with open("/proc/meminfo") as f:
        free = [next(int(x.split()[1]) * 1024 for x in f if x.startswith("MemAvailable"))]
    for group in _groups():
        limit, used = _number(group + "/memory.max"), _number(group + "/memory.current")
        if limit is not None and used is not None:
            free.append(limit - max(used - _reclaimable(group), 0))
    return min(free) // 2**20


def free_processes():
    """How many more threads this user and every control group above may start."""
    free = []
    limit = resource.getrlimit(resource.RLIMIT_NPROC)[0]
    if limit != resource.RLIM_INFINITY:
        used = 0
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                if os.stat(f"/proc/{pid}").st_uid == os.getuid():
                    used += len(os.listdir(f"/proc/{pid}/task"))
            except OSError:
                pass
        free.append(limit - used)
    for group in _groups():
        limit, used = _number(group + "/pids.max"), _number(group + "/pids.current")
        if limit is not None and used is not None:
            free.append(limit - used)
    return min(free, default=2**22)


def shortage():
    """Why no session should start now, or None."""
    need = setting("MIN_MEMORY_MB", MIN_MEMORY_MB, 0, 2**24)
    if (free := free_memory_mb()) < need:
        return f"memory is short: {free} MB free, {need:g} MB wanted"
    need = setting("MIN_PROCESSES", MIN_PROCESSES, 0, 2**22)
    if (free := free_processes()) < need:
        return f"processes are short: {free} more may start, {need:g} wanted"
    return None
