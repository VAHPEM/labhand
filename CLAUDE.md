# CLAUDE.md — labhand

> Read this first: the compact entry point (what labhand is, how to configure it, the tool
> groups, the invariants). Detail lives in the docs it names; open only the part you need.

## What this is

**The Muscle.** A deterministic, `$0` Python library (no model calls) that lets an AI
**operate** lab machines over SSH (a **Kali Linux** VM and a **Windows** VM today, more later).
Every function runs something on a VM and returns the **raw** output as a `VMResult`. It
**never interprets**: no concept of "flag", "challenge" or "task". The Brain is whoever imports it.

## Configure (once)

Reads `.env` + `.ssh_keys/` next to the package (override: `LABHAND_ENV`, `LABHAND_SSH_KEY`).
- **Hosts** = named inventory (`labhand/hosts.py`, example `.env.example`): `LABHAND_HOSTS=kali,windows`,
  per host `<NAME>_HOST`, `_USER`, `_OS` (`linux`|`windows`), optional `_PYTHON`, `_UTM_VM` or `_LIBVIRT_VM`,
  `<NAME>_GHIDRA_HEADLESS`, `_PYTHON_ARM64`. Old `KALI_*` / `WIN_*` keys still work.
- **Workdir** `LABHAND_WORKDIR` (default `samples`, under the SSH user's home): every tool starts
  there; spills, jobs, uploads land there. **Scratch prefix** `LABHAND_SCRATCH_PREFIX` (default
  `_lh_`, or `random`). Full rules: `docs/DESIGN.md` § Configure.
- `.env`, `.env.*`, `.ssh_keys/`, private keys are git-ignored: **never commit them** (public repo).

## Use it

```python
from labhand import shell, windows
r = shell.run_cmd("uname -a")      # -> VMResult: r.ok, r.summary, r.detail
windows.win_windows(match="Error")  # read the Windows desktop as text (cheap)
```
`VMResult` fields: `ok`, `summary` (one line), `detail` (raw; large output spills to a VM file,
page it with `read_file`), `known` (measured facts), `match` (what the injected matcher found;
`flag` = deprecated alias), `info` (text shown, for novelty), `image` (`{media_type, data}`),
`waiting` (legitimately waiting on a job). `labhand.set_matcher(fn)` teaches what a win string
looks like; tools then fill `match`.

## Tools (one line per group; full tables: `docs/TOOLS.md`)

`host` = inventory name; omitted = first host (of the right OS for `win_*`/`linux_*`). Tools branch
on OS, never name; an unknown host is `ok=False` listing the known ones, before any connection.
- **Shell** `labhand/shell.py`: `run_cmd`, `run_script`, `read_file`, `upload_file`, `download_file`.
- **Windows desktop / GUI / Frida** `labhand/windows.py` (facade): `win_windows`, `win_screenshot`,
  `win_gui_run`, `win_ui_tree`, `win_ui_click`, `win_ui_type`, `win_key`, `win_ui_seq`, `win_frida`.
- **Linux** `labhand/linux.py`: `linux_gui_run` (Xvfb), `linux_gdb`, `linux_ghidra` (headless; prefer
  it over Ghidra GUI), `linux_capa`, `linux_yara`, `linux_vol`.
- **Linux GUI as text (AT-SPI)** `labhand/linux_ui.py`: `linux_ui_start/tree/click/type/screenshot/stop`;
  `docs/LINUX-UI.md`. On an unknown app call `linux_ui_tree(summary=True)` first.
- **VM power** `labhand/utm.py` (`utmctl` on the Mac; `virsh` for a libvirt host): `vm_status`,
  `vm_start`, `vm_stop`, `vm_revert`, `vm_snapshot`; `docs/UTM.md`, `docs/LIBVIRT.md`.
- **Jobs** `labhand/jobs.py`: `job_start`, `job_poll`.
- **Mac host**: Cua Driver behind the `labhand-mac` MCP server (`mcp__labhand-mac__<tool>`), not
  labhand code; load only the step's tool schemas; `docs/MAC-HOST.md`, skill `mac-host`.

## MCP server

`pip install -e ".[mcp]"`, then `labhand-mcp` (stdio; = `python -m labhand.mcp_server`, registers as
`labhand`). Every tool declares all four hints (readOnly/destructive/idempotent/openWorld):
read-only = `read_file`, `win_windows`, `win_screenshot`, `win_ui_tree`, `vm_status`, `linux_capa`,
`linux_yara`, `linux_vol`, `linux_ui_tree`, `linux_ui_screenshot`; everything else destructive.
Every tool also carries `_meta` `io.mast/channel` (`trusted` only for `vm_status`; when unsure:
untrusted) and `io.mast/consequential` (true for `vm_start/stop/revert/snapshot`, `upload_file`,
`download_file`). Register through the `_tool` decorator (`channel`, `consequential` required);
`tests/test_mcp_server.py`, `tests/test_mast_provenance.py` enforce it. Detail: `docs/DESIGN.md`.

## Design invariants (do not break; full text: `docs/DESIGN.md`)

- **No interpretation.** Raw output; the Brain concludes.
- **Real, tree-killing timeouts** on every host: a killed call leaves no process on the VM.
- **Windows background jobs via WMI** `Win32_Process.Create` + per-job launcher (a `Start-Process`
  child dies ~1 s after SSH returns; `& echo %errorlevel%` is pre-expanded); `job_poll(stop=True)`
  kills the tree. `tests/test_jobs.py`.
- **Windows GUI work runs in session 1** via a scheduled task (SSH lands in session 0, no desktop).
- **Large output spills to a per-call file** on the VM; page it with `read_file`.
- **Every scratch file is per call and removed after it**: `<prefix><stem>_<time_ns>_<pid>_<rand8>`
  via `labhand.output` only (never a literal `_lh_`), removed in a `finally`; only owned names are
  hidden from the new-file report. `tests/test_scratch_unique.py`, `tests/test_mast_fingerprint.py`.
- **One pooled SSH connection per host**; network blips are retried, not surfaced.
- **A failure is `VMResult(ok=False)`, never an exception**: decorate every public tool with
  `labhand._result.public_tool`. `tests/test_conn_fail.py`.
- **Free-action lab; network isolation is the boundary.** `labhand.safety` refuses only recursive
  delete of `/`, `mkfs`/`diskpart`, `format X:`. Isolation: `docs/LAB-ISOLATION.md`.

## Map

`labhand/`: `hosts.py`, `remote.py` (SSH/SFTP pool), `shell.py`, `windows.py` (facade over
`windows_desktop.py`, `windows_ui.py`, `windows_frida.py`, `_windows_common.py`: patch
`labhand._windows_common.<name>` in tests), `linux.py`, `linux_ui.py`, `jobs.py`, `utm.py`, `_libvirt.py`,
`images.py`, `output.py` (spill / scratch names), `safety.py`, `_result.py` (`VMResult`,
`set_matcher`), `config.py`, `mcp_server.py`.
`skills/<name>/SKILL.md` is the single source (`binary-analysis`, `vuln-research`, `mac-host`);
`python skills/sync.py` copies to `.claude/skills/` (committed; never edit the copies;
`tests/test_skills.py` fails on drift).
`docs/`: `TOOLS.md`, `LINUX-UI.md`, `UTM.md`, `LIBVIRT.md`, `DESIGN.md`, `MAC-HOST.md`, `LAB-ISOLATION.md`,
`LAB-SETUP.md` (builds the libvirt lab, `scripts/lab/`),
`LAB-FINGERPRINTS.md` (what a sample can see of the lab). `scripts/install_cua_driver.py`.
`docs/LESSONS.md`: what bit us connecting labhand to Claude on Linux; read before setting up a machine.
`tests/`: VM-free pytest. License Apache-2.0. The research study lives in the git-ignored
research workspace: read its CLAUDE.md and STATUS.md first (the library itself makes no model calls).

## Token rules

- Read this map first; find with `rg -n`, then open only that line range, never whole large files.
- Run only the tests related to your change (`pytest -q -k <keyword>`, the touched test files, the
  tests the task names); never the full suite: whoever supervises the run (the orchestrator, or the
  human) runs it once before merging: `~/venvs/lab/bin/python -m pytest -q -p no:cacheprovider tests`.
- Keep tool output small: `-q`, `| tail -n 20`; write big output to a file, read only the part needed.
- Do not paste long outputs, diffs or files into messages or evidence: summarise, point to the path.
- Subagents start cold and cost a full context each: only for wide read-only fan-out.
- Past about one third of the context window: finish the step, record evidence in the ledger and
  end the session at a checkpoint (beacon resumes from the ledger in a fresh session).
