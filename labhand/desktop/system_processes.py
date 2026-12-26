"""sys_processes: the user's processes out of /proc, and SIGTERM to exactly one of them."""
import os
import re
import signal
import time

from . import system_guard as guard
from .procs import stat_of
from .session import No, result, whole
from .system_mask import mask_argv
from .system_run import answered, clean, fitting, one_of, scaled, settle, short, word

SAMPLE_S = 0.3
END_S = 5
_TICK, _PAGE = os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE")


def _numbers(pid):
    """(start time, processor ticks used, pages in memory, name) of a living process, else None."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            head, tail = f.read().rsplit(")", 1)
        fields = tail.split()
        if fields[0] in "ZX":
            return None
        return int(fields[19]), int(fields[11]) + int(fields[12]), int(fields[21]), head.split("(", 1)[1]
    except (OSError, IndexError, ValueError):
        return None


def _mine():
    out = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        st = guard.status(pid)
        if st and os.getuid() in st[1] and (numbers := _numbers(pid)):
            out[int(pid)] = numbers
    return out


def _argv(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            text = f.read(20000).decode("utf-8", "replace")
    except OSError:
        return []
    return text.rstrip("\0").split("\0")


def _command(argv):
    return clean(mask_argv(argv))


def _list(name, sort, limit):
    first, begin = _mine(), time.monotonic()
    time.sleep(SAMPLE_S)
    second, passed = _mine(), time.monotonic() - begin
    rows = []
    for pid, (start, ticks, pages, called) in second.items():
        before = first.get(pid)
        used = ticks - before[1] if before and before[0] == start else 0
        rows.append((100 * used / _TICK / passed, pages * _PAGE / 2**20, pid, start, clean(called)))
    rows.sort(key=lambda r: (r[0], r[1]) if sort == "cpu" else (r[1], r[0]), reverse=True)
    lines, total = [], 0
    for cpu, memory, pid, start, called in rows:
        if name or len(lines) < limit:
            argv = _argv(pid)
            # the name, the program and the script it runs; not a word deep in some argument
            if name.casefold() not in f"{called} {_command([x[:100] for x in argv[:3]])}".casefold():
                continue
            if len(lines) < limit:
                use = f"cpu {cpu:.0f}% mem {memory:.0f}MB"
                lines.append(f"{pid}:{start} {called} {use} {short(_command(argv), 90)}".rstrip())
        total += 1
    kept, _ = fitting(lines, scaled(limit, 20))
    missing = total - len(kept)
    return result(processes=kept, total=total, left_out=missing, reason=f"{missing} more left out" if missing else "")


def _signal(fd):
    signal.pidfd_send_signal(fd, signal.SIGTERM)


def _end(text):
    found = re.fullmatch(r"([1-9]\d{0,8}):(\d{1,18})", text, re.A)
    if not found:
        raise No("end must be <pid>:<start time>, as the list shows it")
    pid, start = int(found[1]), int(found[2])
    gone = No(f"there is no process {pid} that began at {start}")
    try:
        fd = os.pidfd_open(pid)            # from here on the id cannot come to mean another process
    except OSError:
        raise gone from None
    try:
        now = stat_of(pid)
        if not now or now[2] != start or now[0] in "ZX":
            raise gone
        if why := guard.why_not_end(pid):
            raise No(f"refused: {why}")
        about = {"pid": pid, "command": short(_command(_argv(pid)), 200)}
        try:
            _signal(fd)
        except ProcessLookupError:
            raise gone from None
        except OSError as e:
            raise No(f"the signal could not be sent: {e.strerror}") from None

        def living():
            now = stat_of(pid)
            return bool(now and now[2] == start and now[0] not in "ZX")
        lives, _ = settle(living, lambda lives: not lives, END_S)
        if lives:
            return result(False, "unverified", f"SIGTERM was sent; the process still runs after {END_S} s", **about)
        return result(**about)
    finally:
        os.close(fd)


@answered
def processes(name, sort, limit, end):
    if end:
        return _end(word("end", end))
    one_of("sort", sort, ("cpu", "memory"))
    whole("limit", limit, 1, 200)
    return _list(word("name", name, empty=True), sort, limit)
