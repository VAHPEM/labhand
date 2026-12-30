# Lessons from connecting labhand to Claude on Linux

- **A moved or new machine:** register the MCP server again (`docs/LAB-SETUP.md`, step 6). Without it no
  session says anything: the tools are just not there.
- **A virtual environment copied from another machine** keeps scripts whose `#!` line names that machine's
  Python. Build the environment again where it runs.
- **Mast's default policy** lets an unattended worker do one action, then only read. Its mode for a
  repository's own tests ran labhand's tests on Kali completely.
- **The first normal start of the Windows machine** took about four minutes until SSH answered. Python there
  may be installed per user and not on the PATH: set `WINDOWS_PYTHON` to its full path.
- **After an unattended job** the machines are put back from outside (`docs/LAB-SETUP.md`, step 6).
- **Tests set the signal state they need.** A shell's background job starts with SIGINT ignored, and
  `beacon watch` rightly keeps ignoring it; restore what the test found.

## A hidden GNOME session

- **A second WirePlumber opens the machine's real sound cards and cameras.** Its hardware profiles are switched off in
  the session's own configuration.
- **libatspi looks for the accessibility bus by itself**, so no check comes before it. The helper speaks D-Bus directly.
- **A killed document portal leaves its mount**, and the folder below cannot be deleted before `fusermount3 -uz`.
- **The overview opens some time after the shell is on the bus** and covers the windows. `start-in-overview` is false in
  the session's settings, and the session is ready only when the shell's own start is over: until then an invisible pane
  takes every click.
- **A killed shell is dead some time before it can be collected**, while its last threads end. Read as "still
  running", the answer blamed the bus and not the shell.
- **A socket path holds 107 bytes.** A long runtime folder is refused at the start, not by an unclear bus error.
- **GTK4 names a password field a plain text box** (only the number of its role tells it) and gives a check box no accessibility action.
- **mcp 1.7 goes on after its client closed the pipe**, and a session would stay with it. The server watches its own
  input. Test on the oldest SDK that is allowed, with a real session.
- **A process that is ending refuses the read of its environment** (also to its owner) while `/proc` still calls it
  running. A mark in the environment does not find it then; wait for its end by id and start time.
- **GDBus decodes `%2e` in an address and takes the last of two equal keys.** A check of the written text passed
  addresses that led elsewhere. Accept only the exact form that is expected, never a list of bad ones.
- **A new window is not always that of the program just started.** Compare its process id before calling it opened.
- **A parent-death signal that is asked for after the parent died never comes.** A child compares its parent's id with the
  one from before the fork, right after `prctl`. Until it runs its program it also carries no mark to find it by.
- **A list that was read only in part cannot say what is new.** Keep who did not answer and leave their windows out.
- **Say the name of a folder before making it**, so that whoever outlives its maker can remove it.
- **GTK4 leaves its parents' padding out of the place it tells**, and the error adds up on the way down. A popover's place
  is told in the surface of its parent, but it is a window of its own. A click straight at the told place hits the neighbour.
- **A widget that lights up under the pointer shows a place, not a name.** With a padding as large as the step of the
  buttons the neighbour lights up exactly where ours was told. Only a place that no other known node can explain counts.
- **What is lit may be only a part of a widget**: the screen's edge, a scrolled parent or a layer cuts it, and then a
  large neighbour shows a box as small as our button. A larger node is ruled out only by pointing beside the box, at
  two points that one layer could not hide without hiding the box.
- **An overlay scroll bar shows up when the pointer moves** and is lit together with the row under it. Measure what is
  lit up and down at the pointer first, then sideways.
- **A default for "no answer" is a wrong answer in waiting.** A toolkit whose name did not come in time was taken for one
  that tells true places, and the click went to the neighbour. Silence ends the request.
- **GTK4 has no accessibility call that identifies a node by sight**: `GrabFocus` answers "not supported" (4.22).
- **A GTK4 button takes the focus on the press and acts on the release.** So the program can be asked in between what was
  hit, and leaving the button before the release takes the click back. A switch and a list row take no focus then.
- **A GTK4 expander is told as a button too, but takes no focus on the press and acts on the release wherever the
  pointer is**; a notebook's tab acts on the press. The state `expandable` tells an expander from a button (4.22).
- **A window opens with the focus on its first button**, and a press there moves nothing: move the focus on first.
- **After a key GTK draws a frame around the focus for about 3 s.** When it goes, a comparison of pictures sees a change
  beside the pointer that is none. Wait for it.
- **A test that must fail on the old code has to be run on the old code.** A layout copied nearly right (26 instead of 28
  pixels) passed there and proved nothing.
- **Room at the end of a parent is not half its padding**: all of it may be on one side. The limit is the whole room.
- **A program that does not answer is not a node that is gone.** Tell silence from the answer "no such object".
- **Mutter 50 never enables the clipboard twice in one session**: after `DisableClipboard` the next `EnableClipboard`
  fails with "Already enabled". Enable it once and take the offer back with an empty `SetSelection`.
- **The shell reads every new clipboard offer at once**, before Ctrl+V. That read is not the program's.
- **Mutter ends a clipboard read a moment after its reader has seen the end.** A second read right after it can fail with
  "Tried to read in parallel" (27 of 11529 pairs), which looks like an empty clipboard. Ask again.
- **The shell calls a window maximised or minimised before its size or the focus has followed.** Wait for that too, or
  the answer holds the old place.
- **The button that the pointer just left is still lit for a moment.** Two pictures compared too soon show a neighbour.
- **The first click of a new virtual pointer gets lost**: a program must learn of the device first (0.2 s).
- **A test that lists files after its fixture took a picture cannot see the file that picture left.** Break the code on
  purpose once and see the test fail.

## The user's own session

- **The names of units do not tell what carries the session.** GNOME puts its services into `session.slice`, but the
  keyring is in `app.slice`, and a program may stay in the shell's own unit. Look at slice, control group and executable.
- **All panes of ccbridge can share one unit**, so a guard that goes by the unit alone also forbids a caller its own
  child processes. Look at who started the process as well.
- **Starting a unit can end the session too:** `gnome-session-restart-dbus.service` stops the bus, and a unit that conflicts
  with a running one stops it.
- **`wpctl` ends with 0 for a node that does not exist.** Read its text.
- **`gsettings` writes a value in its own way** (`prefer-dark` becomes `'prefer-dark'`), so a comparison with the typed
  text fails. Set it in a key file first and compare with what that gives.
- **The description of a unit made with `systemd-run` is its command line**, and so is the journal line of its start:
  secrets are there too.
- **`systemctl show` prints `ExecStart` and `Description` raw.** An empty line in a command looks like the end of the unit,
  and a line of it like another property. Read free text in a call of its own (`--value --property=ExecStart`).
- **`journalctl --output=json` gives `null` for a message of more than 4096 bytes** although `--grep` found the text in it.
  With `--all` it gives the whole.
- **A log in colour has escape codes between a name and its value.** Take them out before looking for secrets:
  all control characters, not only the known colours (`tput sgr0` ends with `\x0f` in screen and tmux).
- **A pattern whose repeat can run over its own beginning costs the square of the text** (`\x9d[^\x07]*`), and no time
  limit interrupts it. End the repeat at every character that can begin it, cut the text first, and time hostile texts.
- **dconf keeps `dconf/user` in the runtime folder and in the configuration folder.** A test that uses one folder for both
  has its database called corrupt, while `gsettings set` ends with 0. Read back what was set.
- **GTK4 does not tell an empty password field from any other field**; only the dots that stand in it afterwards do. Who
  records input must decide after the call, and leave out what it could not see (keys that also closed the window).
- **The same focus before and after a call does not say that the keys went there**: `Tab`, a password, `Return` can end
  where it began, and a terminal without echo looks like a list. Look at what the keys can do, not only at both ends.
- **A name that is somewhere in the window does not tell the row.** With one row left, "Ann" in a line "Last viewed"
  made the step for Ann's row act on Bob's. Compare the names of the row itself.
- **Tesseract takes one background for a whole page.** A dark button on a light window is a black block to it. Turn each
  area of one colour into dark on white first (`labhand/desktop/paper.py`).
- **Tesseract with `eng+vie` drops Vietnamese accents on short texts**, since the English model wins with a high confidence.
  Read once more with `vie` alone and take its accents.
- **A screen cast sends a picture only when something changes.** A recording of a still screen has no frames, and one that
  ends still is too short: write the newest picture again by a clock of your own.
- **Counting screen casts finds one that is no leak:** the pointer's session keeps its own from the first input on. Send an
  input first, then compare with that number.
- **GNOME shows a message at the start of a hidden session** ("Screen Lock disabled"), which lies over windows for some
  seconds: a picture taken then does not show what is below it.
- **The method copy of a GStreamer buffer in Python gives the same buffer once more.** A new time set on it also changes the ones that
  still wait in a queue, and an encoder that falls behind then loses frames. Use `copy_region`; test with a slow encoder.
- **Mutter tells when the last input was, not whose it was.** Our own arrives some milliseconds after the call returns, on a
  busy machine later, and Ctrl, Shift and Alt count twice; then ours looks like the user's. Every wait for our own input hides
  one of the user's: measure false stops and missed inputs together before changing the rule.
- **The accessibility tree tells up to 94 ms late that a window lost the focus.** Ask the shell where it can be asked; without
  it send no character as a key, only text into a field that was named.
- **GTK4 tells a password field only by the number of its role:** `GetRoleName` says "text box", `GetRole` says 40. An entry that
  was only made invisible tells nothing: it shows dots, and an empty one looks like any other.
- **"Nothing was found" is not "nothing is there".** A read that ran out of time or stopped at its limit found no password field,
  and that counted as a window without one. Allow only on a read that was complete.
- **A web page says "focused" beside the field in it that has the keyboard.** When that field was not read, the page alone
  proves nothing.
- **A test that nothing arrives proves nothing alone.** Run it again without the guard: there it must arrive.
- **The owner of an accessibility node is not always the program that the user sees.** A web page belongs to
  `WebKitWebProcess`, a Flatpak program to `xdg-dbus-proxy`. Judge the window's process and those above it too.
- **WebKitGTK answers "" to `GetRoleName`, fails on `GetActions`, and tells its first node by a well-known bus name,** the
  others by the unique one. Ask `GetRole` for the number, `GetName` for each action, and resolve the name to its owner.
- **What is not in view can have the keyboard.** A search for the focus must read what is scrolled away as well.
- **A signal can come after the call that needs it.** When something of ours is gone, ask why before making it anew: else the
  user's halt is lost.
- **A deleted lock file still locks for whoever holds it,** and the next one makes a new file. After `flock` compare the open
  file with the one at the path.
- **PyGObject closes a D-Bus connection that no variable holds,** and its names vanish from the bus without an error.
- **Whatever is asked between a modifier and its key must be short.** A guard that read the whole page there held Ctrl for up
  to 5 s, and a `w` typed by the user arrived as Ctrl+W. Judge the whole combination before the first key.
- **What must hold until the user ends it is deleted by nothing else.** `remove` asked whether a server still runs before it
  deleted the halt; three ways to ask each left a case (idle, without a helper, not asked yet), and that server acted again.

## A logged-in GNOME session

- **Chromium and Electron tell which of their windows is active only after a client has registered for an accessibility event**
  (Chromium 159, Electron 45). Until then every window says that it is not. A counting script with libatspi beside the test registered
  one, and so hid this from the test: look with nothing else on the bus.
- **The portal's file chooser of GNOME 50 is a window of the file manager** (`org.gnome.Nautilus`), not of `xdg-desktop-portal*`.
- **Electron and Chromium write their command line again as one word with spaces** in `/proc/PID/cmdline`.
- **Qt takes the length of `InsertText` in units of UTF-16, not bytes.** Told the bytes, it writes what lies behind the text in its
  memory into the field. Its positions (caret, selection) count the same way: one emoji before the caret shifts everything by one.
  It also leaves its own title bar and border out of the size that it tells for a window.
- **The shell lists a new window some milliseconds before it shows it.** In that moment "what lies at this point" still names the
  window below, and a drop let go there falls into the new one (2 of 20). Ask the list too, not only the point.
- **Ubuntu's desktop icons are a window that the shell leaves out of its list.** A guard that took what is not listed for new refused
  every drag across a piece of bare desktop.
- **A page that shows the browser's own network error is a page too:** its 249 parts were first counted as the test page's.
  Look at the title before counting.
