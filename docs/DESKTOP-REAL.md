# The real screen of labhand-desktop

How `screen="real"` works. Options and known limits: `docs/DESKTOP.md`, "The real screen". **Not yet measured in a
logged-in session.**

## Two levels

| | without the extension | with it |
|---|---|---|
| tree, find, act, set text | yes | yes |
| picture | of the whole screen | also of a window or a node |
| keys, `ui_type` | into the window that the accessibility tree calls active; characters only by `ui_type` | yes |
| click, drag, scroll, `window_do` | `refused`: nothing proves which window lies there | yes |

The extension is offered by a command that **the user** runs; no tool, server or test does:

```bash
labhand-desktop-real install    # then log out and in again: GNOME loads it at a login
labhand-desktop-real status
labhand-desktop-real remove     # the files, the entry in GNOME's settings, not a halt
```

It goes to `gnome-shell/extensions/real@labhand` in the user's data folder. After a removal the running shell keeps it until
the next login. It can no longer be asked, as its key is deleted, but Super+Ctrl+Escape still halts labhand; that makes the
folder with the halt anew.

**`remove` never ends a halt**, whether a server runs or not: it says so and leaves the file, and `status` still shows it. A new
`install` does not end it either. Run `labhand-desktop-real resume`, then `remove` again: that leaves nothing. While a labhand
server has the screen, `remove` also leaves its lock and says so, because without it a second server could act beside the first;
run `remove` again when that server has ended.

**Who can call it.** It answers on the user's session bus, at `/org/labhand/Hidden` of `org.gnome.Shell`. Every program on
the bus can call `Started` (a yes or no). Everything else needs the key that the extension writes at each start into
`~/.local/state/labhand-desktop-real/key` (0600), shown once per connection. A program of the same user that can read that
file gets the same as labhand: the places, titles and process ids of the windows, what lies at a point, whether the
desktop holds the keyboard, and focus, place, maximize, unmaximize, minimize and close for a window. A program in a
sandbox without access to that folder gets nothing. The extension runs no code that it is given, sends no input and
takes no picture.

## When it stops

- **The user's input.** The shell tells how long ago the last input was. labhand asks before each of its own inputs, right
  after it, and every 50 ms. An input more than 25 ms after labhand's own last one is the user's. Then the action ends, held
  keys and buttons are let go, the answer is `refused: user active`, and nothing is sent until nobody has touched
  mouse or keyboard for 5 s.
- **A halt:** `labhand-desktop-real halt`, the end of the remote session by GNOME's own sign in the top bar, or with the
  extension Super+Ctrl+Escape. It holds for every server, also after a restart, **until the user runs
  `labhand-desktop-real resume`**. When the remote session is gone and labhand did not end it, that is a halt too, also when
  nobody has told it yet: no new session is opened in its place.
- **A dialog** that opens during the action, a dialog or menu of the desktop, or the lock screen. While a program has a
  modal dialog open, nothing is done behind it.
- **The server ends or is killed:** its helper sees the pipe close and lets go; the shell removes its devices and casts.

One server at a time acts there. The second one is told the process id of the first, which gives the screen back after 60 s
without an action, or when it ends. Reading needs no lock.

## Windows that are never touched

Terminals, ccbridge's window, password managers, the keyring, polkit, the dialogs of the desktop portal, login and password
dialogs, the lock screen, and every password field in any window. No argument or option turns this off. Titles can only
refuse, never allow. What cannot be identified is refused: an unknown process, a program of another user, a program that is
not on the accessibility bus when keys are to go there, one that does not tell which field has the keyboard, a field that
does not tell what it is (also when only its role's number is answered with an error), and an empty text field without a name.
`labhand/desktop/real_guard.py` holds the lists. The guard is asked right before each input, and the focus once more
after that.

**Which processes are judged.** Each by its executable, the script an interpreter runs (for a general name such as `app.asar`
or `main.js` the folder it lies in), and whether it or a process below it holds the master side of a pseudo-terminal, as every
terminal must. So an editor with a terminal in it is refused as a whole. Judged are the process of the window, the owner of
every node in it, and the processes above each of them; one refused is refused. This is why the web page of a refused
program, which has a process of its own, is refused with it. The walk upwards stops at

- the shell of the session, what started the shell, and process 1;
- a portal: it only starts what the user chose;
- a process that leads the session of a terminal, as a shell in a terminal window does. What is above it is the terminal in
  which the program was started by hand, and that says nothing about the program: an editor started in a terminal is allowed.
  A program that a terminal, a password manager or ccbridge starts without a terminal of its own counts as a part of it.

**Sandboxes.** A Flatpak program reaches the accessibility bus through `xdg-dbus-proxy`, so the bus names the proxy and not the
program. A window or node that belongs to `xdg-dbus-proxy` or `bwrap` cannot be identified and is refused, on both levels.

**The desktop portal.** `xdg-desktop-portal*` shows the dialogs that share the screen, allow input or give permissions. Nothing
is sent there. Its file chooser is the same program and is refused with them: choose the file yourself, or use the hidden screen.

**Password dialogs.** A window that holds a password field, in view or not, is a password dialog whatever its title says:
`ui_act`, `ui_click`, and Return, space or Alt with a letter by `ui_key` are refused in it. In a web page this holds for the
form around the password field, or for the whole page when there is no form; the rest of the page can be used. Keys other than
those go into the field with the focus, never into the password field.

**Windows too large to be read.** Nothing is pressed in a window that cannot be read whole: at most 4000 parts, in 4 s (`ui_act`:
in the time of the call), and each part must tell what lies in it. A long web page or list is over that, and on a busy machine a shorter one too. Text and keys go there
only when all that is in view was read and a field in view has the keyboard. The refusal says so. What helps: a shorter page, or
the hidden screen.

**How a password field is known.** By its role; GTK4's own password field tells it as a number (seen with GTK 4.22). Else by the
dots it shows, by the action that shows its text, or by its name: password, passphrase, passcode, PIN, secret, security code,
access key, API key (also with `-` or `_`), token, OTP, some words of other languages, and in Vietnamese mật khẩu, mật mã, mã PIN, mã xác nhận, mã bảo
mật. An empty field without a name is refused too, and nothing is pressed in a GTK4 window that has one.
**What stays unrecognised:** a plain text field that the program only made invisible, while it is empty and has a name with none
of these words ("Code", "Key", or a word of another language). It is filled in, and its window's button is pressed. From the first
character on it shows dots and is refused.

**Which field has the keyboard.** The whole window is read for it, also what is scrolled out of view. When no field says that
it has the focus, keys are refused, except in a window that was read whole, holds no editable field and shows no web page.

**While a key is held.** A combination, or a click with a modifier, is judged as a whole before its first key goes down.
Between the modifier and the key only short questions are asked: is it the same window, does the same field still say that it
has the focus. When not, what is held is let go and the action ends. The window is never read again then: that can take
seconds, and a key that you type meanwhile would arrive as Ctrl with that key.

Combinations that belong to the desktop (Super, Alt+Tab, Alt+F4, Ctrl+Alt+...) are refused; `window_do` closes a window.

## Text, clipboard, pictures

`ui_type` writes by the accessibility layer and reads back. Where that is not possible it pastes: the user's clipboard is
saved before and put back afterwards; what the user copied meanwhile stays. When it holds something that cannot be put back whole, nothing is pasted. A picture
is never written to disk and never logged. **A picture shows whatever is on the screen**, a password manager's window too.
`ui_tree`, `ui_find` and `desktop_status` do not tell the texts of password managers, the keyring and login programs: only
the program, its process id and "withheld". An accessibility bus that needs more than 0.5 s for one question is told as
`accessibility: slow` in the answer; one that does not answer refuses the action.
