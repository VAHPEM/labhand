# The real screen of labhand-desktop

How `screen="real"` works. Options: `docs/DESKTOP.md`, "The real screen". What was measured in a really logged-in session is
below, under "Measured in a logged-in session", with what stays open.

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

It goes to `gnome-shell/extensions/real@labhand` in the user's data folder. A removal unloads it at once, and
Super+Ctrl+Escape no longer halts labhand then; `labhand-desktop-real halt` still does.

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
is sent there. On GNOME 50 its file chooser is a window of the file manager, and which one cannot be told: while a chooser is open,
**every** window of the file manager is refused, and an action under way ends. Choose the file yourself, or use the hidden screen.

**Password dialogs.** A window that holds a password field, in view or not, is a password dialog whatever its title says:
`ui_act`, `ui_click`, and Return, space or Alt with a letter by `ui_key` are refused in it. In a web page this holds for the
form around the password field, or for the whole page when there is no form; the rest of the page can be used. Keys other than
those go into the field with the focus, never into the password field.

**Windows too large to be read.** Nothing is pressed in a window that cannot be read whole: at most 10000 parts, in 4 s (`ui_act`:
in the time of the call), and each part must tell what lies in it. A very long web page or list is over that, and on a busy machine
a shorter one too. Text and keys go there only when all that is in view was read and a field in view has the keyboard. The refusal
says so. What helps: a shorter page, or the hidden screen.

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

## Measured in a logged-in session

One virtual machine, a user logged in to GNOME Shell 50.1 on Wayland, 1280 x 800, **no graphics card**, 4 cores, idle beside the
test. GTK 4.22.4, GTK 3.24.52, Qt 6.10.2, Chromium 159 (snap), Electron 45.8.2. The user's hand was a keyboard, a mouse and a
tablet made with `/dev/uinput`. What arrived was read from the target program's own log, never from labhand's answer.

**On the accessibility bus as normally started** (`toolkit-accessibility` false): GTK 4, GTK 3 (also under Xwayland) and Qt 6 with
all their parts. Chromium and Electron only with their window, without anything in it. The setting `toolkit-accessibility`, the
screen reader's switch and `ACCESSIBILITY_ENABLED=1` changed nothing there. **To use a browser or an Electron program, the user
must start it with `--force-renderer-accessibility`.** Firefox was not installed: not measured.

**Ten local pages in Chromium with that flag**, limits 10000 parts and 4 s; all ten were read whole:

| Page | Parts | Read whole in | `ui_act` on a button | `ui_key` |
|---|---|---|---|---|
| form, login, mail | 272, 243, 788 | 0.1 to 0.3 s | sent, 0.5 to 0.8 s | sent, 0.4 to 0.6 s |
| article, news front page | 546, 1782 | 0.2 s, 0.5 s | no button to press | sent, 1.1 s, 2.3 s |
| application of 1000, 3000 parts | 1005, 2559 | 0.4 s, 1.0 s | sent, 1.0 s, 1.6 s | sent, 0.6 s, 1.1 s |
| application of 5000, 10000 parts | 4113, 8005 | 1.6 s, 3.1 s | sent, 2.0 s, 3.8 s | sent, 1.6 s, 3.3 s |
| table of 400 rows, 8 columns | 7023 | 2.5 s | not tried | sent, 8.4 s |

`ui_find` still looks at 4000 parts at most; in the table it answered "not every window could be read". With the limit of 4000 that
the guard had before, the table and the last two applications were refused.

**All kinds of input**, 20 of each, counted in the target's log. With the extension: GTK 4 and Qt 6 all 16 kinds 20 of 20;
Chromium and Electron the 14 that they offer. `ui_set_text` is refused there, as their fields have no way to set a text: use
`ui_type`. Of its 40 texts there 3 arrived twice: the call had answered `refused: user active` when the paste was already out, and the
test simply called again. **When such an answer says that inputs had been sent, look at the window before you call again.** Without
the extension text, keys and `ui_act` arrive in all four, and all 7 kinds of pointer action are refused. Vietnamese, emoji and characters
outside the BMP arrive letter for letter.

**The user's input**, 40 single ones each during a long drag and a long typing:

| Input | Noticed within 200 ms | Slowest | Missed |
|---|---|---|---|
| a key | 80 of 80 | 44 ms | 0 |
| a short movement of the hand (12 events, 8 ms apart) | 80 of 80 | 42 ms | 0 |
| one single mouse event of 2 pixels (measured before the last changes) | 71 of 80 | 55 ms | 9, not noticed at all |

No key or button stayed down. The third row is not what a hand does, but a mouse that sends one event now and then is seen less
surely.

**Two hours with nobody at the machine** (on the code before the five fixes named below): 125 minutes, 2754 calls, one every
2.7 s. False stops: 25 in the first 90 minutes, none in the last 35. That was the load of the computer under the virtual machine, not time: in turns, two versions of the code had as many.

| | Start | After 5 minutes | End |
|---|---|---|---|
| server: memory, open files | 93 MB, 10 | 97 MB, 10 | 97 MB, 10 |
| helper: memory, open files | 36 MB, 9 | 54 MB, 10 | 65 MB, 10 (58 to 71 on the way) |
| a click, a drag, `ui_type`, on average | | 0.63 s, 1.81 s, 0.08 s | 0.56 s, 1.62 s, 0.04 s |

Every key and button that went down came up. The open files of the other programs that listen on the accessibility bus did not grow
(ibus 16, the GTK portal 15, the desktop icons 23), so labhand's calls add none there. That they grow with every program that is
started, up to their limit, was seen in an earlier study and not measured again.

**After the five fixes** (the last question before a drop, the look after a step of the wheel, Qt's positions, an unanswered
question after a key, an unknown goal of a drag) short rounds were run again. What is above and not named here was measured before
them.

| Round | Tries | Result |
|---|---|---|
| a terminal or a GTK 4 window opens after the last movement of a drag | 20 | 11 refused, 9 confirmed with the drop in the right window, none elsewhere |
| the same in step with a scroll; between the steps of a scroll | 20; 20 | all refused, none elsewhere |
| the same between the clicks of a double click | 20 | 17 refused, 3 confirmed with both in the right window, none elsewhere |
| a window that covers all opens in a drag | 40 | all refused, nothing dropped |
| Qt 6: text behind an emoji and characters outside the BMP, twice in a row | 20 | all right |
| all kinds of input, also a drag onto a plain area of another program | 5 each | GTK 4, Qt 6, Chromium: all; Electron: all, but one text arrived twice, as the test called again after `user active` |
| a drag across 60 pixels of bare desktop | 20 | all confirmed and dropped |
| 10 keys and 10 movements of the user's hand, in a drag and in a typing | 40 | all noticed, the slowest after 14 ms, nothing left down |
| server and helper killed in a drag | 1 each | the button came up after 38 and 16 ms |
| time of a drag, a scroll, a click, before and after the fixes | 20 each | 2.22 and 2.36 s, 0.82 and 0.82 s, 0.65 and 0.70 s |

In that round of the hand 33 more typings of 50 keys had stopped as `user active` before the hand came, and were tried again: a long
row of keys is where false stops are most frequent.

**The two hours above were not repeated after the fixes, only 30 minutes:** 636 calls, one false stop. The helper grew from 34 to 44 MB in the
first 10 minutes and stayed there; open files (server 6, helper 10) and the times of all actions stayed the same.

**After four more repairs** (where a stopped drag lets go, moving a window by its title bar, a scroll that begins on a tooltip, the
text about a possible drop) these rounds were run on the final code; the two hours, the 30 minutes and the table above are from before:

| Round | Tries | Result |
|---|---|---|
| the user's hand stops a drag over the bare desktop, a terminal has come to lie over the start | 10 | nothing in the terminal, let go over the top bar, at most 113 ms after the hand |
| the same with `halt` | 10 | the same, at most 137 ms |
| a GTK 4 window moved by its title bar by 620 and 260 pixels to a free place; a Qt 6 one | 20; 5 | all moved, `confirmed` |
| a window that covers all opens in a drag | 10 | all refused, nothing dropped |
| a window opens after the last movement of a drag | 10 | 7 refused, 3 confirmed with the drop in the right window, none elsewhere |
| a drag across 60 pixels of bare desktop | 10 | all confirmed and dropped |
| all kinds of input, GTK 4 and Qt 6 | 5 each | all arrived |

In the first two rounds the test made each step of the drag 100 ms longer, and a stop can wait for the step under way.

**Refused windows.** The terminal ptyxis, polkit's dialog, the lock screen, the keyring's dialog, a password field in GTK 4, Qt 6 and
Chromium. Before an action: no key, text, click or drag arrived; scrolling and minimising a window with a password field are allowed.
Opening at some moment of a typing, a drag or `ui_type`, 9 times each: no key press, text or click arrived in 72 of 72
(those seven and the portal's file chooser). The **release** of an arrow key that went down before can reach the new window. Dialogs of the desktop took the exact password
afterwards, so nothing had come before it. Ptyxis is the only terminal installed there. In step with an input it is not as good:

**A window that opens in step with an input.** The last question and the input are two messages to the shell, and a window can get
the focus between them. This cannot be closed from outside the shell. The worst case, a GTK 4 password window started at the same
moment as the action, 90 tries: **one key reached it in 2 of 30**, a press in 0 of 30 drags and 0 of 30 clicks (1 of 30 drags in
the run before). That is one press, or one key or combination, never more:

- After each press, key, step of the wheel and drop labhand looks again. When another window may have got it, the action ends as
  `refused`, "may have got the last input", never `confirmed`. Without the extension the accessibility bus is asked; no answer
  in time refuses too.
- All steps of a scroll, and all presses of a double or triple click, are for the window that got the first one. A menu or tooltip
  of the same program may get a wheel step too, and so may the program's window below a menu or tooltip that got the first step and
  closed; nothing else. A press never goes on to another window. When an action stops part way the answer says how much went out
  ("3 of 10 wheel steps went out"): look before you call again.
- `ui_type` sends no character as a key. Of a paste, Ctrl+V itself can arrive, not the text.
- While a button is held, a new window of another program, or of a kind that is never touched, ends the action before the next
  movement. A new window of the same program (a menu, a drag icon, a target that opens) does not.
- A new window that got the press sees the press, one movement away and a release outside it: no click. When it covers all of the
  first window and GNOME's top bar cannot be reached, the release goes to it as well, and that is a click there.

**Where a drag lets go.** The last question before the drop is what lies at the goal, after the pause that the target needs. When the
program there does not answer, or does not tell what the part holds, the drag is refused: it may be a password field. A plain area
of a program that answers is fine.

- **A drag that is cut off** goes back to a free point of the window where it began. When a window has opened since the action began
  the button is let go over an empty part of GNOME's top bar instead: the shell lists a window some milliseconds before it shows it,
  so what looks free may not be. There a dropped file (3 of 3) or selected text (10 of 10) changes nothing. **A tab of a text editor
  comes loose as a window of its own,** as it also does when it is let go over its own window.
- **When the bar cannot be reached** (a full-screen window, no bar), or nothing free is left, or a window opens as the button is let
  go, the answer is `refused` and says "something may have been dropped", and on which window when that is known. It says so too when
  the screen was locked in the drag. When nothing free is left the pointer stays where it is; it never goes to a covered start.
- **When the user's hand or a halt stops the drag** the button is let go without a question to the shell, which could take a second to
  answer. That happens where the pointer is, and the answer says that something may have been dropped there. Over the bare desktop
  the pointer first goes to a point of the top bar that was found free before the button went down, and nothing is dropped. Without
  such a point it goes to where the drag began, if that still lay in its first window at the last look; else it stays. When the shell
  itself ends the session, by GNOME's own sign or the lock, it lets go where the pointer is, also over the desktop; the answer says so.
- **Across the bare desktop.** The desktop's icons are a window that the shell does not list. A drag may cross it when it lay at
  that point before the button went down and is still the same window. It gets no press and no drop: a drag of anything but a window
  that ends there goes out, is cut off before its last movement, and is `refused`. A drag of less than 20 pixels to the left or
  up that ends on the desktop's icons is cut off after its last movement, not before it; nothing drops.
- **Moving a window by its title bar** to a free place works: the window comes along, so the goal lies in it. When such a drag is
  refused on its way, the button may be let go over the top bar, and GNOME then maximises the window.
- **Making a window larger by its edge** is not reliable: use `window_do` with `resize`. Taken 3 pixels outside the edge, the window
  grew up to the last step, but the answer is `refused`, "a part of the desktop itself lies there", as the pointer ends beside the
  window (GTK 4 and Qt 6). Taken 1 pixel inside, it worked in Qt 6 (from the corner only the height grew), and in GTK 4 it did
  nothing and was `refused`.

**Halt and lock.** Super+Ctrl+Escape halted 5 of 5 times each over a normal window, a full-screen window, a menu, the overview, the
shell's own menu, in a drag and in a typing, within 187 ms from the first of the three keys. While labhand has the screen, GNOME shows
an orange button "Stop Screen Sharing" in the top bar, also in a picture; a click on it halted 10 of 10. `resume` clears both.
`org.gnome.ScreenSaver.GetActive` answers false, and true on the lock screen; a lock in the middle of an action ended it 6 of 6
times, was no halt, and labhand acted again after the unlock.

**Extension.** Loaded after `install` and a new login. After `remove` GNOME unloads it **at once**, so its halt key ends there; use
`labhand-desktop-real halt` until the server is gone. After `remove` and a new login nothing was left but a halt that was on, and it
said so; after `resume` and `remove` nothing. 105 clicks by ref with overlapping windows, some while a third one opened: none
in a wrong window.

**Endings.** Server or helper killed 78 times in a drag, a typing or with a modifier held: nothing stayed down, no late event, no
screen cast left (looked at 24 times), and the user's next key came plain. After a logout and login in an action the same
server works in the new session; the action itself answers `unverified`.

**The clipboard** after a paste: a browser's (8 types) and a picture came back 5 of 5. Of the file manager's five types three were
the same; the two of the file portal hold a one-time key that is new at every reading, so whether a sandboxed program can still paste
such files is open. A text of 2.6 MB cannot be put back: nothing was pasted and it was left alone.

**Not measured:** suspend and resume (the machine's login manager refuses it), a graphics card, Firefox, other terminals and password
managers, a mouse that sends events while nobody touches it (it would keep labhand out).

## Measured on a session that plays the real one

With GTK4, at a load of 60 to 120 on 32 cores:

- **20 of 20** for click, right click, double click, scroll, drag, moving and minimising windows, set text, `ui_type` with
  Vietnamese by either way, and keys.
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

## Text, clipboard, pictures

`ui_type` writes by the accessibility layer and reads back. Where that is not possible it pastes: the user's clipboard is
saved before and put back afterwards; what the user copied meanwhile stays. When it holds something that cannot be put back whole, nothing is pasted. A picture
is never written to disk and never logged. **A picture shows whatever is on the screen**, a password manager's window too.
`ui_tree`, `ui_find` and `desktop_status` do not tell the texts of password managers, the keyring and login programs: only
the program, its process id and "withheld". An accessibility bus that needs more than 0.5 s for one question is told as
`accessibility: slow` in the answer; one that does not answer refuses the action.

## Tests

`tests/desktop/test_real_*.py`. No test reaches the session of the user who is logged in: `tests/conftest.py` sets
`LABHAND_REAL_BLOCKED`, which can only close the way there, and `test_real_blocked.py` sees it refuse. A hidden session
plays the real one (`stage.py`), its address goes in by a constructor's argument, and a second client plays the user's hand
(`user_hand.py`). `test_real_refused.py` and `test_real_fake.py` run again with a copy of the code without the guard:
there the input must arrive.
`test_real_workflow.py` sees every request that only the hidden screen has, and every step of a workflow, refused here.
