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
- **The overview opens some time after the shell is on the bus** and covers the windows: wait until it was there, then
  close it.
- **A killed shell is dead some time before it can be collected**, while its last threads end. Read as "still
  running", the answer blamed the bus and not the shell.
- **A socket path holds 107 bytes.** A long runtime folder is refused at the start, not by an unclear bus error.
- **GTK4 calls a password field a plain text box** and gives a check box no accessibility action.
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
