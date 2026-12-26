"""The processes, mounts and files of one hidden session: find them, end them, remove them.

A process belongs to a session when it carries the session's mark in its environment or descends from its watcher.
It is ended through a pidfd after its start time was compared, so a reused id is never hit; a name is never used.
"""
import fcntl
import os
import shutil
import signal
import subprocess
import time

try:
    from . import guard
except ImportError:                        # run as a script by the system's Python
    import guard


def stat_of(pid):
    """(state letter, parent id, start time) of a process, None when it is gone."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return fields[0], int(fields[1]), int(fields[19])
    except (OSError, IndexError, ValueError):
        return None


def _pids():
    return [int(p) for p in os.listdir("/proc") if p.isdigit()]


def marked(session_id):
    """{pid: start time} of the living processes that carry the mark of the session, without the caller."""
    want, out = f"{guard.MARK}={session_id}".encode(), {}
    for pid in _pids():
        if pid == os.getpid():
            continue
        st = stat_of(pid)
        try:
            with open(f"/proc/{pid}/environ", "rb") as f:
                if st and st[0] not in "ZX" and want in f.read().split(b"\0"):
                    out[pid] = st[2]
        except OSError:
            pass
    return out


def descendants(root):
    """{pid: start time} of the living processes below `root`."""
    table = {pid: st for pid in _pids() if (st := stat_of(pid))}
    below, found = {}, {}
    for pid, st in table.items():
        below.setdefault(st[1], []).append(pid)
    todo = list(below.get(root, []))
    while todo:
        pid = todo.pop()
        if table[pid][0] not in "ZX":
            found[pid] = table[pid][2]
        todo += below.get(pid, [])
    return found


def send(pid, start, sig):
    """Signal the process `pid` only if it still is the one that began at `start`."""
    try:
        fd = os.pidfd_open(pid)
    except OSError:
        return
    try:
        st = stat_of(pid)                  # read after the pidfd: a new owner of the id has another start time
        if st and st[2] == start:
            signal.pidfd_send_signal(fd, sig)
    except OSError:
        pass
    finally:
        os.close(fd)


def end_processes(session_id, watcher=None, reap=lambda: None, term_s=3.0, kill_s=8.0):
    """End every process of the session, first asked, then killed. Returns those that remain."""
    def alive():
        reap()
        return {**marked(session_id), **(descendants(watcher) if watcher else {})}

    for sig, limit in ((signal.SIGTERM, term_s), (signal.SIGKILL, kill_s)):
        end, told = time.monotonic() + limit, set()
        while left := alive():
            for one in left.items():
                if one not in told:        # a bus may start another service while the first ones end
                    told.add(one)
                    send(*one, sig)
            if time.monotonic() > end:
                break
            time.sleep(0.03)
    return alive()


def mounts(base):
    """Mount points inside the folder, the deepest first."""
    with open("/proc/self/mountinfo") as f:
        points = [line.split()[4].replace("\\040", " ") for line in f]
    return sorted((p for p in points if p.startswith(base + "/")), key=len, reverse=True)


def remove_folder(base):
    """Unmount and delete a session's folder. True when it is gone. Never deletes through a mount or a link."""
    guard.check_base(base)
    for _ in range(20):
        for point in mounts(base):         # the document portal mounts there; a killed one leaves its mount
            subprocess.run(["/usr/bin/fusermount3", "-uz", point], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        if not mounts(base):
            shutil.rmtree(base, ignore_errors=True)
        if not os.path.lexists(base):
            return True
        for folder, names, _files in os.walk(base):     # a program may have made a folder read-only
            for name in names:
                path = os.path.join(folder, name)
                if not os.path.islink(path):
                    try:
                        os.chmod(path, 0o700)
                    except OSError:
                        pass
        time.sleep(0.05)
    return False


def leftovers(state):
    """What remains of a session, {} when nothing does."""
    found = {"processes": len(marked(state["id"])), "mounts": len(mounts(state["base"])),
             "folder": os.path.lexists(state["base"])}
    return {k: v for k, v in found.items() if v}


def lock_folder(path, wait=True):
    """An open file descriptor holding an exclusive lock on a folder, or None when another process holds it.
    The kernel drops the lock with its process, however that ends."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        return fd
    except BlockingIOError:
        os.close(fd)
        return None


def sweep(root):
    """Remove sessions whose watcher is gone (it was killed too, or the machine went down). The caller holds the
    lock of `root`, so a session that is just being made is not taken for an old one."""
    for name in os.listdir(root):
        base = os.path.join(root, name)
        try:
            guard.check_base(base)
            fd = lock_folder(base, wait=False)
        except (guard.Refused, OSError):
            continue
        if fd is None:
            continue
        try:
            if not end_processes(name):
                remove_folder(base)
        finally:
            os.close(fd)
