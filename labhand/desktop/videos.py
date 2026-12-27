"""The files of recordings: the private folder of a session, how much and how long it keeps, and handing one out.

Standard library only: the server, the watcher and the recorder import it. A file that is not finished has the ending
`.part`; it gets its own name only after it was read back.
"""
import contextlib
import os
import stat
import time

FOLDER, PART = "video", ".part"
MB, MINUTES = 200, 60                      # what the folder holds at most, and for how long


class NoPlace(Exception):
    """The wanted file cannot be made there; the text says why."""


def folder(base):
    return os.path.join(base, FOLDER)


def _files(path):
    """[(time of the last change, size, path)] of the finished videos, the oldest first."""
    out = []
    with contextlib.suppress(OSError):
        for one in os.scandir(path):
            with contextlib.suppress(OSError):
                st = one.stat(follow_symlinks=False)
                if stat.S_ISREG(st.st_mode) and not one.name.endswith(PART):
                    out.append((st.st_mtime, st.st_size, one.path))
    return sorted(out)


def _remove(path):
    with contextlib.suppress(OSError):
        os.unlink(path)
        return True
    return False


def new_name(pid):
    """The name of a recorder's video. It tells the process, so that what a dead one left can be found."""
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{pid}.webm"


def drop_unfinished(path, pid):
    """Remove the unfinished file of this recorder, which has ended."""
    with contextlib.suppress(OSError):
        for one in os.scandir(path):
            if one.name.endswith(f"-{pid}.webm{PART}"):
                _remove(one.path)


def tidy(path, seconds):
    """Remove the videos older than this."""
    for changed, _, one in _files(path):
        if time.time() - changed > seconds:
            _remove(one)


def make_room(path, size, cap):
    """Remove the oldest videos until `size` more bytes fit under the cap. Returns the names of those removed."""
    files, gone = _files(path), []
    while files and sum(f[1] for f in files) + size > cap:
        one = files.pop(0)[2]
        if _remove(one):
            gone.append(os.path.basename(one))
    return gone


def _unnamed(directory):
    """A new file without a name in this folder: it is gone with the process, unless it is given one."""
    return os.open(directory, os.O_TMPFILE | os.O_WRONLY | os.O_CLOEXEC, 0o600)


def _keep_out(target, root):
    """Refuse a target that really lies in `root`, whatever links lead there: limits and the session's end would take
    the video that the caller wants to keep, or it would get past them."""
    root, where = os.path.realpath(root), os.path.realpath(os.path.dirname(target))
    if os.path.commonpath((root, where)) == root:
        raise NoPlace("save_to is in the folder of the hidden sessions, where nothing stays; give a folder of your own")


def check_target(target, sessions):
    """Refuse a path at which a new video cannot appear in one piece, or not stay: `sessions` holds all sessions."""
    if not os.path.isabs(target) or not target.endswith(".webm") or os.path.basename(target) == ".webm":
        raise NoPlace("save_to must be a full path that ends with .webm")
    if os.path.lexists(target):
        raise NoPlace("save_to exists already; nothing is overwritten")
    _keep_out(target, sessions)
    try:
        os.close(_unnamed(os.path.dirname(target)))
    except OSError as e:
        raise NoPlace(f"no file can be made in the folder of save_to: {e.strerror}") from None


def hand_out(path, target):
    """Copy a finished video to the target, which appears whole or not at all and never replaces anything."""
    _keep_out(target, os.path.dirname(path))           # again: a link on the way may have changed since the start
    try:
        out = _unnamed(os.path.dirname(target))
    except OSError as e:
        raise NoPlace(f"no file can be made in the folder of save_to: {e.strerror}") from None
    try:
        with open(path, "rb") as f, open(out, "wb", closefd=False) as to:
            while data := f.read(2**20):
                to.write(data)
        os.fsync(out)
        os.link(f"/proc/self/fd/{out}", target, follow_symlinks=True)
    except FileExistsError:
        raise NoPlace("save_to exists by now; nothing is overwritten") from None
    except OSError as e:
        raise NoPlace(f"it could not be written to save_to: {e.strerror}") from None
    finally:
        os.close(out)
