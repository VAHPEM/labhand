# labhand-desktop — a hidden GNOME session an AI can use

`labhand-desktop` is an MCP server of its own, apart from the server `labhand` (the lab's machines). It starts a hidden
GNOME session on the Linux machine it runs on, opens programs in it, reads their windows as text, presses their buttons
and fills their fields, all through the accessibility layer. The user's screen shows nothing of it.

Run it: `labhand-desktop-mcp`, or `python -m labhand.desktop` (stdio). It needs the extra `labhand[mcp]` and none of the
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

`tests/desktop/`. Those that start a real session skip, with the reason, where GNOME or `gi` is missing.
