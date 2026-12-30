# labhand — configuration, MCP server, design invariants, VMResult and package map in full

Moved here from `CLAUDE.md` (2026-11-23) with the same facts; `.claude/rules/` keeps the short form, one file per area.

## Configure (once)

`labhand` reads, by default, a `.env` and `.ssh_keys/` **next to the package**
(repo root). Override with env vars `LABHAND_ENV` / `LABHAND_SSH_KEY`.

- **Hosts are a named inventory** (`labhand/hosts.py`, example in `.env.example`):
  `LABHAND_HOSTS=kali,windows` and per host `<NAME>_HOST`, `<NAME>_USER`, `<NAME>_OS`
  (`linux` | `windows`), optional `<NAME>_PYTHON`, `<NAME>_UTM_VM` or `<NAME>_LIBVIRT_VM`, `<NAME>_GHIDRA_HEADLESS`
  (absolute path of `analyzeHeadless` on a linux host; overrides the lookup of `linux_ghidra`),
  `<NAME>_PYTHON_ARM64` (a windows host: native ARM64 `python.exe` with frida, for
  `win_frida(python="arm64")`). Without
  `LABHAND_HOSTS` the old keys still work unchanged: `kali` from `KALI_HOST` /
  `KALI_USER` (+ `KALI_PYTHON`), `windows` from `WIN_HOST` / `WIN_USER` (+ `WIN_PYTHON_EXE`).
  An unset `KALI_PYTHON` / `WIN_PYTHON_EXE` is derived from that user
  (`hosts.legacy_python`); when nothing is there, the error names the key to set.
- **Working directory** on every host: `LABHAND_WORKDIR` (default `samples`, relative to
  the SSH user's home, letters/digits/`._-/` only). Every tool starts there, relative
  paths resolve there, spills / jobs / uploads land there. "samples/" in this file means it.
- **Scratch prefix**: `LABHAND_SCRATCH_PREFIX` (default `_lh_`) starts every per-call
  scratch name (see the invariants). `random` = a per-process random prefix of the same
  class (`_` + two lowercase letters + `_`, never `_lh_`); any other value is used verbatim
  (1-16 letters, digits, `._-`, not starting with `-` or `.`; a bad value makes every tool
  that writes a scratch file return `ok=False` naming the variable). Set, it also replaces the
  leading `_` of spill names and of the run_cmd snapshot temp files (`/tmp/_pre.<pid>`). With the variable set, the session-1 scheduled task is named `<prefix><stem>_<token>` too; unset, it keeps its `labhand_<stem>_<token>` name.
  Why: a sample in the workdir sees these names (A14, `docs/LAB-FINGERPRINTS.md`).
- `.env`, `.env.*`, `.ssh_keys/`, and any private key are **git-ignored — never commit
  them.** This repo is public.

## MCP server — expose the Muscle to any MCP client

```bash
pip install -e ".[mcp]"        # mcp >= 1.7; SDK 1.x (FastMCP) and 2.x (MCPServer) both work
LABHAND_ENV=... LABHAND_SSH_KEY=... labhand-mcp      # stdio; = python -m labhand.mcp_server
```
Each tool in `docs/TOOLS.md` is published as an MCP tool; screenshots come back as image content.
Every tool declares all four MCP hints (readOnly / destructive / idempotent /
openWorld): `read_file`, `win_windows`, `win_screenshot`, `win_ui_tree`, `vm_status`, `linux_capa`, `linux_yara`, `linux_vol`, `linux_ui_tree`, `linux_ui_screenshot` are read-only;
everything else is destructive. Keep this when adding a tool (`tests/` enforces it).

Every tool also declares two **provenance keys** in its MCP `_meta` (for Mast, a proxy
that makes sample-derived output safe to show an agent; register a tool through the `_tool`
decorator of `labhand/mcp_server.py`, whose keywords `channel` and `consequential` are required):
- `io.mast/channel`: `"untrusted"` when the result can carry text or images produced on a
  VM, by a sample or by an analysis tool run on a sample (command output, file content,
  capa / yara / volatility / Ghidra / gdb / Frida output, window and UI-tree text,
  screenshots, job tails, file and job names from a VM, SSH/SFTP error text); `"trusted"`
  only for labhand-computed status no VM text reaches: today `vm_status` alone (utmctl on
  the Mac, virsh on a libvirt host). When unsure: untrusted.
- `io.mast/consequential`: `true` for VM power / snapshot actions (`vm_start`, `vm_stop`,
  `vm_revert`, `vm_snapshot`) and for moving files across the lab boundary (`upload_file`,
  `download_file`); `false` for everything else (running and observing samples is the
  point of the lab).
mcp 2.x and mcp 1.x whose tool decorator takes `meta=` get it there; an older 1.x (>= 1.7) gets it through
the server's `list_tools`. `tests/test_mast_provenance.py` enumerates the tools and fails on
a missing or invalid key (measured on mcp 2.3.0, 1.30.0, 1.9.4).
The server registers as `labhand`. See `labhand/mcp_server.py`.

## Design invariants (do not break)

- **No interpretation.** Tools return raw output; the Brain concludes.
- **Real, tree-killing timeouts** on every host — a killed call never leaves a process
  running on the VM.
- **Windows background jobs are created through WMI** (`Win32_Process.Create`) and run
  by a per-job launcher: a `Start-Process` child of the SSH session dies ~1 s after the
  call returns, and a one-line `& echo %errorlevel%` is expanded before the command
  runs (it logged `exit 3` as 0). `job_poll(stop=True)` kills the whole tree. Measured
  2026-11-10; `tests/test_jobs.py`.
- **Windows GUI work runs in the interactive session (session 1)** via a scheduled
  task; an SSH login lands in session 0 which has no visible desktop.
- **Large output spills to a per-call file** on the VM; page it back with `read_file`.
- **Every scratch file is per call and removed after it.** A script / command file /
  launcher / config / screenshot a tool writes to the workdir and then runs or reads is
  named `<prefix><stem>_<time_ns>_<pid>_<rand8>[.ext]` (`remote.scratch_name`, same scheme as
  the spill names; `<prefix>` = `LABHAND_SCRATCH_PREFIX`, default `_lh_`), its reader gets
  that name (argv, or formatted into the driver), and
  `remote.remove_quiet` deletes it in a `finally`; the session-1 scheduled task is
  `labhand_<stem>_<token>`, or `<prefix><stem>_<token>` once `LABHAND_SCRATCH_PREFIX` is set
  (`remote.session1_task_name`). Several labhand processes share one host: a fixed name lets one
  call run another's script (found 2026-11-20). `tests/test_scratch_unique.py`.
  Build or match a scratch name only through `labhand.output` (`scratch_name`,
  `scratch_prefix`, `scratch_re` / `SCRATCH_RE`, `scratch_prefix_re` / `_glob`), never a
  literal `_lh_`: with `random` every process draws its own prefix, so linux_ui's
  `<prefix>ui_<session>` lookup falls back to the whole random class when this process's own
  dir does not exist (the own dir always wins), and a session another process started is
  still found. The run_cmd / run_script / linux_gdb new-file report leaves out only names
  labhand on this Mac **owns** (`output.scratch_owned`: every exact name `scratch_name` /
  a spill issues, or a hand-built one passed to `output.own_names`, is registered in this
  process and as an empty marker in the private mode-0700 `$TMPDIR/labhand-scratch-<uid>/`,
  owned until `remove_quiet` + 120 s, at most a day): a sample's file named in the scratch
  shape, even with a live call's token, is reported. `tests/test_mast_fingerprint.py` re-runs
  `test_scratch_unique.py` under `_zz_` and `random` and fails on any `_lh_` left.
- **One pooled SSH connection per host**, reused; a network blip is retried here, not
  surfaced as a failure.
- **A failure is a `VMResult(ok=False)`, never an exception.** Every public tool (each MCP
  tool and the same function called as a library) is decorated with
  `labhand._result.public_tool`: an `Exception` that escapes it (host unreachable, SSH/SFTP
  session broken: OSError incl. socket timeouts, paramiko errors, EOFError; or any other
  unexpected error) comes back as `ok=False`, summary `<tool> on <host>: <ExcClass>: <message>`,
  the traceback tail in `detail`. `KeyboardInterrupt` / `SystemExit` still propagate. A result
  the tool returns itself (its own `ok=False` wording, `waiting`, `image`) is passed through
  untouched; the retry ladder above runs first. Decorate every new public tool;
  `tests/test_conn_fail.py` enumerates the MCP server's tools and fails on one that raises.
- **The lab is free-action; network isolation is the boundary.** Security/system
  configuration on the VMs (Defender, firewall, registry, services, ACLs, accounts,
  `cipher`, a root shell) may be changed freely. The `labhand.safety` filter refuses
  exactly three disk-wrecking commands: recursive delete of `/`, `mkfs` / `diskpart`,
  `format X:`. What keeps a sample in the lab is the UTM / libvirt network setup, documented in
  `docs/LAB-ISOLATION.md` and applied by the human.

## Use it (for an AI)

```python
import labhand
from labhand import shell, windows, linux, jobs

r = shell.run_cmd("uname -a")          # -> VMResult
print(r.ok, r.summary, r.detail)

windows.win_screenshot()               # r.image = {"media_type","data"(base64)}
windows.win_windows(match="Error")     # read the Windows desktop as text (cheap)
```

### `VMResult` (what every tool returns)

| field | meaning |
|---|---|
| `ok` | did the call succeed |
| `summary` | one short line (headline) |
| `detail` | the raw output (large output spills to a VM file; page it with `read_file`) |
| `known` | measured facts worth keeping |
| `match` | what the injected matcher found in the raw output (see below); else `None`. `flag` is its deprecated alias (`r.flag`, `VMResult(..., flag=)` still work) |
| `info` | the text actually shown, for novelty accounting |
| `image` | `{media_type, data}` for screenshot/picture tools, else `None` |
| `waiting` | the step is legitimately waiting on a running job |

### `set_matcher` — inject what a "win string" looks like

The library does not know what a flag is. A Brain that cares teaches it once:

```python
import re, labhand
labhand.set_matcher(lambda t: (re.search(r"WIN\{[^}]+\}", t) or [None])[0])
```

Afterwards tools fill `VMResult.match` when the pattern appears in raw output.

## Map of the package

`labhand/`: `hosts.py` (the host inventory), `remote.py` (SSH/SFTP pool), `shell.py` (run/read), `windows.py`
(facade: re-exports every Windows tool and helper, same objects, so `labhand.windows.<name>` keeps
working) over `windows_desktop.py` (`win_windows`, `win_screenshot`, `win_gui_run`), `windows_ui.py`
(`win_ui_tree`, `win_ui_click`, `win_ui_type`, `win_key`, `win_ui_seq`), `windows_frida.py` (`win_frida`)
and `_windows_common.py` (shared helpers: `_session1`, `_sync_to_windows`, screenshot snippet; the tool
modules call them as `_wc.<name>`, so a test patches `labhand._windows_common.<name>`, not the facade;
`tests/test_windows_split.py`), `linux.py`, `linux_ui.py` (GUI as text through AT-SPI), `jobs.py`, `utm.py` (VM power, disposable sessions; `_libvirt.py` = its `virsh` backend), `images.py`, `output.py` (per-call spill files),
`safety.py`, `_result.py` (`VMResult`, `set_matcher`), `config.py`, `mcp_server.py`.

`labhand/desktop/`: the separate MCP server `labhand-desktop` (`docs/DESKTOP.md`), which imports none of the modules
above. `server.py` (the tools), `session.py` (starts, asks and ends a session; every failure becomes an answer),
`lines.py` (a child process spoken to in JSON lines, with time limits), `limits.py` (settings, free memory and
processes), `watcher.py` (owns the session and outlives the server), `helper.py` (inside the session, system Python:
trees, refs, actions, texts), `gestures.py` (pointer, keys and text as requests, and what changed after them),
`windows.py` (placing windows, choosing what a picture shows), `place.py` (where a node is on the screen and what covers
it), `proof.py` and `boxes.py` (its true place by what lights up), `press.py` (asks the program what was pressed before
the button is let go), `engine.py` (the virtual pointer, keyboard and clipboard over Mutter), `keys.py` (names of keys),
`picture.py` (screen casts to PNG), `reading.py` (text from a picture by tesseract: places, search, masks, caps) over
`paper.py` (makes dark letters on white of a screen), `recording.py` (the server's side of a recording), `recorder.py`
(the process in the session that writes and checks the video), `videos.py` (its files: limits, handing out),
`answers.py` (the form of an answer), `extension.js` (the shell's side: places of windows), `atspi.py` (AT-SPI over
D-Bus), `guard.py` (what "hidden" means, and the refusal of all else), `procs.py` (ends processes, removes folders),
`workflow.py` (keeps the session's steps and saves them), `workflow_file.py` (the file: its form, limits and checks),
`workflow_run.py` (the replay), `naming.py` (inside the session: names a node, window or point and finds it again).
With `--real` or `--real-only` (`docs/DESKTOP-REAL.md`) also `real.py` (the server's side), `real_target.py` (where the
user's session is, the locks, the halt), and beside that session `real_helper.py` (what is asked before a request),
`real_screen.py` (the windows, with and without the extension), `real_gestures.py` (the requests, with the guard before
every input), `real_guard.py` (what is never touched), `real_window.py` (what a window holds, and
which one gets an input), `real_engine.py` (the user's hand, letting go, the user's clipboard), `real_drag.py` (where the
button of a drag is let go); `real_command.py` is the user's own command `labhand-desktop-real`, which no server uses.
With `--system` also `system.py` (the tools for the user's own machine), over `system_services.py` (units, journal),
`system_processes.py`, `system_sound.py` (sound, notifications), `system_settings.py`, `system_guard.py` (what is never
stopped), `system_mask.py` (hides secrets) and `system_run.py` (programs with a time limit).

`skills/`: the agent skills, one `skills/<name>/SKILL.md` each — the **single source**,
hand-edited markdown (`binary-analysis`: the analysis discipline R1-R10 and technique
notes; `vuln-research`: memory-safety triage). `python skills/sync.py` copies them to
`.claude/skills/` (generated but committed, so a fresh clone has the project skills;
`tests/test_skills.py` fails if it drifts from `skills/`; `--dest DIR` for other skill
dirs, `--check` reports drift). Never edit the copies.

`docs/`: `LAB-ISOLATION.md` (the lab's network boundary),
`LAB-FINGERPRINTS.md` (A14: what a sample in the workdir can see of labhand / the lab, risk,
mitigation).

`macos/`: everything for a Mac host, with `labhand/macos/` (the UTM backend of `utm.py`): `macos/README.md`.

`tests/`: VM-free unit tests (`pytest`). License: Apache-2.0.

## Research workspace

For the feasibility-evidence study, read `research/CLAUDE.md` and `research/STATUS.md` first. API costs belong to the separate research harness; the deterministic `labhand` library still makes no model calls.
