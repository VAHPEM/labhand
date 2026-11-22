# -*- coding: utf-8 -*-
"""labhand.output — paging limits and spilling large output to a file on the host."""
import os
import re
import secrets
import threading
import time

from . import remote, config
from .hosts import workdir as _wd, workdir_win as _wdw  # noqa: F401
from ._result import VMResult, SLICE  # noqa


def _clamp_page(length):
    """A paging tool must never hand back more than the Brain will actually be shown,
    or its own "next offset" becomes a lie (measured ch6, 2026-09-23: 12000 requested,
    3500 shown, 8500 silently skipped every page). Returns (length, note)."""
    from . import config
    n = int(length or SLICE)
    if n > config.PAGE_MAX:
        return config.PAGE_MAX, (f"  (asked for {n}, capped to {config.PAGE_MAX} - that "
                                 "is all one turn can show you; continue from the "
                                 "offset below)")
    return n, ""


# how much raw output a single tool call returns inline before it spills to a
# host file that the Brain pages through with read_file
SLICE = 4000


# Spill names must be unique per CALL, not per process. Until 2026-11-20 a counter
# (`_SPILL_N`) restarted at _001 in every Python process, so two labhand processes
# (two MCP servers, two library scripts, or one run after another) both wrote
# `_ghidra_001.txt` and one silently overwrote the other's output (measured live).
# The name now carries the wall clock in ns (kept strictly increasing within this
# process under the lock, so two calls in one ns still differ), the pid (another
# process) and 32 random bits (pid reuse, clock steps, a frozen clock).
_SPILL_LOCK = threading.Lock()
_SPILL_LAST_NS = [0]
_STEM_BAD = re.compile(r"[^A-Za-z0-9._-]")
_STEM_MAX = 48                 # job_ + a 40-char job name stays whole


def _after_fork_in_child():
    # a fork taken while another thread held the lock would leave it held forever
    global _SPILL_LOCK, _OWN_LOCK
    _SPILL_LOCK = threading.Lock()
    _OWN_LOCK = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_in_child)


def _clean_stem(stem, default="out"):
    stem = _STEM_BAD.sub("_", str(stem or ""))[:_STEM_MAX].strip(".") or default
    return stem.replace("..", "_")


def _unique_token():
    """`{time_ns}_{pid}_{rand8}`: unique per call, across threads and processes."""
    with _SPILL_LOCK:
        ns = max(time.time_ns(), _SPILL_LAST_NS[0] + 1)
        _SPILL_LAST_NS[0] = ns
    return f"{ns}_{os.getpid()}_{secrets.token_hex(4)}"


# OWNERSHIP of scratch names (review F4, 2026-11-22). The new-file report of run_cmd /
# run_script / linux_gdb leaves labhand's own scratch files out (a concurrent call's script is
# not this command's output). Until now it left out every name of the scratch SHAPE, so a
# sample that named its drop `_lh_x_<19 digits>_1_deadbeef.exe` (under `random`: any
# `_??_...`) was never reported to the agent (A14). Now a name is left out only when labhand
# on THIS machine issued exactly that name (scratch_name / _spill_name register it; names
# built by hand from scratch_token go through own_names): by this process (an in-memory
# table) or by another labhand process of the same user (an empty marker file per name in a
# private mode-0700 directory on this machine, `$TMPDIR/labhand-scratch-<uid>/`, which a
# sample on a VM cannot reach). Exact names, not tokens: a sample that sees a live
# `_lh_script_<tok>.py` and drops `_lh_x_<tok>.exe` next to it is still reported. A name stays
# owned while its file may exist: until `release_names` (remote.remove_quiet, after the
# call's cleanup) plus a grace of _OWN_GRACE seconds (another call that snapshotted the file
# just before its removal still parses its report), at most _OWN_TTL seconds (spills are never
# removed: their name stays owned for a day). A re-created copy of a name labhand used is
# therefore left out only inside that window.
_OWN_LOCK = threading.Lock()
_OWNED = {}                     # name -> [issued (time.time()), released (time.time()) or None]
_OWN_GRACE = 120.0
_OWN_TTL = 86400.0
_OWN_MAX = 20000                # in-memory entries before the expired ones are dropped
_OWN_DIR = []                   # [path or None], resolved once; a test may preset it
_OWN_SWEEP = [0]
_NAME_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,200}$")   # one path component


def _own_dir():
    """The private marker directory, or None (then ownership is per process only)."""
    with _OWN_LOCK:
        if _OWN_DIR:
            return _OWN_DIR[0]
        path = None
        try:
            import stat
            import tempfile
            uid = os.getuid()
            cand = os.path.join(tempfile.gettempdir(), f"labhand-scratch-{uid}")
            try:
                os.mkdir(cand, 0o700)
            except FileExistsError:
                pass
            st = os.lstat(cand)
            # a dir another user planted (shared /tmp) or a symlink is never trusted
            if (stat.S_ISDIR(st.st_mode) and st.st_uid == uid
                    and not (st.st_mode & 0o077)):
                path = cand
        except Exception:  # noqa: BLE001 - no getuid (Windows), read-only tmp, ...
            path = None
        _OWN_DIR.append(path)
        return path


def own_names(names):
    """Register scratch names labhand built by hand from `scratch_token()` as its own."""
    for n in names or ():
        _own_name(os.path.basename(str(n or "")))


def _own_name(name):
    if not _NAME_OK.match(name):
        return
    now = time.time()
    with _OWN_LOCK:
        _OWNED[name] = [now, None]
        if len(_OWNED) > _OWN_MAX:
            for t, (iss, rel) in list(_OWNED.items()):
                if now - iss > _OWN_TTL or (rel is not None and now - rel > _OWN_GRACE):
                    del _OWNED[t]
        _OWN_SWEEP[0] += 1
        sweep = _OWN_SWEEP[0] % 256 == 1
    d = _own_dir()
    if not d:
        return
    try:
        os.close(os.open(os.path.join(d, name), os.O_WRONLY | os.O_CREAT, 0o600))
        if sweep:
            _sweep_markers(d, now)
    except OSError:
        pass


def _sweep_markers(d, now):
    for e in os.scandir(d):
        try:
            age = now - e.stat(follow_symlinks=False).st_mtime
            if age > _OWN_TTL or (e.name.endswith("~rm") and age > _OWN_GRACE):
                os.unlink(e.path)
        except OSError:
            pass


def release_names(names):
    """The files of these scratch names were removed: they stay owned only for the grace
    period (`scratch_owned`)."""
    toks = {os.path.basename(str(n or "")) for n in names or ()}
    toks = {t for t in toks if _NAME_OK.match(t)}
    if not toks:
        return
    now = time.time()
    with _OWN_LOCK:
        for t in toks:
            if t in _OWNED and _OWNED[t][1] is None:
                _OWNED[t][1] = now
    d = _own_dir()
    if not d:
        return
    for t in toks:
        try:
            # the marker becomes `<name>~rm` dated now (`~` never occurs in a scratch name)
            os.replace(os.path.join(d, t), os.path.join(d, t + "~rm"))
            os.utime(os.path.join(d, t + "~rm"))
        except OSError:
            pass


def _name_owned(tok):
    if not _NAME_OK.match(tok):
        return False
    now = time.time()
    with _OWN_LOCK:
        ent = _OWNED.get(tok)
    if ent is not None:
        iss, rel = ent
        return now - iss <= _OWN_TTL and (rel is None or now - rel <= _OWN_GRACE)
    d = _own_dir()
    if not d:
        return False
    for suffix, life in (("", _OWN_TTL), ("~rm", _OWN_GRACE)):
        try:
            st = os.lstat(os.path.join(d, tok + suffix))
        except OSError:
            continue
        if now - st.st_mtime <= life:
            return True
    return False


def scratch_owned(name):
    """True when `name` is a scratch name (`scratch_re`) that labhand on this machine issued
    and whose file may still exist: only such a name is left out of a new-file report. A
    name of the same shape a sample made up (even with a live token) is NOT owned (review F4)."""
    name = str(name or "")
    return bool(scratch_re().match(name)) and _name_owned(name)


def _spill_name(stem):
    """`_{stem}_{time_ns}_{pid}_{rand8}.txt`: one path component made only of
    LABHAND_WORKDIR's characters (letters, digits, `._-`), at most ~90 chars. With
    LABHAND_SCRATCH_PREFIX set, the leading `_` becomes that prefix (`<prefix>{stem}_...`),
    so a spill no longer differs from the deployment's own scratch names."""
    name = f"{scratch_lead()}{_clean_stem(stem)}_{_unique_token()}.txt"
    _own_name(name)
    return name


# Per-call SCRATCH files (a script, a command file, a launcher, a config, a screenshot)
# share the spill scheme. Until 2026-11-20 they had FIXED names (`_script.sh`,
# `_win_cmd.txt`, `_gdb_user.py`, `_frida.js`, ...): two labhand processes calling the same
# host raced, B's write landing between A's write and A's exec, so A ran (and reported)
# B's script. Every scratch name now starts with the scratch prefix and ends with the
# unique token; the caller removes the file after the call on every path
# (remote.remove_quiet).
#
# The prefix is LABHAND_SCRATCH_PREFIX (A14, docs/LAB-FINGERPRINTS.md: a sample in the
# workdir can list it and learn that labhand drives the lab):
#   unset / empty  -> `_lh_` (the default, unchanged)
#   `random`       -> a per-process random prefix of the same character class: `_` + two
#                     lowercase letters + `_` (e.g. `_qe_`), drawn once per process
#   anything else  -> used verbatim; 1-16 chars of letters, digits and `._-`, starting
#                     with a letter, digit or `_` (never `-` or `.`: argv / hidden files)
# It is read at call time, so a test or a host change of the variable takes effect; the
# random draw is cached per process, so the names one process writes and the names it
# later matches (cleanup, the new-file filter, linux_ui session dirs) agree.
SCRATCH_PREFIX = "_lh_"                     # the default; scratch_prefix() is the live one
_PREFIX_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,15}$")
_RANDOM_PREFIX_RE = r"_[a-z]{2}_"           # the class `random` draws from (regex)
_RANDOM_PREFIX_GLOB = "_[a-z][a-z]_"        # the same class as a shell glob
_RANDOM_PREFIX = []                         # this process's draw (filled on first use)


class ScratchPrefixError(ValueError):
    """LABHAND_SCRATCH_PREFIX holds a value labhand cannot use safely."""


def _prefix_setting():
    raw = os.environ.get("LABHAND_SCRATCH_PREFIX", "").strip()
    if not raw:
        return SCRATCH_PREFIX, False
    if raw.lower() == "random":
        if not _RANDOM_PREFIX:
            draw = SCRATCH_PREFIX
            while draw == SCRATCH_PREFIX:   # never the default itself (1 in 676)
                draw = "_" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz")
                                     for _ in range(2)) + "_"
            _RANDOM_PREFIX.append(draw)
        return _RANDOM_PREFIX[0], True
    if not _PREFIX_OK.match(raw) or ".." in raw:
        raise ScratchPrefixError(
            f"LABHAND_SCRATCH_PREFIX={raw!r}: use 1-16 letters, digits or ._- (not starting "
            "with - or .), or 'random'")
    return raw, False


def scratch_lead():
    """The lead of labhand's OTHER own names (spill files, the new-file snapshot temp
    files): `_` when LABHAND_SCRATCH_PREFIX is unset (the names stay what they were),
    else the scratch prefix."""
    if not os.environ.get("LABHAND_SCRATCH_PREFIX", "").strip():
        return "_"
    return scratch_prefix()


def scratch_prefix():
    """The scratch prefix this process writes (LABHAND_SCRATCH_PREFIX; default `_lh_`)."""
    return _prefix_setting()[0]


def scratch_prefix_random():
    """True when LABHAND_SCRATCH_PREFIX=random (matching then accepts the whole class)."""
    return _prefix_setting()[1]


def scratch_prefix_re():
    """A regex fragment (valid in Python `re` AND POSIX ERE) for the prefix of a scratch
    name labhand may have written: the configured prefix, or with `random` any prefix of
    the random class (another labhand process on the host drew another one)."""
    pre, rnd = _prefix_setting()
    if rnd:
        return _RANDOM_PREFIX_RE
    return pre.replace(".", "[.]")          # the only ERE/re metacharacter the class allows


def scratch_prefix_glob():
    """The same as a shell glob (bash): the literal prefix, or the random class."""
    pre, rnd = _prefix_setting()
    return _RANDOM_PREFIX_GLOB if rnd else pre


def scratch_re():
    """Compiled: a whole scratch name `<prefix><stem>_<time_ns>_<pid>_<rand8>[.ext]`."""
    return re.compile(r"^" + scratch_prefix_re()
                      + r"[A-Za-z0-9._-]*?_\d{10,}_\d+_[0-9a-f]{8}(\.[A-Za-z0-9]+)?$")


class _ScratchRE:
    """`SCRATCH_RE.match(name)` kept for callers / tests: follows the live prefix."""

    def match(self, name):
        return scratch_re().match(name)

    def fullmatch(self, name):
        return scratch_re().fullmatch(name)

    @property
    def pattern(self):
        return scratch_re().pattern


SCRATCH_RE = _ScratchRE()


def scratch_name(stem, ext=""):
    """`<prefix>{stem}_{time_ns}_{pid}_{rand8}[.ext]` (prefix: `scratch_prefix()`, default
    `_lh_`): a per-call scratch file name, one path component of letters, digits and `._-`
    only, so it needs no quoting in bash, cmd.exe or PowerShell (it is still quoted where a
    path is built)."""
    ext = re.sub(r"[^A-Za-z0-9]", "", str(ext or ""))
    name = (f"{scratch_prefix()}{_clean_stem(stem, 'tmp')}_{_unique_token()}"
            + (f".{ext}" if ext else ""))
    _own_name(name)
    return name


def _spill(host, text, stem="out"):
    """The ONE way a tool hands back output longer than it can show inline.

    Two failures this replaces, both measured on real runs:
      * EVERY large run_cmd/run_script spilled to the SAME `_cmd_out.txt`. The Brain
        noted "full output -> samples/_cmd_out.txt", ran another big command, then
        read that path back and silently got the OTHER command's output. ch6 run 2
        step 29 did exactly this: its own note says it was fetching the sed 869-1140
        output, and it read step 28's instead. No error, no warning, wrong data.
      * win_windows / win_gui_run / a former PDF tool just did text[:SLICE] - everything past
        4000 characters was gone with no way to ask for it.

    Returns (inline_text, saved_path_or_None); the name is unique to THIS call, also
    across processes and threads: `_{stem}_{time_ns}_{pid}_{rand8}.txt` (see
    `_spill_name`), e.g. `samples/_cmd_out_1763650000123456789_4242_9f3a1c0e.txt`.
    """
    # SLICE (4000) is the default PAGE size for read_file; it is NOT the size of
    # what one turn can SHOW. That is config.OBS_CAP_NEWEST (12000). head + marker +
    # tail must stay under it, or render_state trims the result again on its way into
    # the prompt.
    if len(text) <= SLICE:
        return text, None                      # tiny: no host file needed
    from . import config as _cfg
    budget = max(int(getattr(_cfg, "OBS_CAP_NEWEST", 12000)) - 1900, SLICE)
    tail_n = 1200
    name = _spill_name(stem)
    # ALWAYS persist output larger than one PAGE, so it can be paged back on a LATER
    # turn once the observation window has trimmed it. Regression measured 2026-09-23:
    # a version that "saved nothing when it fits the window" showed a 6000-char result
    # in full THIS turn but left no file, so the next turn (window trimmed to 1400) the
    # Brain had to RE-RUN the command to see it again. Callers that keep `saved` put the
    # path in their KNOWN line, so it survives in the ledger.
    saved = _save_to_host(host, name, text)
    if len(text) <= budget + tail_n:
        return text, saved                     # fits one turn: show whole, file kept
    host_arg = f', host="{host}"'                # always explicit: no host name is special
    if saved:
        where = (f'FULL output is {len(text)} chars; this is the head and tail. '
                 f'Read the rest with read_file(path="{name}"{host_arg})')
    else:
        where = f"{len(text)} chars total; saving the full copy FAILED, so the middle is lost"
    return text[:budget] + f"\n...[{where}]...\n" + text[-tail_n:], saved


def _save_to_host(host, name, data):
    """Persist a full (possibly large) output to samples/<name> on the VM via SFTP
    (write_remote), so the Brain can page it later with read_file. Best-effort.
    NOTE: this used to base64-encode `data` and pass it as a single shell command
    line via ssh_exec() for host="kali" (windows already used write_remote, since
    cmd.exe has no printf/base64). Measured 2026-09-22 (ch5 ntfsm run 7/8): a 403KB
    Ghidra function-list -> 537KB of base64 crammed into one exec_command() call
    overflows the SSH channel itself (paramiko raises EOFError, not a normal shell
    error) - silently swallowed by the except below, so a former PE-overview tool reported "full
    list -> inline above" as if nothing were wrong, when the full list was in fact
    NEVER saved anywhere and only the first SLICE chars were ever visible to the
    Brain. write_remote() (SFTP) has no such command-line-size limit and already
    proved reliable for windows - use it unconditionally for both hosts."""
    try:
        remote.write_remote(f"{_wd()}/{name}", data, host=host)
        return f"{_wd()}/{name}"
    except Exception:  # noqa: BLE001
        return None
