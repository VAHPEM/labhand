# Lab fingerprints: what a sample can see of labhand (A14)

**Threat (A14, "AI-aware anti-analysis").** A sample checks whether it runs inside an
AI-driven analysis lab and, if so, behaves benignly (or plants text aimed at the analysing
agent: the DPRK "Gaslight" macOS backdoor, 2026, embeds fake AI-framework system messages so
the agent aborts). labhand is public, so an attacker can read this repo and look for exactly
the names it writes. This document lists what a sample started in the labhand workdir can
observe, measured from the sample's side, how risky each item is, and what labhand does or
recommends about it.

Scope: a sample running as the lab user (no root / admin), started by an ordinary labhand
call (`run_cmd`, `run_script`, `job_start`, `win_gui_run`, `win_frida`, `linux_gui_run`,
`linux_ui_start`, ...) in the workdir. Out of scope: hypervisor-level detection research
beyond what the probe reads, and anything the network boundary already decides
(`docs/LAB-ISOLATION.md`).

Risk scale: **high** = names labhand (or an agent harness) outright, or is a stable string a
sample can grep for with no false positives on a normal machine; **medium** = says "analysis
VM / automation" without naming labhand; **low** = generic, common on real machines.

## How it was measured (2026-11-22)

A small probe was uploaded into the workdir and started as an ordinary labhand background
job (`job_start`), unprivileged, as the lab user, so it saw exactly what a sample started the
same way sees. It recorded a static snapshot (identity, environment, its own parent chain,
hardware identifiers, SSH traces, home / workdir / temp listings) and then, every ~0.1 s,
every new name in the workdir, the temp dirs and the home dir, and every new process command
line (Kali: plus selected environment variables of every readable process). While it ran,
ordinary labhand calls were made through the MCP server and the library:

| host | calls made while the probe watched |
|---|---|
| ARM64 Kali (QEMU `virt-10.0` under UTM, kernel 6.12 arm64) | `run_cmd` (short + spilled output), `run_script` (python3), `linux_ui_start` / `linux_ui_stop` (xclock), `linux_gui_run` (xeyes), `linux_gdb` (`/usr/bin/true`, `gui=False`), `linux_yara`, `job_start`; `run_script` + spilled `run_cmd` again with `LABHAND_SCRATCH_PREFIX=random` |
| ARM64 Windows 11 (build 26200, QEMU under UTM) | `run_cmd` (short + spilled), `run_script` (powershell, cmd), `win_frida(python="arm64")` spawning `whoami.exe`, `job_start`; the same set again with `LABHAND_SCRATCH_PREFIX=random` |

Not measured live: the Windows GUI tools (`win_windows`, `win_screenshot`, `win_gui_run`,
`win_ui_*`, `win_key`, `win_frida(desktop=True)` / `launch=`): the task forbids the
desktop GUI tools, so their session-1 fingerprints below come from the code and are marked
**not measured live**. Task Scheduler queries (`schtasks /query`, `Get-ScheduledTask`) hung
from the SSH session on this VM (killed at 20 s), so the probe could not enumerate tasks
either. Host names, IP and MAC addresses, user names and key comments are redacted
(`<user>`, `<host>`, `<mac-ip>`): this repo is public.

The probe's raw logs are not committed (they hold the redacted values); the probe itself is
reproducible from this description.

## Re-measured live (2026-11-23, after review round 2)

The probe was rewritten (stdlib Python, started by `job_start`, polling the workdir, the temp
dir and new processes every 0.1 s for 100 s on Kali / 170 s on Windows) and run once per host
and mode, with `LABHAND_SCRATCH_PREFIX` **unset** and set to **`random`**, while one library
process made the same calls: Kali `run_cmd` (short + spilled), `run_script` (python3),
`linux_ui_start` / `linux_ui_tree(summary=True)` / `linux_ui_stop` (xclock), `linux_gui_run`
(xeyes), `linux_gdb(gui=False)`, `linux_yara`, `job_start`; Windows `run_cmd` (short +
spilled), `run_script` (powershell, cmd), `win_frida(python="arm64")` on `whoami.exe`,
`job_start`. Windows sat at the logon screen, so no session-1 / GUI tool ran (§7 stays not
measured live). Counts are distinct new names the sample saw in the workdir and temp dir;
"shape" is the public regex of §1 (`^_[a-z]{2}_[a-z_]+_\d{19}_\d+_[0-9a-f]{8}(\.[a-z0-9]+)?$`).

| host | mode | prefix drawn | new names seen | literal `_lh_` | match the §1 shape | other labhand names seen |
|---|---|---|---|---|---|---|
| Kali | unset | `_lh_` | 26 | 6 (`gdbrun`, `gdbuser`, `uidrv` x2, `xshot`, dir `_lh_ui_xclock-<8hex>`) | 5 | `_cmd_out_<tok>.txt`, `/tmp/_pre.<pid>` / `_post.<pid>`, `_job_<name>.{log,pid}` |
| Kali | random | `_ix_` | 22 | **0** | **7** (`script`, `cmd_out`, `gdbrun`, `gdbuser`, `uidrv` x2, `xshot`) | dir `_ix_ui_xclock-<8hex>`, `/tmp/_ix_pre.<pid>` / `_ix_post.<pid>`, `_job_<name>.{log,pid}` |
| Windows | unset | `_lh_` | 63 | 15 (`winrun` x5, `wincmd` x5, `script` .ps1/.bat, `frida_{drv,cfg,js}`) | 15 | `_cmd_out_<tok>.txt`, `_job_<name>_{cmd.txt,launch.py,start.ps1,poll.ps1}`, `.log`, `.pid`, `%TEMP%\frida-<32hex>` |
| Windows | random | `_eg_` | 41 | **0** | **16** (the same 15 + `cmd_out`) | the same job files, `%TEMP%\frida-<32hex>` |

What this shows:
- `random` removes every literal `_lh_` name (0 seen on either host) and the spill and
  `/tmp` snapshot names follow the prefix, but **every scratch name still matches the §1
  shape** (7 of 7 on Kali, 16 of 16 on Windows): the residual of §1 is live, not theoretical.
- A name that lives shorter than the 0.1 s poll can be missed (Kali unset: the `run_script`
  file was not seen; random: seen), so the counts are lower bounds per call.
- Kali, under `random`: the `linux_ui` host script carries the prefix class itself in its
  argv (`__LH_UIG='_[a-z][a-z]_'`; unset: `__LH_UIG=_lh_`), readable from `/proc/*/cmdline`
  (§3, §6). `LABHAND_UI_SESSION=<session>` was again in the session's processes (§6).
- Three `/tmp/_pre.<pid>` files appeared during the `random` run next to this process's
  `_ix_pre.*`; several other labhand MCP servers (other agent sessions, variable unset) were
  running on the Mac at the time, and two of them appeared after this process's last call,
  so they are attributed to those sessions (not proven per file). On Windows another
  session's `_job_p9ref_*` files and a `p9win.tgz` appeared in the workdir. Both confirm §12:
  the prefix is per process, so one unset process on the same VM gives the lab away.
- Windows: the sample's environment held `PYTHONIOENCODING=utf-8` and `PYTHONUNBUFFERED=1`,
  no `LABHAND*` variable, parent chain `python.exe → cmd.exe → python.exe → WmiPrvSE.exe`
  (§5); Kali: `SSH_CLIENT` / `SSH_CONNECTION`, `XDG_SESSION_TYPE=tty`, parent chain ending in
  `sshd-session: <user>@notty` (§9). Unchanged from 2026-11-22.

## Fingerprints

### 1. Scratch file names in the workdir — **high** (partly mitigated: `LABHAND_SCRATCH_PREFIX` defeats a literal `_lh_` grep only)

**What the sample sees.** Every labhand call that writes a file into the workdir creates a
name of the fixed form `<prefix><stem>_<time_ns>_<pid>_<rand8>[.ext]`, default prefix `_lh_`.
Seen live, from the sample's directory listing (time = seconds after the probe's loop began):

| host | names seen | from |
|---|---|---|
| Kali | `_lh_script_<id>.py` | `run_script` |
| Kali | `_lh_uidrv_<id>.py`, dir `_lh_ui_<stem>-<8hex>/` (with `super.sh`, `inner.sh`, `cmd.sh`, `bus.conf`, `home/`, `run/`, `tmp/`) | `linux_ui_start` |
| Kali | `_lh_xshot_<id>.png` | `linux_gui_run` |
| Kali | `_lh_gdbrun_<id>.py`, `_lh_gdbuser_<id>.py` | `linux_gdb` |
| Windows | `_lh_winrun_<id>.py`, `_lh_wincmd_<id>.txt` | every `run_cmd` (the bounded runner and the command file) |
| Windows | `_lh_script_<id>.ps1` / `.bat` | `run_script` |
| Windows | `_lh_frida_drv_<tok>.py`, `_lh_frida_cfg_<tok>.json`, `_lh_frida_js_<tok>.js` | `win_frida` |

The `_lh_` string is unique to labhand (and documented in this public repo), so a single
`ls _lh_*` / `FindFirstFile("_lh_*")` is a zero-false-positive check. The names are per call
and deleted after it, but they exist for the whole call, i.e. exactly while the agent is
working, and a sample that polls (as the probe did, every 0.1 s) sees each one.

**Mitigation (implemented).** `LABHAND_SCRATCH_PREFIX` sets the prefix; `random` draws a
per-process prefix of the same class (`_` + two lowercase letters + `_`, never `_lh_`).
Measured with `random`: Kali `_il_script_…py`, `_il_cmd_out_…txt`, `_lk_script_…py`,
`_lk_cmd_out_…txt`; Windows `_tw_script_…ps1`, `_tw_wincmd_…txt`, `_tw_winrun_…py`,
`_tw_frida_{drv,cfg,js}_…`, `_tw_cmd_out_…txt`, `_nk_cmd_out_…txt` (one prefix per labhand
process). Every place that builds or matches these names goes through `labhand.output`:
linux_ui uses its own `<prefix>ui_<session>` dir and falls back to the whole random class only
when that dir does not exist (so a session started by another process is still found), and the
run_cmd / run_script / linux_gdb new-file report hides only exact names labhand on this Mac
issued (`output.scratch_owned`), so a sample's file of the scratch shape is reported:
`tests/test_mast_fingerprint.py`, `tests/test_scratch_unique.py` re-run under `_zz_` and
`random`.

**Residual: still a zero-false-positive check.** `random` only removes the literal `_lh_`.
Every name labhand writes (scratch files, spills, the session-1 task name) still matches one
regex an attacker can write after reading this repo:
`^_[a-z]{2}_[a-z_]+_\d{19}_\d+_[0-9a-f]{8}(\.[a-z0-9]+)?$`. The random class has only 676
values, the stems are a fixed public list (`script`, `winrun`, `wincmd`, `frida_drv`, `uidrv`,
`xshot`, `gdbrun`, `screen`, `cmd_out`, `uitree`, ...) and the token keeps its structure. A
normal Windows or Linux machine has no names of this shape, so the check is as reliable as
`ls _lh_*`, one regex longer. The token also leaks Mac-side facts: `<pid>` is the labhand
process's pid on the Mac (the same for every name one process writes) and `<time_ns>` is the
Mac's clock (on macOS always ending in `000`, microsecond resolution). A fixed custom prefix that looks like the lab's own tooling
helps only against a sample that greps for `_lh_`. Recommendation (not code): per-process
random stems and an unstructured fixed-length token (no time / pid), matched by the exact
ownership registry instead of by shape, would close it; it changes the
`<prefix><stem>_<time_ns>_<pid>_<rand8>` scheme that the scratch-uniqueness invariant and
`tests/test_scratch_unique.py` pin, so it is left as a recommendation.

### 2. Spill files and old scratch left in the workdir — **high** (partly mitigated)

**What the sample sees.** Large output is kept on the VM as `_cmd_out_<id>.txt` (and
`_uitree_<id>.txt`, `_ghidra_<id>.txt`, `_job_<name>_<n>.txt`): these are meant to stay so
`read_file` can page them. The probe found several on both hosts from earlier sessions (Kali 4 + 4 old-style, Windows 6 + 2),
plus names from older labhand versions (`_script.py`, `_script.sh`, `_gdb_run.py`,
`_cmd_out_00N.txt`, `_script.ps1`, `_script.bat`, `_screen.png`, `_timeout_run.py`,
`_win_cmd.txt`, `_uitree_001.txt`). Worse than the name: **the content** is the output of
the agent's earlier analysis steps, readable by any later sample (same uid).

**Mitigation.** With `LABHAND_SCRATCH_PREFIX` set, the leading `_` of spill names becomes the
prefix (measured: `_il_cmd_out_…`, `_tw_cmd_out_…`). Recommendation: delete spills at the end
of an analysis session (or revert the VM: `vm_revert` discards them all), and clear the old
fixed-name leftovers once; labhand cannot delete spills itself without breaking `read_file`.

### 3. The agent's literal commands in process command lines and command files — **high** (recommendation)

**What the sample sees.** On Kali a `run_cmd` runs as
`zsh -c timeout -k 5 <T> bash -c 'mkdir -p samples …; cd samples …'` and the whole wrapper,
**including the agent's command text**, is the `bash -c` argument: the sample reads it from
`/proc/<ancestor>/cmdline` (its own parent for `run_cmd`, any process of the same uid
otherwise). The wrapper has stable markers: `__dvm_dir=$(pwd)`, `find "$__dvm_dir" -maxdepth 1
-type f -printf '%f\t%s\n' … > /tmp/_pre.$$`, `__rc=$?`, `__GDB_RC`, `echo __JOB_RC=$__rc`,
`setsid nohup bash -c '…' > _job_<name>.log`. On Windows the agent's command is the
argument of `cmd.exe /c "…"` under `python.exe …\_lh_winrun_<id>.py <timeout> _lh_wincmd_<id>.txt`,
and it is also in the `_lh_wincmd_<id>.txt` file in the workdir for the call's duration.
A sample therefore learns not just "labhand" but what the agent is currently doing
(e.g. `Start-Sleep`, `seq`, a decompiler on its own file name).

**Risk.** High: an exact, stable string, and it leaks the analysis itself.
**Recommendation (not code; changes how every command runs):** pass the wrapper on stdin
(`bash -s`, `powershell -Command -`) or from a mode-0600 file in a per-call dir outside the
workdir, so the command text never sits in argv; rename the `__dvm_dir` / `__rc` / `__LH_`
markers to random names per process. The same uid can still read files and `/proc/*/environ`,
so this raises cost, it does not hide the agent (see §9).

### 4. `/tmp` snapshot files of `run_cmd` (Kali) — **medium** (mitigated)

`/tmp/_pre.<pid>` and `/tmp/_post.<pid>` (the new-file filter's before/after listings) appear
for every `run_cmd` (seen at +14.29 s, +33.16 s, +145.97 s). With `LABHAND_SCRATCH_PREFIX`
set they become `/tmp/<prefix>pre.<pid>` (measured `/tmp/_il_pre.94251`).

### 5. Background-job files and launchers — **high** (recommendation)

**Kali:** `_job_<name>.log`, `_job_<name>.pid` stay in the workdir after the job (dozens from
past sessions were listed), and the job runs under `setsid nohup bash -c '<command>\n__rc=$?\necho __JOB_RC=$__rc'`.
**Windows:** a job is `_job_<name>_cmd.txt`, `_job_<name>_launch.py`, `_job_<name>_start.ps1`,
`_job_<name>.log`, `_job_<name>.pid` (and `_job_<name>_poll.ps1` when polled), created through
WMI, so the sample's parent chain is `WmiPrvSE.exe → python.exe -u …\_job_<name>_launch.py <name>
→ cmd.exe /c "<command>"`, and the launcher adds `PYTHONUNBUFFERED=1` and `PYTHONIOENCODING=utf-8`
to the sample's environment (both measured in the probe's own environment and parent chain).
The bounded `run_cmd` runner on Windows sets the same two variables.

**Recommendation (not code):** job files are not per-call scratch: `job_poll` from any labhand
process must find a job by name, so a random per-process prefix would orphan jobs; a fixed
configurable job prefix (and removing the two Python variables from the target's environment,
setting them only for the launcher's own interpreter via `-u` / `-X utf8`) is the next step.

### 6. Linux GUI sessions (`linux_ui_*`, `linux_gui_run`, `linux_gdb(gui=True)`) — **high** (partly mitigated)

Measured on Kali, readable from `/proc/<pid>/cmdline` and `/proc/<pid>/environ` (same uid):
- the env marker `LABHAND_UI_SESSION=<stem>-<8hex>` in **every** process of a session,
  including the app itself (a sample started by `linux_ui_start` reads it from its own
  environment);
- the process tree `bash …/_lh_ui_<session>/super.sh … → timeout -k 10 <s> xvfb-run -a -s -screen 0 1280x800x24
  dbus-run-session --config-file=…/bus.conf -- bash …/inner.sh → Xvfb :99 … -auth …/xvfb-run.*/Xauthority
  → dbus-daemon … → bash …/cmd.sh → <app>`, and `python3 -P _lh_uidrv_<id>.py` (the AT-SPI driver)
  plus an at-spi `dbus-daemon` whose address is inside the session dir;
- the session environment: `HOME`/`XDG_*`/`TMPDIR` inside `samples/_lh_ui_<session>/`,
  `GIO_USE_VFS=local`, `GTK_USE_PORTAL=0`, `GNOME_ACCESSIBILITY=1`,
  `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1`, `JAVA_TOOL_OPTIONS=…java-atk-wrapper…`, `DISPLAY=:99`;
- `linux_gui_run`: `xvfb-run -a -s -screen 0 1280x800x24 bash -c 'flock -u 9 …; <command> & sleep N;
  (xdotool search …| sed 's/^/XWIN /'); import -window root _lh_xshot_<id>.png && echo XSHOT_OK'`,
  `/tmp/.X100-lock`, `/tmp/xvfb-run.XXXXXX`;
- a headless X server with a 1280x800 root window and no window manager, next to the real `:0`;
- the linux_ui host script in the `bash -c` argv starts with `__LH_UIG=_lh_` (unset) or
  `__LH_UIG='_[a-z][a-z]_'` (`random`): the scratch prefix, or its class, in plain text
  (re-measured 2026-11-23).

**Mitigation.** The session dir follows `LABHAND_SCRATCH_PREFIX` (`<prefix>ui_<session>`;
a call uses its own process's dir and falls back to the prefix class only when that dir does
not exist, so `linux_ui_stop` and the expiry still find a session another process started). **Recommendation (not code):**
the env marker name is how `linux_ui_stop` finds every process of a session (CLAUDE.md
invariant), so renaming it needs a configurable marker read by both start and stop; the
screen geometry could be randomised among common sizes; the accessibility switches are
inherent to reading a GUI as text.

### 7. Windows interactive-session (session 1) GUI tools — **high**, **not measured live** (Windows was not logged on and the GUI tools were not allowed in this audit; the task-name change below is covered by unit tests only)

From the code (`labhand/remote.py` `run_in_session1` / `session1_task_name`,
`labhand/windows_*.py`): each call creates a scheduled task named `<prefix><stem>_<token>`
with `<stem>` one of `gui`, `uitree`, `uiclick`, `uitype`, `key`, `uiseq`, `frida`,
`frida_launch` and `<prefix>` the literal `labhand_` while `LABHAND_SCRATCH_PREFIX` is unset
(unchanged from earlier versions), else the scratch prefix (a `.` becomes `_`), `/sc once /st 00:00 /it /rl highest`, running
`powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File <workdir>\<prefix>guitask_<tok>.ps1`;
files `<prefix>guitask_`, `<prefix>guidrv_`, `<prefix>guiout_`, `<prefix>guidone_`,
screenshots `<prefix>screen_<id>.png`, Frida desktop stage `<prefix>frida_stage_<tok>.txt`.
A sample in session 1 sees a hidden elevated PowerShell whose parent is the Task Scheduler
service and, if it can query tasks, a task named like the scratch files.
**Partly mitigated (code, opt-in):** with the variable unset the task name begins with the
literal word `labhand` (`labhand_gui_<tok>`, `labhand_uitree_<tok>`, ...), a
zero-false-positive check, kept for backward compatibility; once `LABHAND_SCRATCH_PREFIX` is
set it follows the scratch prefix, so `random` gives it a per-process random lead
(`tests/test_mast_fingerprint.py::test_mast_fingerprint_task_*`). The name keeps the scratch
shape of §1, so a sample that knows labhand still recognises it.
**Residual (recommendation):** the `<stem>_<time_ns>_<pid>_<rand8>` shape, the hidden
`powershell -ExecutionPolicy Bypass -File` command line and the `/sc once /st 00:00` trigger
stay recognisable to a sample that knows labhand; changing them is riskier and not done.
Measuring this live (task list and process tree from a session-1 sample) needs a logged-on
Windows desktop and the GUI tools.

### 8. Frida — **high** (inherent; partly measured)

Measured: `win_frida` writes `_lh_frida_{drv,cfg,js}_<tok>` (prefix-mitigated), runs
`python.exe _lh_frida_drv_<tok>.py _lh_frida_cfg_<tok>.json` (default Python 3.14 x64 or the
inventory's ARM64 Python under `<home>\py314arm\`) as the target's parent, and Frida creates
`%TEMP%\frida-<32 hex>\` (seen at +15.70 s and +25.81 s). Not measured from inside the hooked
target (whoami exits at once), but well known: the injected `frida-agent` module, its named
threads (`gmain`, `gum-js-loop`, `pool-frida`) and pipe names are visible to the target itself.
A hooked sample can always see that it is hooked; labhand cannot hide Frida. Use it after
static triage, accepting that an A14 sample may go quiet under it.

### 9. SSH session markers — **medium** (inherent to SSH)

Kali: the sample's environment has `SSH_CLIENT` / `SSH_CONNECTION` (`<mac-ip> <port> <vm-ip> 22`),
`XDG_SESSION_TYPE=tty`, `XDG_SESSION_CLASS=user`; its parent chain ends in
`sshd-session: <user>@notty`; `who` lists an `sshd` login from `<mac-ip>` next to the `:0`
desktop login; the lab user is in `adm`, so `journalctl -u ssh` shows a stream of
`Accepted publickey for <user> from <mac-ip>`, one line per new labhand connection (pooled,
so a few per session; the pubkey fingerprint is the same each time) followed by sessions with no
TTY: an automation pattern a sample can read. Windows: the sample runs in **session 0** at **High**
integrity under `sshd.exe → cmd.exe → python.exe (_lh_winrun_…) → cmd.exe`, while `query user`
shows the same user active on the console (session 1): a user's process in session 0 is unusual.
Both VMs: the authorized keys are readable by the sample (Kali `~/.ssh/authorized_keys`;
Windows `C:\ProgramData\ssh\administrators_authorized_keys`, readable at High integrity) and
one key comment names the AI orchestrator (`<comment naming an orchestrator>`).
**Recommendations:** give lab keys neutral comments (no host or "orchestrator"/"brain"
words); drop the lab user from `adm` on Kali (journal access); keep the SSH pool (fewer
logins) — the rhythm itself is inherent.

### 10. Workdir name and layout — **medium** (configurable)

The default workdir is `~/samples` (`C:\Users\<user>\samples`); on Kali it also contains a
`samples -> .` symlink, and project folders such as `mast/`, `rdlab/` and hash-named samples
(`<sha256>.exe`, `.elf`, `.zip`) sit next to the sample. **Mitigation (existing):**
`LABHAND_WORKDIR` already renames it (letters/digits/`._-/`); recommendation: a neutral name
(`Downloads/x`, `work`), one disposable workdir per analysis, no other projects in it.

### 11. User, host and machine identifiers — **low/medium** (lab setup, not labhand)

Measured: user `<user>` with home full of analysis tooling (Kali: `capa-rules`, `pwndbg`,
`ghidra_scripts`, `pyghidra-venv`, `.msf4`, `.BurpSuite`; Windows: `py314arm`, `rd*`), host
names default-looking (Kali `kali`, Windows `DESKTOP-<7 chars>`), Kali user groups `docker`,
`wireshark`, `kaboxer`. Hardware: DMI `sys_vendor=QEMU`, `product_name=QEMU Virtual Machine`,
`product_version=virt-10.0`, BIOS `EFI Development Kit II / OVMF` (date 02/06/2015),
`systemd-detect-virt` = `qemu`, PCI `Red Hat, Inc.` virtio net / GPU / block / console / RNG,
`QEMU XHCI`, disk serial readable, locally administered MACs, CPU
implementer `0x61` (Apple) part `0x000`; Windows: `Win32_ComputerSystem` `QEMU | QEMU Virtual
Machine | HypervisorPresent=True`, `Win32_Processor` `virt-10.0 | QEMU`, `PROCESSOR_IDENTIFIER=…, QEMU`,
disk `QEMU NVMe Ctrl`, `Red Hat VirtIO GPU DOD controller`, `Red Hat VirtIO Ethernet Adapter`,
services `QEMU-GA`, `spice-webdavd`, `sshd`, PnP `VirtIO Serial/RNG`, `QEMU CD-ROM`.
**Risk:** says "a VM", not "an AI lab" — many real servers are VMs, but a desktop-targeting
sample treats it as a sandbox. **Recommendations (lab setup):** neutral user/host names,
analysis tools outside the user's home (or a separate analysis user), remove QEMU guest agent
/ spice where not needed; hiding QEMU from SMBIOS/ACPI/PCI is hypervisor work outside labhand.

### 12. Other activity on the same VM — **medium** (operational)

During the Windows run another session's bench was executing carriers from
`%TEMP%\mast-run-<8hex>\…\carrier.exe` and `samples\x1\…\run_pe.ps1` in session 0: one
sample sees the other analyses (names like `injected-…-canary`). **Recommendation:** one
analysis per VM at a time (or per disposable session), not several sharing a workdir.

## Summary

| # | fingerprint | risk | status |
|---|---|---|---|
| 1 | `_lh_*` scratch names in the workdir | high | partly mitigated (`LABHAND_SCRATCH_PREFIX` / `random` defeats a literal `_lh_` grep only; the name shape stays a zero-false-positive check) |
| 2 | spill files / old scratch, with past outputs | high | prefix mitigated; cleanup recommended |
| 3 | agent's commands + wrapper markers in argv / command files | high | recommendation |
| 4 | `/tmp/_pre.<pid>`, `/tmp/_post.<pid>` | medium | **mitigated** (prefix) |
| 5 | `_job_*` files, WMI launcher, `PYTHONUNBUFFERED`/`PYTHONIOENCODING` | high | recommendation |
| 6 | linux_ui: `LABHAND_UI_SESSION`, Xvfb/dbus tree, a11y env | high | dir mitigated (prefix); marker recommendation |
| 7 | session-1 scheduled task names (`labhand_*` while the variable is unset) | high | follows the scratch prefix once `LABHAND_SCRATCH_PREFIX` is set (code, unit-tested); not measured live (no logon, GUI tools not allowed) |
| 8 | Frida agent / temp dir | high | inherent |
| 9 | SSH markers, session 0, readable key comments, sshd journal | medium | recommendation (lab setup) |
| 10 | `samples` workdir and its neighbours | medium | configurable (`LABHAND_WORKDIR`) |
| 11 | user / host / QEMU-UTM hardware identifiers | low-medium | lab setup |
| 12 | other analyses on the same VM | medium | operational |

Bottom line for A14: the prefix removes only the cheapest literal check (`ls _lh_*`); the
name shape of §1 is still a zero-false-positive check for a sample that has read this repo,
and a sample running as the same user as labhand can still read the agent's commands
(§3), the session markers (§6) and the automation rhythm (§9). The structural fix is to run
the sample as a **different, unprivileged user** in its own directory, so that labhand's
processes, files and environment are not readable to it, plus a disposable VM per analysis.
That is a lab-setup and design change, recorded here as the main recommendation.

