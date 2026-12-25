---
paths:
  - "labhand/**/*.py"
---
# The library `labhand/`

Full text of each rule: `docs/DESIGN.md`, "Design invariants".

- **Every public tool** is decorated with `labhand._result.public_tool`, which turns an escaping exception into
  `VMResult(ok=False)`. `tests/test_conn_fail.py`.
- **`VMResult` fields:** `ok`, `summary` (one line), `detail` (raw), `known` (measured facts), `match` (what the
  matcher given to `labhand.set_matcher(fn)` found; `flag` is its deprecated alias), `info` (the text shown, for
  novelty), `image` (`{media_type, data}`), `waiting` (legitimately waiting on a job).
- **Hosts:** a tool branches on the host's OS, never its name. `host` omitted means the first host, for `win_*` and
  `linux_*` the first of that OS. An unknown host is `ok=False` listing the known ones, before any connection.
- **Timeouts are real** on every host and kill the whole process tree.
- **Large output spills** to a per-call file on the VM; the caller pages it with `read_file`.
- **Scratch files are per call:** `<prefix><stem>_<time_ns>_<pid>_<rand8>`, built and matched only through
  `labhand.output` (never a literal `_lh_`) and removed in a `finally`. The new-file report hides only names labhand
  owns. `tests/test_scratch_unique.py`, `tests/test_mast_fingerprint.py`.
- **One pooled SSH connection per host** (`labhand/remote.py`); a network blip is retried, not surfaced.
- **`labhand/safety.py` refuses only** recursive delete of `/`, `mkfs` / `diskpart` and `format X:`.
