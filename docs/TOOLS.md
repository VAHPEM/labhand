# labhand tools — the full per-tool tables

Moved here from `CLAUDE.md` (2026-11-23) with the same facts; `CLAUDE.md` points
here. `tests/test_claude_md.py` fails when an MCP tool the server publishes is missing here.
Linux GUI as text (AT-SPI): `docs/LINUX-UI.md`. libvirt: `docs/LIBVIRT.md`. The macOS part (UTM, the Mac host): `macos/README.md`.

## Common rules

All are `$0`, deterministic, and return raw output. `host` is a name from the
inventory; omitted, it is the first host (`win_*`: the first windows host, `linux_*`: the
first linux host). Every tool branches on the host's **OS**, never its name, and an
unknown name comes back as `VMResult(ok=False)` listing the known hosts, before any
connection. Every `win_*` / `linux_*` call below also takes `host=None`.

### Run commands & read output — `labhand.shell`
| call | does |
|---|---|
| `run_cmd(command, host=None, timeout=20)` | run one shell line in `samples/` (linux=bash, windows=cmd.exe); raw output. Real tree-killing timeout. |
| `run_script(script, host=None, kind=None, timeout=20, python=None)` | write & run a multi-line script (`kind`: bash/python3 on linux; powershell/cmd on windows). |
| `read_file(path, offset=0, length=4000, host=None, pinned_docs=())` | page a file on a host; if it is not on `host`, tries every other inventory host in order and says where it was found. Reads only the requested window (linux: `fstat` + seek + bounded read in the remote python3; windows: SFTP stat + seek + bounded read), so a page near the end of a 200 MB file costs the same as the first (measured 2026-11-21: Windows 69-90 s → 0.1 s, Kali 0.16-0.68 s → 0.08 s); a non-regular file (`/proc`, FIFO) is still read whole. Byte offsets; `offset`/`length` keep Python slice semantics (negative offset counts from the end). |
| `upload_file(local_path, name=None, host=None)` | copy a local file into the host's `samples/`. |
| `download_file(path, dest=None, host=None, overwrite=False, max_bytes=None, timeout=600)` | copy a file from a host to this machine: streamed over SFTP in bounded 8 MiB windows to a temp file, renamed when complete; default `$LABHAND_DOWNLOAD_DIR/<host>/` or `~/labhand-downloads/<host>/`, never inside a git checkout; keeps an existing file unless `overwrite`; size cap (32 GiB default) and disk-space check; `known` has size + sha256. The file is mode 0600 and never executed. |

### Windows desktop — read / see / run — `labhand.windows`
| call | does |
|---|---|
| `win_windows(match=None, timeout=40)` | list open windows (process, title, UI-Automation class/control type) as **text** — the cheap way to read a GUI; pass `match` to dump one window's inner text. |
| `win_screenshot(timeout=40)` | capture the interactive desktop as an **image** (`r.image`). |
| `win_gui_run(program, args="", wait=6, kill=True, screenshot=True, timeout=60)` | run a program on the real desktop, wait, report windows + screenshot. |

### Windows GUI automation (act, not just look) — `labhand.windows`
| call | does |
|---|---|
| `win_ui_tree(match=None, limit=250, timeout=45)` | dump the control tree (UI Automation + Win32) of a window. |
| `win_ui_click(hwnd=None, target=None, window=None, x=None, y=None, after=1, timeout=45)` | click a control by handle / name / coordinates. |
| `win_ui_type(text, hwnd=None, target=None, window=None, enter=False, sendkeys=False, after=1, timeout=45)` | type into a control / focused window. |
| `win_key(keys, window=None, after=1, timeout=45)` | send keystrokes (SendKeys syntax). |
| `win_ui_seq(clicks, window=None, pause=250, after=2, limit=250, timeout=120)` | click a sequence of named controls in one pass. |

### Windows instrumentation — `labhand.windows`
| call | does |
|---|---|
| `win_frida(script, program=None, pid=None, args="", wait=8, kill=True, desktop=False, max_lines=800, timeout=90, drive=None, launch=None, bat_text="", bat_names=(), python=None)` | run a **Frida** JavaScript hook: spawn by `program`, attach by `pid`, or `launch` a `.bat` GUI app; returns every `send()`/`log()` line. `drive=` presses UI buttons while hooked. Real tree-killing timeout on both paths: without `desktop` the driver runs under `remote.win_run_bounded` (taskkill /T /F of python + target + children at `timeout`; the stage lines printed before the kill come back), and the target pid it printed is killed once more by pid AND image name (`taskkill /F /PID n /FI "IMAGENAME eq x"`): a spawned target always, with `/T` (the call created it and its children), image = `program`'s file name; an attached one only with `kill=True`, **without** `/T` (a finished call only `frida.kill`s that one process), image = the name the driver recorded at attach time (`MODE=attach pid=n image=x`), none recorded → no kill. A run counts as finished only with the driver's `__FRIDA_END__` **and** the launcher's `__RC=0` **and** no kill: a spawned target shares the driver's stdout and can print `__FRIDA_END__` itself, so a run killed at the limit comes back `ok=False` "KILLED at the Ns limit" (with the lines printed before the kill in `detail`), never as a result (review F1/F2, 2026-11-21); with `desktop` the session-1 task's end takes the tree (both measured 2026-11-21); the session-1 task returns its output only when it completes, so on a desktop run the driver also tees its lines into a per-call `_lh_frida_stage_<token>.txt` and a timeout reports the stage it really reached. A driver that exits without finishing is reported as `rc=<n>`, not as a timeout. **Interpreter / architecture:** the default (`<NAME>_PYTHON`; on the ARM64 VM Python 3.14 x64 + frida 17.18.0, x64 builds under emulation) hooks **x64 targets only**: a native ARM64 target (the ARM64 `C:\Windows\System32\notepad.exe`) fails with `NotSupportedError: missing helper able to handle the given target` (the result then names the way out). `python="arm64"` runs the driver under the inventory key `<NAME>_PYTHON_ARM64` (unset → refused, no connection), any other `python=` value is an interpreter path; the driver prints `FRIDA_PYTHON=win-amd64|win-arm64 <exe>`. Measured 2026-11-21 on the ARM64 VM (build 26200, offline): PyPI ships `frida-<v>-cp37-abi3-win_arm64.whl` for every 17.x (17.18.0 used; GitHub releases also carry windows-arm64 server/inject/gadget); native ARM64 Python 3.14.7 at `C:\Users\<you>\py314arm` + that wheel (`pip install --no-index`) spawned and hooked the ARM64 notepad (`Process.arch == "arm64"`, Interceptor on `kernelbase!CreateFileW` fired, `send()` lines returned). |
### Linux — headless GUI & debugger — `labhand.linux`
| call | does |
|---|---|
| `linux_gui_run(command, wait=5, screen="1280x800x24", timeout=60)` | run a GUI program on Kali under **Xvfb** and return a screenshot. Its `xvfb-run -a` (and `linux_gdb`'s) takes the workdir display lock shared with `linux_ui_start`. |
| `linux_gdb(prog, script, args="", gui=True, screen="1280x800x24", max_lines=800, timeout=120)` | run a **gdb-python** script against an ELF (`prog`: relative = in `samples/`, or an absolute path; ASLR off, PIE base fixed at `0x555555554000`); returns whatever it `log()`s. Helpers injected: `rd/wr/u64/u32/f64/reg/cstr/at/hook/starti/cont/run`. |
| `linux_ghidra(path, script="", script_name="labhand_ghidra.py", script_args=(), analyze=True, host=None, timeout=300, extra="")` | run **Ghidra headless** (`analyzeHeadless`) on a linux host: import `path` (host workdir) into a fresh per-call project (`-deleteProject`, `-readOnly`: nothing saved, sample untouched), analyse unless `analyze=False` (`-noanalysis`), run `script` as post-script `script_name` (the extension picks the language: `.py` runs under **PyGhidra** via `python3 -P -m pyghidra.ghidra_launch` after an import check (`-P`: nothing is imported from the samples cwd; Python >= 3.11) - not importable → raw `ok=False`, never installed; anything else, e.g. `.java`, under analyzeHeadless itself. Ghidra 12 has no Jython, measured 2026-11-20) with `script_args`; **raw** Ghidra log + script output, `known` = analyzeHeadless path, Ghidra version, PyGhidra version + python (`.py`), exit code, elapsed. Per-call dirs `samples/_lh_ghidra_<uuid>/` and the OSGi bundle Ghidra compiles for that call's script dir (`~/.config/ghidra/*/osgi/compiled-bundles/<hash>`) removed on every path; tree-killing timeout. Located by `<NAME>_GHIDRA_HEADLESS` (inventory, absolute path), else `command -v analyzeHeadless`, else `/usr/share/ghidra/support/analyzeHeadless`, `/opt/ghidra/support/analyzeHeadless`. Not found → raw `ok=False`; labhand never installs. Prefer it over driving Ghidra's GUI by `linux_gui_run` screenshots. |
| `linux_capa(path, host=None, timeout=120, extra="")` | run **capa** on a linux host against `path` (in the host workdir); returns capa's **raw** output. labhand only runs it — the analyst/Brain reads the MITRE ATT&CK / MBC mapping. Not installed → raw `ok=False`; labhand never installs. |
| `linux_yara(rules, target, host=None, timeout=60, extra="")` | run **yara** (`rules` against `target`) on a linux host; **raw** output, no interpretation. Not installed → raw `ok=False`. |
| `linux_yara(..., engine="yarax")` | `engine="yarax"` runs the **YARA-X** CLI instead: `yr scan <extra> <rules> <target>`; unknown engine → `ok=False` listing the allowed ones; `yr` missing → raw `ok=False` with the install hint `cargo install yara-x-cli`. |
| `linux_vol(image, plugin, host=None, timeout=300, extra="", vol_opts="")` | run **Volatility 3** (`vol <vol_opts> -f <image> <plugin> <extra>`) on a linux host (`image` relative to the host workdir); **raw** stdout/stderr, no interpretation. `vol_opts` = vol's global options (`--offline`, `-r json`, `-s <symdir>`), before `-f`; `extra` = plugin options, after the plugin (`--dump` / `-o <dir>` can write files into the workdir). A `plugin` starting with `-` is refused (options go in `extra`). Not installed → raw `ok=False` (hint `pipx install volatility3`); labhand never installs. |

### Linux GUI as text (AT-SPI) — `labhand.linux_ui`
`linux_ui_start`, `linux_ui_tree`, `linux_ui_click`, `linux_ui_type`, `linux_ui_screenshot`, `linux_ui_stop`: full table, switches, blind spots and limits in `docs/LINUX-UI.md`.

### VM power & disposable sessions — `labhand.utm`
Runs on this machine, not over SSH: `virsh` for a host with `<NAME>_LIBVIRT_VM` (`docs/LIBVIRT.md`), `utmctl` for one with
`<NAME>_UTM_VM` (`macos/docs/UTM.md`). Refuses to stop a host with a RUNNING job.

| call | does |
|---|---|
| `vm_status(host)` | `started` / `stopped` / ... of the host's VM. |
| `vm_start(host, disposable=False, timeout=300)` | start; `disposable=True` = every disk write of the session is discarded at stop. Waits for SSH. |
| `vm_stop(host, how="request", timeout=180)` | `request`: clean shutdown (guest asked over SSH + ACPI), fails rather than forcing; `force` (after `sync`), `kill`. |
| `vm_revert(host)` | stop + start a fresh disposable session on the saved disk. |
| `vm_snapshot(action, host, name)` | `list/create/restore/delete`; restore/delete only labhand's own snapshots. |

A clean stop needs the guest: Windows `shutdown /s`; Kali ignores the ACPI button (xfce) and shuts down through its
passwordless `sudo -n /usr/bin/systemctl poweroff` rule (`/etc/sudoers.d/labhand-power`, exact line and install steps in
`docs/LAB-ISOLATION.md`). `vm_revert` powers off only a disposable session labhand started in the guest's current boot; a
successful stop forgets the session, so any session labhand did not start counts as unknown and gets the clean request.
Windows after a restart sits at the logon screen until someone logs on, and the `win_*` GUI tools need that logon.

### Background jobs — `labhand.jobs`
| call | does |
|---|---|
| `job_start(name, command=None, script=None, host=None, python=None, truncated=False)` | start work in the background, return immediately with a pid. |
| `job_poll(name=None, tail=40, grep=None, stop=False, host=None)` | check / tail / `grep` / `stop` a job (omit `name` to list all). |
