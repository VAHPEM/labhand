"""What the system tools share: one bounded way to run a program, the checks of names, and answers instead of errors.

Programs come from fixed folders, get a list of arguments (never a shell), no input and a time limit; when that is over
the program and everything it started is killed. A call as a whole has a limit too.
"""
import contextvars
import functools
import os
import re
import selectors
import signal
import subprocess
import time
import unicodedata

from . import guard
from .session import No, result
from .system_mask import mask

FOLDERS = ("/usr/bin", "/bin")
CALL_S, ONE_S = 25, 6                      # the whole call, one program
MOST = 8 * 2**20                           # bytes read from one program
BUDGET = 2800                              # characters of a default list
_END = contextvars.ContextVar("end", default=None)
_AUTH = re.compile(r"interactive authentication|authentication (is )?required|access denied|not authori[sz]ed|"
                   r"permission denied|insufficient permissions|operation not permitted", re.I)


class Slow(No):
    """A program gave no answer in time. After a change this does not mean that nothing happened."""


class Out:
    def __init__(self, code, out, err, cut=False):
        self.code, self.cut = code, cut
        self.out, self.err = (x.decode("utf-8", "replace") if isinstance(x, bytes) else x for x in (out, err))


def answered(work):
    """Whatever goes wrong in a tool is an answer."""
    @functools.wraps(work)
    def call(*args, **kw):
        token = _END.set(time.monotonic() + CALL_S)
        try:
            return work(*args, **kw)
        except No as e:
            return result(False, e.status, str(e), **e.fields)
        except Exception as e:  # noqa: BLE001
            return result(False, "unverified", f"unexpected {type(e).__name__}: {shown(e, 300)}")
        finally:
            _END.reset(token)
    return call


def left():
    """Seconds that the running call still has."""
    end = _END.get()
    return CALL_S if end is None else max(0.0, end - time.monotonic())


def find(program):
    for folder in FOLDERS:
        path = f"{folder}/{program}"
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise No(f"{program} is not installed")


def session_env():
    """The environment for a program that talks to the user's session; refuses where there is none."""
    env = dict(os.environ)
    if guard.MARK in env:
        raise No("this server runs inside a hidden session; the system tools are for the user's own")
    runtime = env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    address = env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
    if f"/{guard.FOLDER}/s-" in address:
        raise No("the session bus is a hidden session's; the system tools are for the user's own")
    if found := re.match(r"unix:path=([^,;]+)", address):
        if not os.path.exists(found[1]):
            raise No("there is no user session bus")
    return plain_env(env)


def plain_env(env=None):
    """No colours, no pager, English messages."""
    env = dict(os.environ if env is None else env)
    return {**env, "LC_ALL": "C.UTF-8", "SYSTEMD_COLORS": "0", "SYSTEMD_PAGER": "", "PAGER": "cat",
            "SYSTEMD_URLIFY": "0"}


def _kill(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        p.wait(1)
    except subprocess.TimeoutExpired:
        pass


def run(program, *args, env=None, limit=ONE_S, most=MOST):
    """Run a program to its end and return its Out. Output beyond `most` bytes is dropped (`cut`)."""
    argv = [find(program), *args]
    limit = min(limit, left())
    if limit <= 0:
        raise Slow("the time for this call is used up")
    end = time.monotonic() + limit
    try:
        p = subprocess.Popen(argv, env=plain_env() if env is None else env, stdin=subprocess.DEVNULL, cwd="/",
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except (OSError, ValueError) as e:
        raise No(f"{program} could not be started: {shown(e, 200)}") from None
    parts, size, done = {p.stdout: [], p.stderr: []}, 0, False
    try:
        with selectors.DefaultSelector() as ready:
            for pipe in parts:
                ready.register(pipe, selectors.EVENT_READ)
            while ready.get_map() and size <= most:
                wait = end - time.monotonic()
                if wait <= 0:
                    raise Slow(f"{program} gave no answer within {limit:.0f} s")
                for key, _ in ready.select(wait):
                    data = os.read(key.fd, 65536)
                    if data:
                        parts[key.fileobj].append(data)
                        size += len(data)
                    else:
                        ready.unregister(key.fileobj)
        cut = size > most
        if not cut:
            try:
                p.wait(max(0.01, end - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise Slow(f"{program} did not end within {limit:.0f} s") from None
        done = not cut
        return Out(0 if cut else p.returncode, b"".join(parts[p.stdout]), b"".join(parts[p.stderr]), cut)
    finally:
        if not done:
            _kill(p)
        p.stdout.close()
        p.stderr.close()


def failed(program, out):
    """The refusal that a program's own message stands for."""
    said = shown((out.err.strip() or out.out.strip()), 300) or f"exit code {out.code}"
    if _AUTH.search(said):
        return No(f"needs authorisation, which is never asked for: {said}")
    return No(f"{program}: {said}")


def good(program, *args, **kw):
    """The output of a program that must succeed."""
    out = run(program, *args, **kw)
    if out.code:
        raise failed(program, out)
    return out.out


def clean(text):
    """One line without control characters, invisible marks or halves of characters."""
    text = str(text).replace("\r\n", "\n").strip("\n").replace("\n", " \u23ce ").replace("\t", " ")
    return "".join(c if c.isprintable() or c == "\u00a0" else "?" for c in text if unicodedata.category(c) != "Cf")


def short(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def shown(text, limit=200):
    """Text from outside, ready to leave: masked, then cleaned, then cut. limit None: all that mask looks at."""
    said = clean(mask(str(text)))
    return said if limit is None else short(said, limit)


def word(name, value, limit=256, empty=False):
    """Refuse a name that a program could take for an option, or that holds control characters."""
    if not isinstance(value, str) or (not value and not empty):
        raise No(f"{name} is missing")
    if len(value) > limit or any(unicodedata.category(c) in ("Cc", "Cs", "Cf", "Zl", "Zp") for c in value):
        raise No(f"{name} must be at most {limit} characters without control characters")
    if value.startswith("-"):
        raise No(f"{name} must not begin with '-'")
    return value


def one_of(name, value, allowed):
    if value not in allowed:
        raise No(f"{name} must be one of: {', '.join(allowed)}")


def fitting(lines, budget=BUDGET):
    """The first lines that fit into `budget` characters, and how many did not."""
    kept, size = [], 0
    for line in lines:
        size += len(line) + 4              # quotes, comma and blank of the JSON
        if size > budget and kept:
            break
        kept.append(line)
    return kept, len(lines) - len(kept)


def scaled(asked, default):
    """The budget of a list: larger only when the caller asked for more than the default."""
    return int(BUDGET * max(1, asked / default))


def settle(read, wanted, seconds):
    """Read a state until it is the wanted one. (last state or None, why it could not be read)."""
    end = time.monotonic() + min(seconds, left())
    state, why = None, ""
    while True:
        try:
            state, why = read(), ""
            if wanted(state):
                return state, ""
        except No as e:
            why = str(e)
        if time.monotonic() >= end:
            return state, why
        time.sleep(0.1)
