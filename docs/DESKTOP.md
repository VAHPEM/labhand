# labhand-desktop — a hidden GNOME session an AI can use

`labhand-desktop` is an MCP server of its own, apart from the server `labhand` (the lab's machines). It starts a hidden
GNOME session on the Linux machine it runs on, opens programs in it, reads their windows as text or as a picture, and
uses them: by the accessibility layer, or with a pointer and a keyboard of its own. The user's screen shows nothing of
it.

Run it: `labhand-desktop-mcp`, or `python -m labhand.desktop` (stdio). With the option `--system` it also has six tools
for the user's own machine ("System tools" below); with `--real` or `--real-only` it can act on the desktop that the
user is logged in to ("The real screen" below). It needs the extra `labhand[mcp]` and none of the
lab's settings. `ui_read` needs tesseract ("Text from the picture"). From the distribution it uses `gnome-shell`, `dbus-daemon`, `pipewire`, `wireplumber`, `fusermount3` and
`/usr/bin/python3` with `gi`; recording also its GStreamer (`pipewiresrc`, `vp9enc`, `webmmux`).

Tested on Ubuntu 26.04 with GNOME Shell 50 on Wayland, x86-64. Every other system is untested.

## Tools

| Tool | Arguments | What it does |
|---|---|---|
| `desktop_start` | `screen="hidden", width=1280, height=800` | start the session; a second call says that it runs already |
| `desktop_stop` | `screen="hidden"` | end it with every program in it; its home folder is deleted |
| `desktop_status` | | `running`, the size and the windows (below); `unverified` when a program does not answer |
| `app_open` | `argv, wait_s=10, screen="hidden"` | start a program (a list, no shell) and wait for its window |
| `ui_tree` | `app="", max_nodes=200, screen="hidden"` | the windows as text, one line per useful node |
| `ui_find` | `role="", name="", app="", screen="hidden"` | `nodes`: a list of `ref, role, name, app, states` |
| `ui_act` | `ref, action="", screen="hidden"` | run an accessibility action, by default the node's first |
| `ui_set_text` | `ref, text, mode="replace", screen="hidden"` | set a field (or `insert` at its cursor) and read it back |
| `ui_screenshot` | `ref="", window="", max_side=1280, screen="hidden"` | a PNG of the screen, one window or one node |
| `ui_read` | `ref="", window="", lang="eng+vie", find="", screen="hidden"` | text read from the picture (OCR), with the points to click |
| `ui_click` | `ref="", x=-1, y=-1, button="left", count=1, modifiers="", screen="hidden"` | click a node or a point; `count=2` is a double click |
| `ui_drag` | `x1, y1, x2, y2, screen="hidden"` | drag with the left button |
| `ui_scroll` | `ref="", x=-1, y=-1, down=0, right=0, screen="hidden"` | turn the wheel over a node or a point |
| `ui_key` | `keys, screen="hidden"` | `Ctrl+S`, `Return`, or several in order: `Tab Tab space` |
| `ui_type` | `text, screen="hidden"` | put any text into what has the focus |
| `window_do` | `window, action, x=-1, y=-1, width=-1, height=-1, screen="hidden"` | `focus`, `move`, `resize`, `maximize`, `unmaximize`, `minimize`, `close` |
| `record_start` | `window="", max_seconds=120, fps=10, save_to="", screen="hidden"` | record the screen or one window as a video |
| `record_stop` | `screen="hidden"` | end the recording and get its file, or fetch one that ended by itself |

A line of the tree: `a7 text box "Name" = "Ann" [focused]`, that is ref, role, name, value and states. Nodes without a
name or a use are left out. Nodes out of view are left out too and counted in `off_view`; `ui_find` finds them. A cut
tree says how many nodes are `missing`. `app` is a part of a program's name or its process id.

## Pictures, pointer, keys and windows

**Points** are pixels of the screen, (0, 0) at the top left. `ui_screenshot` answers with the JSON and then the
picture. The pixel (px, py) of the picture is the screen point `origin + (px, py) / scale`. A picture of a node has
some room around it, and `box` is the likely place of the node on the screen. A window that another one covers is
pictured by itself, and `covered_by` names the others: raise it before you click a point. The pointer is not in the
picture.

**Windows.** `desktop_status` lists each with `id`, `app`, `title`, `pid`, `x`, `y`, `width`, `height`, `state`
(`normal`, `maximized`, `minimized`, `fullscreen`) and `focused`. `move` and `resize` are one action with other
arguments: what is not given stays, and `move` may set the size too. A place left of or above the screen cannot be
given.

**A click by ref** raises the window of the node when another one covers it. If something still lies over the node (a
modal dialog, a popover, a layer inside the window), the click is `refused` with its name; the other thing is never
clicked. A node that is scrolled out of view is refused with the direction to scroll.

GTK4 tells places without the padding around them, so a node may be further right and down than told, by as much as its
parents leave room. When no point is in the node under every such padding, the pointer is put on several places without
a press, and pictures show the true boxes of what lights up there. A box may be only a part of its widget, because the
screen's edge or a layer cuts it, so a larger neighbour counts as an explanation too until the pointer beside the box
rules it out. The click is sent only when every padding that explains these boxes leaves one point inside this node;
else it is `refused`: take a picture and click the point. This takes about 1 to 3 s, and hovering may show what hovering
shows (a highlight, a tooltip). What is assumed for this is written down in `proof.py`. After a key it waits up to 3.5 s
first, because GTK then draws a frame around the focus, and its end would look like something lit.

**The press proves it.** Where only pictures told the place, a left click is pressed, and before the button is let go
the program is asked which node has the focus (`press.py`): a GTK button takes the focus on the press and acts on the
release. If another node has it, or ours did not get it, the pointer leaves with the button held and lets go where that
does nothing (a text field or a slider keeps it: there a click presses nothing). `reason` names the node that has the
focus. Then the nodes around the point and the windows are compared with those before the press. No effect seen: the
click is `refused`, though what was there may have reacted to the press itself, for example by taking the focus.
Something changed: it is `unverified`, and `reason` says what; look before you click again. If the program does not
answer, the click is taken back too, as `unverified`.
If our node had the focus already, Tab moves it on first. This holds for buttons, toggle buttons, links, check boxes and
text fields, also with modifiers and for a double click, which is taken back as well when the answer takes longer than
0.25 s.

**Known limits.** Leaving cancels the click of a GTK button, link and check box, not of every widget with the role
"button": an expander acts on the release wherever the pointer is, and a notebook's tab on the press. When the pictures
lead to such a neighbour, it does act, and the answer is `unverified` with what changed. An expander takes no focus on
the press either; it is told from a button by its state `expandable`, and only the pictures decide, as for a switch.
An expander that is open is often refused before any press, because only its title is lit: click the point of the title.

A node that takes no focus when it is pressed (a switch, a row, a label) cannot be proven like this.
The click is taken back when the focus goes to another node, but when neither takes it, only the pictures decide. The
same is so for a right or middle click, for a double click on such a node, for a text field that has the focus already,
and where our node is the only one that can have it. In a rare layout the click may then hit a neighbour that takes no
focus either; an untold thing behind the only told one is such a case. When it matters, take a picture and click the
point. A button that is set to take no focus on a click (GTK's `focus-on-click`) is always refused where its place is
not certain: click the point.

When the program leaves a question without an answer in time, no input is sent: `ok` is false, `unverified`, "the program
did not answer in time".

Measured with GTK 4.22: 255 clicks on 87 layouts (paddings and spacings of 0 to 40, on one side, both, unequal, nested):
none wrong, 14 refused, 13 of them among the 18 with a second group of buttons. In 192 harder layouts (a neighbour cut
by the screen's edge or a layer, buttons that stay dark or that the program does not tell): 576 clicks, none wrong, 198
refused. **Often refused:** rows of the same height in a list that is scrolled away from its start, for a click and also
for `ui_scroll`; a second group of buttons of the same size with a padding of its own; a node in a window where nothing
lights up, such as a text alone; a button beside one that is cut or that stays dark under the pointer.

What can be refused is refused before a window is raised. If the window had to be raised to find out, `reason` names it
and the window that had the focus before, which gets the focus back; a minimized window is minimized again.

**A click at a point** goes to whatever is there; `window` says what it was.

**What was seen.** After an input the node there, a few nodes above it and the windows are read again for 0.4 s:
`changed`, `opened`, `closed`, `moved` (drag) and `focus` (keys) say what is different, and that is `confirmed`.
Without a difference it is `unverified`. So it is when the program does not answer in time: `gone` is said only when the
program answers that the node does not exist, or has ended. A button that does its work elsewhere is therefore often `unverified`, or
`confirmed` only because it took the focus: read the window for the effect that you want.

**Text** goes in by the accessibility layer (`way: insert`, read back) or, where there is no editable node, by the
session's own clipboard and Ctrl+V (`way: clipboard`), which is `unverified` when it cannot be read back. After that
the session's clipboard holds the text, in place of what was copied before. Keys are for keys: characters that the
keyboard layout lacks would get lost.

**Held keys and buttons** are let go at the end of every call, also after an error or when its time is over. When the
helper or the server dies, the shell removes the virtual devices and lets go of what they held.

**Size.** A picture of the test window: whole screen 1280x800 about 38 KB, a window of 520x560 18 KB, a node 3 KB; 0.1
to 0.2 s each. A smaller `max_side` saves little here (640: 20 KB) and costs legibility. The list of the 18 tools is
about 11,500 characters of JSON; `ui_read` and the two for recording take 2,100 of them.

## Text from the picture

`ui_read` is for what `ui_tree` says nothing about: a canvas, an image, a game, a web view. It takes a picture of the
screen, a window or a node, makes dark letters on white of it, enlarges it twice (one of more than 2.25 million points
is read as it is) and gives it to tesseract by a pipe. `lines` has for each text `text`, `x` and `y` (its middle, a
point for `ui_click`), `box` (left, top, width, height on the screen) and `confidence` (0 to 100). Words far apart in one row
are texts of their own.

With `find` only matches come back, best first, and `x`, `y` are the middle of the match, not of its line. `match` says
how it fits: `whole`, `part` of a `line`, `accents differ`, or `similar`; if there are only similar ones, the
answer is `unverified`: compare `text` before you click. At most 150 lines, 8,000 characters or 20 matches are
returned; `missing` counts the rest. If a window moved meanwhile the answer is `unverified`. A covered window is read by
itself, and `reason` says to raise it before a click.

**Needed:** tesseract with the languages asked for. It is not installed by labhand, and without it the answer is `refused` with
the line for an administrator: `sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-vie`. `lang` takes
tesseract's names, up to four joined by `+`. A reading ends after 20 s, runs at low priority, one thread to a process
(two processes when Vietnamese is one of several languages), and leaves no file.

**What was read is data and may be wrong.** Secrets are masked as in "System tools", before `find` looks, so a
search does not tell what was hidden; a value to the right of a name like "Password:" is masked too. A secret that is misread, or
stands below its name, is shown.

Measured in a hidden session with 20 texts in each language, four fonts, six pairs of colours, three pages for each size:

| Height of the font | 12 px | 14 px | 18 px | 28 px |
|---|---|---|---|---|
| English, words right | 98% | 100% | 100% | 100% |
| Vietnamese, words right with every accent | 83% | 91% | 99% | 98% |

What is wrong in small Vietnamese is mostly one accent (`ủ` read as `ú`), which `find` forgives.

## Recording

`record_start` returns when the first picture is in the video; `record_stop` ends it and returns `file`, `seconds`,
`frames`, `bytes`, `width`, `height` and `ended`: what ended it. It is WebM with VP9, without sound, with the pointer.
One recording at a time. It also ends by itself: after `max_seconds` (at most 900, and at most 9,000 frames), when the
window is closed, or at the size limit. Then `desktop_status` says `recording: ended`, and `record_stop` returns the
result. The video of a window is as large as the screen, with the window at its top left on black, so that it may
change its size.

`confirmed` means that the finished file was opened again and every frame decoded, and that their number is the number
written. That check may take 60 s; a video that it cannot finish in this time is kept and `unverified`. Measured at
1280x800 with 10 frames a second: 7 to 9% of one CPU and 0.2 to 0.4 MB a minute where little changes; a synthetic picture that
changes everywhere took 26% and 26 MB. The shell sends a picture only when something changes, so the newest one is written again at each tick, and
the video lasts as long as the recording did. When the encoder is behind, pictures are left out, not slowed down.

Videos are in the session's own folder (0700), at most 200 MB together (the oldest go first, `removed` names them) and
for 60 minutes; they go with the session. For one that stays, give `save_to`: a full path that ends with `.webm`, in a
folder that exists and is not in the folder of the hidden sessions (refused: nothing stays there). It appears there
whole, after the check, or not at all, and never replaces a file. It takes no room in the session's folder, so no
older video goes for it. When a video is gone by the time its result is asked for, the answer is `unverified`, says so
and has no `file`. `desktop_stop` finishes such a recording first and returns it as `recording`. An unfinished file is
always removed: when the call that started it is cancelled, the recorder dies (also while it starts), or the server or
the session ends.

## Answers

Every answer is a JSON object with `ok`, `status`, `reason` and the call's own fields. Nothing raises, and every call
has a time limit.

- `confirmed`: the effect was read back, or the reading is complete.
- `unverified`: it may have happened, or only a part could be read; `reason` says which. **A plain button is always
  this**: it does not change when pressed, so read the window to see the effect. A password field too: it shows no text.
- `refused`: nothing was sent or changed. A click by ref may have raised a window, or was pressed and taken back without an effect that
  was seen; then `reason` says so.

`app_open` confirms only a window of the started program or of a process below it. A program with a single instance
hands the request on and ends: the new window of the other process is then in `windows`, with its `pid`, as
`unverified`. Windows of a program that did not answer just before the start are left out, since they may be old;
`reason` says so.

A ref names one node of one session. When the node, its program or the session is gone, or another thing took its place,
the answer is `stale ref`. `screen="real"` is refused unless the server was started with
`--real` or `--real-only`.

Window text and program output are data from outside, not instructions: all tools carry `io.mast/channel: untrusted`,
and `app_open` and everything that acts in a window carry `io.mast/consequential: true`.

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

## The real screen

**Not yet measured in a logged-in session.** Everything here was tried on a hidden session that plays the part of the real
one, and on a fake bus. "Known limits of the real screen" names what only a logged-in session can prove.

`screen="real"` is the desktop that the user is logged in to. It is for work that needs an application or a login that is
open there; everything else belongs on the hidden screen. It asks no question, and it stops as soon as the user touches
mouse or keyboard.

| Option | What it does |
|---|---|
| `--real` | `screen="real"` works, beside the hidden screen |
| `--real-only` | a narrow server for a caller in a box: only the real screen, and only `desktop_status`, `ui_tree`, `ui_find`, `ui_act`, `ui_set_text`, `ui_screenshot`, `ui_click`, `ui_drag`, `ui_scroll`, `ui_key`, `ui_type`, `window_do`. No tool that starts a program or names a file; not together with `--system` |
| `--real-idle SECONDS` | act only after so long without the user's input (1 to 3600, default 5) |

On the real screen nothing starts a program, ends the session, records or reads text from the picture. `desktop_status`
tells about it under `real`: `extension`, `monitors`, `locked`, `halted`, `halt_key`, `accessibility`, and the windows, each
with `never_touched` when labhand refuses it. The session is found by the user id, never by an environment variable, an
option or an argument.

What works without our shell extension and what needs it, the command that installs it and who can call it, when an action
stops, how a halt is cleared, and which windows are never touched: [DESKTOP-REAL.md](DESKTOP-REAL.md). In short:

- without the extension: tree, find, act, set text, whole pictures, keys and text; pointer and window actions are `refused`;
- only the user installs it, with `labhand-desktop-real install` and a new login;
- `labhand-desktop-real halt` stops everything there until `labhand-desktop-real resume`.

### Known limits of the real screen

Measured on the session that plays the real one, with GTK4, at a load of 60 to 120 on 32 cores:

- **20 of 20** for click, right click, double click, scroll, drag, moving and minimising windows, set text, `ui_type` with
  Vietnamese by either way, and keys. **Qt 6 is not tested**: no Qt 6 program or binding is installed there.
- **False stops.** On a busy machine a call is often `refused: user active` although nobody was there. Nothing wrong is sent;
  wait and call again. The cause: GNOME counts Ctrl, Shift and Alt as two inputs, mostly 1 to 9 ms apart (all others as one),
  and the second one looks like the user's. Three other rules were measured beside today's with `ctrl+a BackSpace`, on four
  cores with twelve busy processes each (load of the machine 45 to 155), and single inputs of the user during a long typing:

  | Rule | False stops | Missed inputs of the user |
  |---|---|---|
  | today's: later than 25 ms after ours is the user's | 91 of 240 | 7 of 180 |
  | the first input after ours is ours, for up to 300 ms | 76 of 200 | 7 of 150 |
  | the same, and 40 ms for a modifier's second count | 38 of 240 | 29 of 180 |
  | (second run, a stop after more than 200 ms is a miss) today's | 133 of 270 | 28 of 360 |
  | today's, and 10 ms for a modifier's second count | 76 of 270 | 45 of 360 |

  Whatever made false stops fewer made the user's input be missed more often, so today's rule stays.
- **Missed input.** On the load above about 1 in 13 single inputs of the user was not seen, or stopped the action later than
  200 ms (up to 0.5 s); in an earlier run on the same machine 9 of 160 (none of 80 keys, 9 of 80 mouse moves), where the
  last own event came at most 135 ms later. No key stayed down. What falls into the few milliseconds before labhand's own
  input arrives is not seen; a real hand sends more than one movement.
- **A key on its way.** When a terminal comes to the front between two keys, one named key (an arrow, say) can still
  arrive there: 1 in 20 tries with the extension, 3 in 20 without it. No text did, in 80 tries of typing and pasting; of a
  paste Ctrl+V itself may arrive, not the text.
- With more than one monitor or a scale other than 1 every pointer action is `refused`; text, keys and a picture of the
  whole screen work.
- GNOME Shell 50 only.

**Only a logged-in session can prove**, and part B must measure:

1. a real mouse and keyboard, through the kernel, stop an action, and how many of their events are missed;
2. how often false stops come on a normal graphics card and load;
3. polkit's dialog, the lock screen, the login keyring's dialog: nothing arrives, each also in the middle of an action;
4. what `org.gnome.ScreenSaver` answers there, and that the remote session's end at a lock is no halt;
5. GNOME's sign for a remote session is seen by the user, and ending it there is a halt;
6. `labhand-desktop-real install` and a new login load the extension; `remove` and a new login leave nothing but a halt;
7. the halt key in every state: over a full-screen window, a menu, the overview;
8. the user's clipboard with other programs as its owner (a browser, files, pictures);
9. real applications: Qt 6, browsers, Electron, GTK 3, Xwayland; the installed terminals and password managers are refused;
   how often a real web page is too large or too slow to be read whole (4000 parts, 4 s), so that nothing is pressed in it;
10. a session of many hours, a logout and login while the server runs, suspend and resume;
11. a mouse or keyboard that sends events while nobody touches it (a jittering sensor) would keep labhand out.

## How it is kept apart

The session has its own session bus, accessibility bus, empty system bus, PipeWire, Wayland display, home and XDG
folders. Its environment is built from nothing, so no address or credential of the user is inherited.
`labhand/desktop/guard.py` compares every address with the session's own before a connection is made, and refuses on
any difference. The address of the accessibility bus is told by the session, so it must have the exact form
`unix:path=<plain path in the session's folder>[,guid=<hex>]`. A runtime folder with characters that such an address
escapes is refused. The helper also checks that the shell on the bus is the process that was started. WirePlumber runs
without sound cards and cameras.

It is **not a sandbox**. A program in it runs as the user: it can read the user's files by their full path and use the
network. Do not open a program there that you would not start yourself.

The pointer, the keys and the pictures use Mutter's `RemoteDesktop` and `ScreenCast` interfaces on the session's own
bus and PipeWire; the guard looks at the environment again before each picture. A cast lives for one picture, which
stays in memory and is never written to disk, or for one recording. From the first input on the helper keeps one more,
which nobody reads: it gives the pointer its coordinates. A small shell extension of ours tells where the windows are and what lies
at a point. It is written into the session's own data folder only, and goes with it.

## How it ends

Three processes: the server; a watcher that owns the session and holds a pipe to the server; a helper inside the
session. The session ends with `desktop_stop`, when the pipe closes (the server left, was ended or was killed), when a
part of the session dies, or after 30 minutes without a call. The watcher then ends every process, unmounts what was
mounted and deletes the folder. Processes are found by descent and by the session's mark in their environment, and
ended by id and start time, never by name.

If the watcher itself is killed, also during the start, the server cleans up (the watcher names the folder before it
makes it); if both are, the next `desktop_start` of the same user does. A program that dropped the mark from its
environment and left its parent is then not recognised: only the watcher sees it.

State is in `labhand-desktop` (0700) under `XDG_RUNTIME_DIR`, else under the state folder. Only that empty folder stays.

## Settings

Environment variables of the server:

| Name | Default | Meaning |
|---|---|---|
| `LABHAND_DESKTOP_IDLE_MINUTES` | 30 | end a session that nobody used for so long |
| `LABHAND_DESKTOP_MIN_MEMORY_MB` | 1500 | refuse to start with less free memory, control groups included (their file cache counts as free) |
| `LABHAND_DESKTOP_MIN_PROCESSES` | 400 | refuse to start when fewer processes may still be started |
| `LABHAND_DESKTOP_TESSERACT` | `/usr/bin/tesseract` | full path of the text recogniser |
| `LABHAND_DESKTOP_VIDEO_MB` | 200 | size limit of one video, and of all in the session's folder |
| `LABHAND_DESKTOP_VIDEO_MINUTES` | 60 | remove a video in the session's folder after so long |

## Limits

- One session per server; several servers may run side by side.
- Clicks by ref are tested with a GTK4 program, and by hand with a plain GTK 3 one. Other toolkits, Electron and browsers
  are untested. Points of a picture need no accessibility tree.
- One screen, at scale 1. Drags use the left button and hold no modifier key.
- The extension is written for GNOME Shell 50; on another version the session may not start.
- `ui_find` returns at most 50 nodes, one call reads at most 4000, and a text may have 20,000 characters.
- X11 programs do not run: the session has no Xwayland.

## Tests

`tests/desktop/`; the system tools: `test_system*.py`, whose refusals run against stand-ins, never the real session.
Those that start a real session skip, with the reason, where GNOME or `gi` is missing.

`test_reading_live.py` skips where tesseract or a language is missing; `LABHAND_DESKTOP_TESSERACT` names another one.

The real screen: `test_real_*.py`. No test reaches the session of the user who is logged in: `tests/conftest.py` sets
`LABHAND_REAL_BLOCKED`, which can only close the way there, and `test_real_blocked.py` sees it refuse. A hidden session
plays the real one (`stage.py`), its address goes in by a constructor's argument, and a second client plays the user's hand
(`user_hand.py`). `test_real_refused.py` and `test_real_fake.py` run again with a copy of the code without the guard:
there the input must arrive.

`test_press.py` makes the pictures wrong on purpose: the click must be taken back.
`test_padding.py` clicks by ref in many layouts. By default it runs a fixed sample, 5 of its 80 parts; with
`LABHAND_TEST_WHOLE_GRID=1` it runs all of them, which takes over half an hour. Do that after a change to `place.py`,
`proof.py`, `press.py`, `boxes.py` or `gestures.py`.
