# -*- coding: utf-8 -*-
"""
labhand MCP server — expose the Muscle (lab machine control) over the Model Context
Protocol so any external Brain (Claude Desktop, Claude Code, ...) can drive the
Kali + Windows VMs. The server never interprets: each tool runs on a VM and
returns raw output, exactly like the in-process library.

Run:
    LABHAND_ENV=/path/to/.env LABHAND_SSH_KEY=/path/to/key \
        python -m labhand.mcp_server            # stdio transport

Needs the `mcp` package:  pip install "labhand[mcp]"
Works with both SDK lines: mcp 1.x (>= 1.7, `FastMCP`) and mcp 2.x (`MCPServer`).

Tool annotations
----------------
Every tool declares all four MCP behaviour hints so a client can decide what to
auto-approve and what to confirm with the user:

* readOnlyHint    - the tool only observes (lists windows, reads a file,
                    screenshots). Incidental bookkeeping files the library writes
                    on the VM (output spill files, the screenshot PNG) are not
                    counted as modifying the environment.
* destructiveHint - the tool can change or destroy state on the VM. Anything that
                    runs an arbitrary command / program, injects into a process or
                    clicks/types into a GUI is marked destructive, because what it
                    does depends entirely on its arguments.
* idempotentHint  - repeating the same call has no further effect.
* openWorldHint   - the tool can reach beyond the lab hosts (an arbitrary command or
                    program may use the network).

`host` is a name from the lab inventory (LABHAND_HOSTS in .env, or the pre-inventory
kali / windows); omitted, it is the first host (for win_* the first windows host, for
linux_* the first linux host). An unknown name is refused before anything connects.

Provenance metadata (Mast)
--------------------------
Every tool also declares two `_meta` keys for a provenance-aware proxy such as Mast:

* io.mast/channel       - "untrusted" when the result can carry text or images produced
                          on a VM, by a sample, or by an analysis tool run on a sample
                          (command output, file content, capa / yara / volatility /
                          Ghidra / gdb / Frida output, window and UI-tree text,
                          screenshots, job tails, file and job names from a VM, SSH /
                          SFTP error text). "trusted" only for labhand-computed status
                          no VM text reaches: today `vm_status` alone (utmctl or virsh
                          on this machine). When unsure: untrusted.
* io.mast/consequential - true for VM power / snapshot actions (vm_start, vm_stop,
                          vm_revert, vm_snapshot) and for moving files across the lab
                          boundary (upload_file, download_file); false for everything
                          else (running and observing samples is the point of the lab).

`_tool()` requires both for every tool; tests/test_mast_provenance.py enforces them.

These are hints for the client UI, not a security boundary. `labhand.safety` only
refuses three disk-wrecking commands (recursive delete of /, mkfs / diskpart,
`format X:`); security/system configuration (Defender, firewall, registry, services,
accounts, ...) may be changed freely on the lab VMs. The boundary is the lab's network
isolation (docs/LAB-ISOLATION.md).
"""
import base64
import inspect

try:  # mcp 1.x: FastMCP. ToolAnnotations (and tool(annotations=...)) exist from 1.7.
    from mcp.server.fastmcp import FastMCP as _Server, Image
    from mcp.types import ToolAnnotations
except ImportError as _e1:
    try:  # mcp 2.x: FastMCP was renamed MCPServer; protocol types live in mcp_types.
        from mcp.server.mcpserver import MCPServer as _Server, Image
        from mcp_types import ToolAnnotations
    except ImportError as _e2:
        raise SystemExit(
            "labhand.mcp_server needs the MCP SDK (mcp >= 1.7). Install it with:\n"
            "    pip install \"labhand[mcp]\"\n"
            f"(mcp 1.x import error: {_e1}; mcp 2.x import error: {_e2})")

from . import shell, windows, linux, linux_ui, jobs, utm

# --- provenance metadata (io.mast/*, see the module docstring) -----------------
MAST_CHANNEL = "io.mast/channel"
MAST_CONSEQUENTIAL = "io.mast/consequential"
TRUSTED, UNTRUSTED = "trusted", "untrusted"

# mcp 2.x and mcp 1.x from ~1.17 take tool(meta=...); an older 1.x (>= 1.7) does not, so
# the metadata is kept here and put on the listed tools by _LabhandServer.list_tools.
_TOOL_TAKES_META = "meta" in inspect.signature(_Server.tool).parameters
_LEGACY_META = {}


def _provenance(channel, consequential):
    """The two `_meta` keys; refuses anything but the values the keys allow."""
    if channel not in (TRUSTED, UNTRUSTED):
        raise ValueError(f"{MAST_CHANNEL} must be {TRUSTED!r} or {UNTRUSTED!r}, not {channel!r}")
    if not isinstance(consequential, bool):
        raise ValueError(f"{MAST_CONSEQUENTIAL} must be a bool, not {consequential!r}")
    return {MAST_CHANNEL: channel, MAST_CONSEQUENTIAL: consequential}


def _set_meta(tool, meta):
    """Merge `meta` into a listed protocol Tool (legacy SDK path)."""
    cur = getattr(tool, "meta", None)
    merged = {**(cur or {}), **meta}
    if "meta" in type(tool).model_fields:
        tool.meta = merged
    else:  # a Tool model without the field: extra="allow" keeps `_meta` on the wire
        extra = getattr(tool, "__pydantic_extra__", None)
        if extra is not None:
            extra["_meta"] = merged


class _LabhandServer(_Server):
    async def list_tools(self, *a, **kw):
        tools = await super().list_tools(*a, **kw)
        if not _TOOL_TAKES_META:
            for t in tools:
                if t.name in _LEGACY_META:
                    _set_meta(t, _LEGACY_META[t.name])
        return tools


mcp = _LabhandServer("labhand")


def _tool(annotations, *, channel, consequential, server=None):
    """Register an MCP tool with its four behaviour hints AND both provenance keys.
    `channel` / `consequential` are required: a new tool has to state them."""
    server = mcp if server is None else server
    meta = _provenance(channel, consequential)
    if _TOOL_TAKES_META:
        return server.tool(annotations=annotations, meta=meta)
    register = server.tool(annotations=annotations)

    def deco(fn):
        _LEGACY_META[fn.__name__] = meta
        return register(fn)
    return deco


def _observe(title):
    """Annotations for a tool that only looks: no state change, safe to repeat,
    stays inside the VMs."""
    return ToolAnnotations(title=title, readOnlyHint=True, destructiveHint=False,
                           idempotentHint=True, openWorldHint=False)


def _act(title, *, idempotent=False, open_world=True):
    """Annotations for a tool that can change state on a VM."""
    return ToolAnnotations(title=title, readOnlyHint=False, destructiveHint=True,
                           idempotentHint=idempotent, openWorldHint=open_world)


def _emit(r):
    """VMResult -> MCP content: a text block, plus an image block if the tool
    produced a picture (screenshot, rendered page)."""
    text = r.summary + (("\n\n" + r.detail) if r.detail else "")
    if r.match:
        text += f"\n\nMATCH: {r.match}"
    if r.image and r.image.get("data"):
        try:
            return [text, Image(data=base64.b64decode(r.image["data"]),
                                format=r.image["media_type"].split("/")[-1])]
        except Exception:  # noqa: BLE001
            pass
    return text


# --- run commands / read output ---------------------------------------------
@_tool(_act("Run shell command on a VM"),
       channel=UNTRUSTED, consequential=False)
def run_cmd(command: str, host: str | None = None, timeout: int = 20):
    """Run a one-line shell command on a VM (bash on a linux host, cmd.exe on a windows host), in the
    samples/ working dir, and return its raw output. Security/system settings
    (Defender, firewall, registry, services, accounts) may be changed freely on the lab
    VMs; only rm -rf /, mkfs/diskpart and `format X:` are refused."""
    return _emit(shell.run_cmd(command, host=host, timeout=timeout))


@_tool(_act("Run script on a VM"),
       channel=UNTRUSTED, consequential=False)
def run_script(script: str, host: str | None = None, kind: str | None = None,
               timeout: int = 20, python: str | None = None):
    """Write a multi-line script to the VM and run it (bash/python3 on a linux host;
    powershell/cmd on a windows host). Returns combined output. Same filter as run_cmd:
    only rm -rf /, mkfs/diskpart and `format X:` are refused."""
    return _emit(shell.run_script(script, host=host, kind=kind, timeout=timeout,
                                  python=python))


@_tool(_act("Upload a local file to a VM", idempotent=True, open_world=False),
       channel=UNTRUSTED, consequential=True)
def upload_file(local_path: str, name: str | None = None, host: str | None = None):
    """Copy a file from this machine (where the labhand MCP server runs) into the VM's samples/ dir, the
    working dir of run_cmd and run_script. `name` is the path inside samples/ (sub-dirs allowed); default:
    the file's own name. An existing file of that name is replaced."""
    return _emit(shell.upload_file(local_path, name=name, host=host))


# Writes only on this machine, never on the VM; overwrite=True can replace a local file,
# so it is not read-only. Repeating the call gives the same file.
@_tool(_act("Download a file from a VM", idempotent=True, open_world=False),
       channel=UNTRUSTED, consequential=True)
def download_file(path: str, dest: str | None = None, host: str | None = None,
                  overwrite: bool = False, max_bytes: int | None = None, timeout: int = 600):
    """Copy a file from a VM to this machine (where the labhand MCP server runs), streamed
    to disk. `path` is relative to the VM's samples/ dir, or absolute. Default destination:
    $LABHAND_DOWNLOAD_DIR/<host>/ or ~/labhand-downloads/<host>/ (never inside a git
    checkout). An existing local file is kept unless overwrite=true. Returns size and
    sha256; the downloaded file is never executed."""
    return _emit(shell.download_file(path, dest=dest, host=host, overwrite=overwrite,
                                     max_bytes=max_bytes, timeout=timeout))


@_tool(_observe("Read file on a VM"),
       channel=UNTRUSTED, consequential=False)
def read_file(path: str, offset: int = 0, length: int = 4000, host: str | None = None):
    """Read a byte slice of a file that lives on a VM (pages large files)."""
    return _emit(shell.read_file(path, offset=offset, length=length, host=host))


# --- Windows desktop: read / screenshot / run a GUI program --------------------
@_tool(_observe("List Windows desktop windows"),
       channel=UNTRUSTED, consequential=False)
def win_windows(match: str | None = None, timeout: int = 40, host: str | None = None):
    """List the open windows on the Windows VM's interactive desktop as text
    (process, title, UI-Automation class/control type). Pass `match` to dump the
    inner text of one window."""
    return _emit(windows.win_windows(match=match, timeout=timeout, host=host))


@_tool(_observe("Screenshot Windows desktop"),
       channel=UNTRUSTED, consequential=False)
def win_screenshot(timeout: int = 40, host: str | None = None):
    """Capture the Windows VM's interactive desktop as an image."""
    return _emit(windows.win_screenshot(timeout=timeout, host=host))


@_tool(_act("Run GUI program on Windows"),
       channel=UNTRUSTED, consequential=False)
def win_gui_run(program: str, args: str = "", wait: int = 6, kill: bool = True,
                screenshot: bool = True, timeout: int = 60, host: str | None = None):
    """Run a program on the Windows desktop, wait, then report windows + a
    screenshot."""
    return _emit(windows.win_gui_run(program, args=args, wait=wait, kill=kill,
                                     screenshot=screenshot, timeout=timeout, host=host))


@_tool(_act("Frida-instrument a Windows process"),
       channel=UNTRUSTED, consequential=False)
def win_frida(script: str, program: str | None = None, args: str = "",
              pid: int | None = None, wait: int = 8, kill: bool = True, desktop: bool = False,
              max_lines: int = 800, timeout: int = 90, host: str | None = None,
              python: str | None = None):
    """Instrument a Windows process with a Frida JavaScript script (spawn by
    `program` or attach by `pid`); returns every send()/log() line. `python`: omit for
    the host's default interpreter (x64 on the ARM64 VM: x64 targets only); "arm64" =
    the native ARM64 Python of the inventory key <NAME>_PYTHON_ARM64, for native ARM64
    targets; or an interpreter path."""
    return _emit(windows.win_frida(script, program=program, args=args, pid=pid,
                                   wait=wait, kill=kill, desktop=desktop,
                                   max_lines=max_lines, timeout=timeout, host=host,
                                   python=python))


@_tool(_observe("Dump Windows UI control tree"),
       channel=UNTRUSTED, consequential=False)
def win_ui_tree(match: str | None = None, limit: int = 250, timeout: int = 45, host: str | None = None):
    """Dump the control tree (UI Automation + Win32) of a Windows window."""
    return _emit(windows.win_ui_tree(match=match, limit=limit, timeout=timeout, host=host))


@_tool(_act("Click Windows UI control"),
       channel=UNTRUSTED, consequential=False)
def win_ui_click(hwnd: int | None = None, target: str | None = None, window: str | None = None,
                 x: int | None = None, y: int | None = None, after: int = 1, timeout: int = 45, host: str | None = None):
    """Click a control (by handle, name, or coordinates) on the Windows desktop."""
    return _emit(windows.win_ui_click(hwnd=hwnd, target=target, window=window,
                                      x=x, y=y, after=after, timeout=timeout, host=host))


@_tool(_act("Type text into Windows UI"),
       channel=UNTRUSTED, consequential=False)
def win_ui_type(text: str, hwnd: int | None = None, target: str | None = None, window: str | None = None,
                enter: bool = False, sendkeys: bool = False, after: int = 1,
                timeout: int = 45, host: str | None = None):
    """Type text into a control / the focused window on the Windows desktop."""
    return _emit(windows.win_ui_type(text, hwnd=hwnd, target=target, window=window,
                                     enter=enter, sendkeys=sendkeys, after=after,
                                     timeout=timeout, host=host))


@_tool(_act("Send keystrokes on Windows"),
       channel=UNTRUSTED, consequential=False)
def win_key(keys: str, window: str | None = None, after: int = 1, timeout: int = 45, host: str | None = None):
    """Send keystrokes (SendKeys syntax) to a window on the Windows desktop."""
    return _emit(windows.win_key(keys, window=window, after=after, timeout=timeout, host=host))


@_tool(_act("Click sequence of Windows UI controls"),
       channel=UNTRUSTED, consequential=False)
def win_ui_seq(clicks: str, window: str | None = None, pause: int = 250, after: int = 2,
               limit: int = 250, timeout: int = 120, host: str | None = None):
    """Click a sequence of named controls in one pass on the Windows desktop."""
    return _emit(windows.win_ui_seq(clicks, window=window, pause=pause, after=after,
                                    limit=limit, timeout=timeout, host=host))


# --- Linux: GUI headless / debugger -----------------------------------------
@_tool(_act("Run GUI program on Kali (Xvfb)"),
       channel=UNTRUSTED, consequential=False)
def linux_gui_run(command: str, wait: int = 5, screen: str = "1280x800x24",
                  timeout: int = 60, host: str | None = None):
    """Run a GUI program on Kali under Xvfb and return a screenshot."""
    return _emit(linux.linux_gui_run(command, wait=wait, screen=screen,
                                     timeout=timeout, host=host))


@_tool(_act("Run gdb-python script on Kali"),
       channel=UNTRUSTED, consequential=False)
def linux_gdb(prog: str, script: str, args: str = "", gui: bool = True,
              screen: str = "1280x800x24", max_lines: int = 800, timeout: int = 120, host: str | None = None):
    """Run a gdb-python script against an ELF on Kali (ASLR off, PIE base fixed);
    returns whatever the script log()s / prints."""
    return _emit(linux.linux_gdb(prog, script, args=args, gui=gui, screen=screen,
                                 max_lines=max_lines, timeout=timeout, host=host))


@_tool(_act("Run Ghidra headless (analyzeHeadless) on a binary (Linux host)"),
       channel=UNTRUSTED, consequential=False)
def linux_ghidra(path: str, script: str = "", script_name: str = "labhand_ghidra.py",
                 script_args: list[str] | None = None, analyze: bool = True,
                 timeout: int = 300, extra: str = "", host: str | None = None):
    """Run Ghidra's analyzeHeadless on a linux host: import `path` (relative to the host
    workdir) into a throw-away read-only project, analyse it (analyze=false: -noanalysis)
    and run `script` as the post-script `script_name` (its extension picks Ghidra's script
    language: `.py` = Python 3 under PyGhidra, needs pyghidra importable on the host, else
    ok=false; `.java` = GhidraScript class; Ghidra 12 has no Jython) with `script_args`. Returns the RAW Ghidra log + script output (text: prefer
    this over driving Ghidra's GUI by screenshots). No interpretation; Ghidra is never
    installed by labhand. Runs arbitrary caller code, so it is not read-only."""
    return _emit(linux.linux_ghidra(path, script=script, script_name=script_name,
                                    script_args=tuple(script_args or ()), analyze=analyze,
                                    host=host, timeout=timeout, extra=extra))


# --- Linux: read / drive a GUI as text through AT-SPI (labhand.linux_ui) ------
@_tool(_act("Start a GUI app in a private Xvfb + D-Bus session (Linux host)"),
       channel=UNTRUSTED, consequential=False)
def linux_ui_start(command: str, name: str | None = None, screen: str = "1280x800x24",
                   wait: int = 5, timeout: int = 60, max_minutes: float = 30,
                   host: str | None = None):
    """Start `command` (a GUI program) on a linux host under its own Xvfb display and a
    PRIVATE D-Bus session bus (never the real desktop or bus), with throw-away HOME/XDG dirs
    and the accessibility switches set (Qt, GTK, Firefox, Java Swing; Chromium also needs
    --force-renderer-accessibility in `command`). Returns the session name for the other
    linux_ui_* tools; the session ends by itself after `max_minutes`."""
    return _emit(linux_ui.linux_ui_start(command, name=name, screen=screen, wait=wait,
                                         host=host, timeout=timeout, max_minutes=max_minutes))


@_tool(_observe("Read a linux_ui session's accessibility tree as text"),
       channel=UNTRUSTED, consequential=False)
def linux_ui_tree(session: str, match: str | None = None, limit: int = 250, depth: int = 30,
                  showing_only: bool = True, summary: bool = False, timeout: int = 45,
                  host: str | None = None):
    """The session's UI as text, one line per element: `#id [role] 'name' (states)
    actions=... text='...'`. Only showing elements by default (closed menus are not walked);
    `match` keeps subtrees whose name/role contains it; `limit` caps the lines. Prefer this
    over screenshots. The #ids are valid for linux_ui_click / linux_ui_type until the next
    tree of the session. summary=true: a short orientation first (windows with element
    counts, counts per role, the named buttons / fields / links / headings with #ids, at most
    60): look there, then act or ask match= for one subtree; a big app's full tree can cost
    more than a screenshot."""
    return _emit(linux_ui.linux_ui_tree(session, match=match, limit=limit, depth=depth,
                                        showing_only=showing_only, host=host, timeout=timeout,
                                        summary=summary))


@_tool(_act("Click / activate an element in a linux_ui session"),
       channel=UNTRUSTED, consequential=False)
def linux_ui_click(session: str, target: str, action: str | None = None, timeout: int = 45,
                   host: str | None = None):
    """Run an AT-SPI action on an element: `target` = an id from the last linux_ui_tree
    (`#12`), or a name / `role:name` (e.g. `menu item:About`). Default action: the first of
    click/press/activate/toggle. Returns the element's state read again afterwards plus the
    app's windows (the action reports success even when nothing changed: compare)."""
    return _emit(linux_ui.linux_ui_click(session, target, action=action, host=host,
                                         timeout=timeout))


@_tool(_act("Type text into an element of a linux_ui session"),
       channel=UNTRUSTED, consequential=False)
def linux_ui_type(session: str, text: str, target: str | None = None, enter: bool = False,
                  timeout: int = 45, host: str | None = None):
    """Replace the text of `target` (id / name / `role:name`, e.g. `text:`) with `text`:
    AT-SPI EditableText when it works, else focus + xdotool (web text fields); the text is
    read back. Without `target`, xdotool types at the keyboard focus. enter=true presses
    Return afterwards."""
    return _emit(linux_ui.linux_ui_type(session, text, target=target, enter=enter, host=host,
                                        timeout=timeout))


@_tool(_observe("Screenshot of a linux_ui session's display"),
       channel=UNTRUSTED, consequential=False)
def linux_ui_screenshot(session: str, timeout: int = 30, host: str | None = None):
    """A picture of the session's Xvfb display, for layout questions the text tree cannot
    answer."""
    return _emit(linux_ui.linux_ui_screenshot(session, host=host, timeout=timeout))


@_tool(_act("Stop a linux_ui session / list sessions", idempotent=True,
                  open_world=False),
       channel=UNTRUSTED, consequential=False)
def linux_ui_stop(session: str | None = None, timeout: int = 30, host: str | None = None):
    """End a linux_ui session: its app, Xvfb, private bus and every child process, and remove
    its dir. Without `session`: list the live sessions."""
    return _emit(linux_ui.linux_ui_stop(session=session, host=host, timeout=timeout))


# --- Linux: capability triage (raw output; the Brain interprets) ------------
@_tool(_observe("Run capa on a sample (Linux host)"),
       channel=UNTRUSTED, consequential=False)
def linux_capa(path: str, timeout: int = 120, extra: str = "", host: str | None = None):
    """Run the capa CLI on a linux host against `path` (relative to the host workdir) and
    return its RAW output. labhand does not interpret it (no capability map, no verdict)
    and does not install capa if it is missing."""
    return _emit(linux.linux_capa(path, host=host, timeout=timeout, extra=extra))


@_tool(_observe("Run YARA rules on a target (Linux host)"),
       channel=UNTRUSTED, consequential=False)
def linux_yara(rules: str, target: str, timeout: int = 60, extra: str = "",
               host: str | None = None, engine: str = "yara"):
    """Run `yara <rules> <target>` on a linux host (paths relative to the host workdir) and
    return its RAW output. engine="yarax" runs the YARA-X CLI (`yr scan`) instead.
    labhand does not interpret it and does not install yara / yr."""
    return _emit(linux.linux_yara(rules, target, host=host, timeout=timeout, extra=extra,
                                  engine=engine))


@_tool(_observe("Run a Volatility 3 plugin on a memory image (Linux host)"),
       channel=UNTRUSTED, consequential=False)
def linux_vol(image: str, plugin: str, timeout: int = 300, extra: str = "",
              host: str | None = None, vol_opts: str = ""):
    """Run Volatility 3 (`vol <vol_opts> -f <image> <plugin> <extra>`) on a linux host
    (`image` relative to the host workdir) and return its RAW output. `vol_opts` are vol's
    global options (e.g. `--offline -r json`), placed before `-f`; `extra` are plugin
    options. labhand does not interpret it and does not install Volatility 3 if missing."""
    return _emit(linux.linux_vol(image, plugin, host=host, timeout=timeout, extra=extra,
                                 vol_opts=vol_opts))


# --- background jobs --------------------------------------------------------
@_tool(_act("Start background job on a VM"),
       channel=UNTRUSTED, consequential=False)
def job_start(name: str, command: str | None = None, script: str | None = None,
              host: str | None = None, python: str | None = None, truncated: bool = False):
    """Start a background job on a VM and return immediately with its pid."""
    return _emit(jobs.job_start(name, command=command, script=script, host=host,
                                python=python, truncated=truncated))


# Not read-only: stop=True kills the job. Repeating a poll or a stop changes
# nothing further, and it only touches jobs this library started on the VM.
@_tool(_act("Poll / stop background job", idempotent=True,
                  open_world=False),
       channel=UNTRUSTED, consequential=False)
def job_poll(name: str | None = None, tail: int = 40, grep: str | None = None,
             stop: bool = False, host: str | None = None):
    """Check / tail / stop a background job (omit `name` to list all jobs)."""
    return _emit(jobs.job_poll(name=name, tail=tail, grep=grep, stop=stop, host=host))


# --- UTM power / disposable sessions (runs utmctl or virsh on THIS machine, the VM host) -----
@_tool(_observe("UTM state of a lab VM"),
       channel=TRUSTED, consequential=False)
def vm_status(host: str | None = None):
    """The state (started / stopped / suspended) of a lab host's VM in UTM (<NAME>_UTM_VM) or
    libvirt (<NAME>_LIBVIRT_VM)."""
    return _emit(utm.vm_status(host))


@_tool(_act("Start a lab VM", open_world=False),
       channel=UNTRUSTED, consequential=True)
def vm_start(host: str | None = None, disposable: bool = False, timeout: int = 300):
    """Start a lab host's VM (UTM or libvirt) and wait until SSH answers. disposable=true runs it as a
    snapshot: every disk write of the session is discarded when it stops."""
    return _emit(utm.vm_start(host, disposable=disposable, timeout=timeout))


@_tool(_act("Stop a lab VM", idempotent=True, open_world=False),
       channel=UNTRUSTED, consequential=True)
def vm_stop(host: str | None = None, how: str = "request", timeout: int = 180):
    """Stop a lab host's VM: how=request (clean shutdown), force (power off) or kill.
    Refused while a labhand background job is still running on the host."""
    return _emit(utm.vm_stop(host, how=how, timeout=timeout))


@_tool(_act("Revert a lab VM to its saved disk", open_world=False),
       channel=UNTRUSTED, consequential=True)
def vm_revert(host: str | None = None, timeout: int = 300):
    """Stop the VM and start a fresh disposable session on its saved disk (all changes of
    a disposable session are gone); waits for SSH."""
    return _emit(utm.vm_revert(host, timeout=timeout))


@_tool(_act("Snapshot a lab VM", open_world=False),
       channel=UNTRUSTED, consequential=True)
def vm_snapshot(action: str, host: str | None = None, name: str | None = None):
    """list / create / restore / delete snapshots of a lab host's VM; restore and delete only act on
    snapshots labhand created. libvirt: create and delete need the VM stopped. UTM: needs utmctl of
    UTM >= 5.0.6 (QEMU VMs: macOS 26), refused with the reason where it has no snapshot command."""
    return _emit(utm.vm_snapshot(action, host=host, name=name))


def main():
    mcp.run()


if __name__ == "__main__":
    main()
