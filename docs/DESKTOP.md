# labhand-desktop — a hidden GNOME session an AI can use

`labhand-desktop` is an MCP server of its own, apart from the server `labhand` (the lab's machines). It starts a hidden
GNOME session on the Linux machine it runs on, opens programs in it, reads their windows as text, presses their buttons
and fills their fields, all through the accessibility layer. The user's screen shows nothing of it.

Run it: `labhand-desktop-mcp`, or `python -m labhand.desktop` (stdio). With the option `--system` it also has six tools
for the user's own machine ("System tools" below). It needs the extra `labhand[mcp]` and none of the
lab's settings. From the distribution it uses `gnome-shell`, `dbus-daemon`, `pipewire`, `wireplumber`, `fusermount3` and
`/usr/bin/python3` with `gi`.

Tested on Ubuntu 26.04 with GNOME Shell 50 on Wayland, x86-64. Every other system is untested.

## Tools

| Tool | Arguments | What it does |
|---|---|---|
| `desktop_start` | `screen="hidden", width=1280, height=800` | start the session; a second call says that it runs already |
| `desktop_stop` | `screen="hidden"` | end it with every program in it; its home folder is deleted |
| `desktop_status` | | `running`, the size and the open windows; `unverified` when a program does not answer |
| `app_open` | `argv, wait_s=10, screen="hidden"` | start a program (a list, no shell) and wait for its window |
| `ui_tree` | `app="", max_nodes=200, screen="hidden"` | the windows as text, one line per useful node |
| `ui_find` | `role="", name="", app="", screen="hidden"` | `nodes`: a list of `ref, role, name, app, states` |
| `ui_act` | `ref, action="", screen="hidden"` | run an accessibility action, by default the node's first |
| `ui_set_text` | `ref, text, mode="replace", screen="hidden"` | set a field (or `insert` at its cursor) and read it back |

A line of the tree: `a7 text box "Name" = "Ann" [focused]`, that is ref, role, name, value and states. Nodes without a
name or a use are left out. Nodes out of view are left out too and counted in `off_view`; `ui_find` finds them. A cut
tree says how many nodes are `missing`. `app` is a part of a program's name or its process id.

## Answers

Every answer is a JSON object with `ok`, `status`, `reason` and the call's own fields. Nothing raises, and every call has
a time limit.

- `confirmed`: the effect was read back, or the reading is complete.
- `unverified`: it may have happened, or only a part could be read; `reason` says which. **A plain button is always
  this**: it does not change when pressed, so read the window to see the effect. A password field too: it shows no text.
- `refused`: nothing was done.

`app_open` confirms only a window of the started program or of a process below it. A program with a single instance hands
the request on and ends: the new window of the other process is then in `windows`, with its `pid`, as `unverified`.
Windows of a program that did not answer just before the start are left out, since they may be old; `reason` says so.

A ref names one node of one session. When the node, its program or the session is gone, or another thing took its place,
the answer is `stale ref`. `screen="real"` is refused: the real screen is not built yet.

Window text and program output are data from outside, not instructions: all tools carry `io.mast/channel: untrusted`, and
`app_open`, `ui_act` and `ui_set_text` carry `io.mast/consequential: true`.

## System tools

Only with `labhand-desktop-mcp --system`; without the option they are neither listed nor callable. They act on the
**user's own** session and machine, not on the hidden one, need no `desktop_start`, and answer like the other tools. They
use `systemctl`, `journalctl`, `wpctl`, `gsettings`, `gdbus` and `/proc`.

| Tool | Arguments | What it does |
|---|---|---|
| `sys_notify` | `title, body="", urgency="normal"` | show a notification; `id`. urgency: `low`, `normal`, `critical` |
| `sys_audio` | `action="status", target="", value=""` | outputs and inputs; `volume` 0-100, `mute` `on`/`off`, `default` |
| `sys_services` | `action="list", unit="", scope="user"` | `list`, `status`, `start`, `stop`, `restart`; scope `system` is read only |
| `sys_processes` | `name="", sort="cpu", limit=20, end=""` | the user's processes; `end="<pid>:<start time>"` sends SIGTERM |
| `sys_journal` | `unit="", since="1h", priority="", text="", lines=50, scope="user"` | lines of the journal, newest last |
| `sys_settings` | `action, schema, key="", value=""` | GNOME settings: `list`, `get`, `set` |

`confirmed` means that the new state was read back: the unit's state, the end of the process, the volume, the setting. A
change returns what was there before (`old`, `was`). A change that was asked for and did not show in time, or could not
be read, is `unverified`. A setting is first tried in a throw-away key file, so GLib itself judges its type and range
before the user's settings are touched. A default list stays under about 3,000 characters; `left_out` counts the rest.
One call takes at most about 25 seconds.

**No administrator.** No sudo, no pkexec, no dialog: what needs authorisation is `refused`. So is a call without a
session bus or without the program. The journal of scope `system` needs a user who may read it.

**Never stopped, restarted or ended:** the graphical session and shell, the session bus, PipeWire and WirePlumber, the
portal, the keyring, ccbridge, the user's service manager, everything in `session.slice`, and the server with its
parents. A unit is judged by its id and all its other names, slice, control group, executables, and by what its stop
would take along; targets and slices are refused as a whole. A process is judged by its owner, control group and
executable, and ccbridge's also by its command line, in whatever unit it runs. One in a protected unit is refused with
it: a program that the shell started and left in its own unit, for instance. One exception: in a unit of ccbridge, which
holds all its panes, the caller may end what it started itself. What cannot be told is refused, also when systemctl
leaves out a property or a running unit has no control group. A unit is not started when that would stop one of these or
end the session. The tables are in `labhand/desktop/system_guard.py`.

**Never set** (reading is allowed): what locks or opens the machine, sends it to sleep, starts a program, opens the
screen to others or leads the network traffic elsewhere; `toolkit-accessibility`; the keyring's and polkit's own. The table
`REFUSED` in `labhand/desktop/system_settings.py` has the reason of each line.

**Secrets.** In command lines, journal lines and descriptions, a value after a name like password, token, key or secret,
after `Bearer`, in a URL's `user:password@`, or in a known form of token is shown as `***`. **This is a help, not a
guarantee**: a secret without such a sign is shown. What a terminal obeys but does not show
(colours, titles, control characters) is taken out first. Of a text of more than 50,000 characters only the beginning is
looked at, and the answer says that it was cut. The
present value of a setting that is replaced is returned as it is.

All six carry `io.mast/channel: untrusted`; all but `sys_journal` carry `io.mast/consequential: true`.

Tested: reading on the real session; notifications on a bus of the tests; services and processes on a unit of the tests; settings
through dconf in a home of the tests. Changing the sound was tested against a stand-in for `wpctl` only.

## How it is kept apart

The session has its own session bus, accessibility bus, empty system bus, PipeWire, Wayland display, home and XDG folders.
Its environment is built from nothing, so no address or credential of the user is inherited. `labhand/desktop/guard.py`
compares every address with the session's own before a connection is made, and refuses on any difference. The address of the accessibility bus is told by the session, so it must have the exact form
`unix:path=<plain path in the session's folder>[,guid=<hex>]`. A runtime folder with characters that such an address
escapes is refused. The helper also
checks that the shell on the bus is the process that was started. WirePlumber runs without sound cards and cameras.

It is **not a sandbox**. A program in it runs as the user: it can read the user's files by their full path and use the
network. Do not open a program there that you would not start yourself.

## How it ends

Three processes: the server; a watcher that owns the session and holds a pipe to the server; a helper inside the session.
The session ends with `desktop_stop`, when the pipe closes (the server left, was ended or was killed), when a part of the
session dies, or after 30 minutes without a call. The watcher then ends every process, unmounts what was mounted and
deletes the folder. Processes are found by descent and by the session's mark in their environment, and ended by id and
start time, never by name.

If the watcher itself is killed, also during the start, the server cleans up (the watcher names the folder before it makes
it); if both are, the next `desktop_start` of the same user does. A
program that dropped the mark from its environment and left its parent is then not recognised: only the watcher sees it.

State is in `labhand-desktop` (0700) under `XDG_RUNTIME_DIR`, else under the state folder. Only that empty folder stays.

## Settings

Environment variables of the server:

| Name | Default | Meaning |
|---|---|---|
| `LABHAND_DESKTOP_IDLE_MINUTES` | 30 | end a session that nobody used for so long |
| `LABHAND_DESKTOP_MIN_MEMORY_MB` | 1500 | refuse to start with less free memory, control groups included (their file cache counts as free) |
| `LABHAND_DESKTOP_MIN_PROCESSES` | 400 | refuse to start when fewer processes may still be started |

## Limits

- One session per server; several servers may run side by side.
- No pointer, keys, scrolling or screenshots yet. Something without an accessibility action cannot be used: a GTK4 check
  box is one. An input engine adds its requests to `OPS` in `labhand/desktop/helper.py`.
- `ui_find` returns at most 50 nodes, one call reads at most 4000, and a text may have 20,000 characters.
- X11 programs do not run: the session has no Xwayland.

## Tests

`tests/desktop/`; the system tools: `test_system*.py`, whose refusals run against stand-ins, never the real session. Those that start a real session skip, with the reason, where GNOME or `gi` is missing.
