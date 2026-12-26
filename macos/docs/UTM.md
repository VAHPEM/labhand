# UTM power & disposable sessions — `labhand.utm`

Runs `utmctl` on the Mac, not over SSH (`labhand/macos/utmctl.py`). Needs `<NAME>_UTM_VM` in the inventory. The calls
and the clean stop are the same as for libvirt: `docs/TOOLS.md`. `vm_snapshot` works once UTM >= 5.0.6 (+ macOS 26 for
QEMU) and is refused with that reason before. How the VMs are isolated: `macos/docs/LAB-ISOLATION.md`.

## utmctl and macOS Automation (OSStatus -1743): the launchd route

**Cause (measured 2026-11-29, macOS 15.5, UTM 4.7.4).** `utmctl` talks to UTM with Apple Events,
and macOS (TCC) charges them to the *responsible process* of the caller's process tree, not to
`utmctl` and not to Terminal or Claude. Under Desktop Commander / ccbridge / the board panes that
is `/usr/local/bin/node`: hardened runtime, no `com.apple.security.automation.apple-events`
entitlement, so tccd denies without a prompt and never lists node in System Settings > Automation:

    tccd ... requires entitlement com.apple.security.automation.apple-events but it is missing for
      responsible={identifier=node, responsible_path=/usr/local/bin/node}, accessing={com.utmapp.utmctl ...}
    tccd ... AccessRequestIndirect: Policy disallows prompt for /usr/local/bin/node; access to kTCCServiceAppleEvents denied

`utmctl list` then prints `OSStatus error -1743` and an empty list; `utmctl status <vm>` says only
"Virtual machine not found". Granting Terminal or Claude does nothing; detaching (ppid 1) keeps the
responsible process.

**Route.** `labhand.macos._utm_launchd` runs every utmctl call (status, start, stop, list, snapshot, ...)
as a transient job that launchd starts in the GUI domain: a throw-away plist in a temp dir
(`RunAtLoad`, no `KeepAlive`, label `com.labhand.utmctl.<pid>.<ns>.<rand>`), `launchctl bootstrap
gui/<uid>`, poll `launchctl print` for the exit code, stdout + stderr read from files, then always
`launchctl bootout` by the caller (kills utmctl on a timeout) and the temp dir removed. Nothing goes to
`~/Library/LaunchAgents`. A launchd-started utmctl is its own responsible process; tccd attributes
it to UTM.app itself and accepts it, no prompt (measured): `BUNDLE_ATTRIBUTION: validation of
responsible executable /Applications/UTM.app/Contents/MacOS/utmctl is Valid ... resolves to attributed
bundle: file:///Applications/UTM.app/`. Overhead ~0.25 s per call.

**Cleanup without the caller.** The same `bootstrap` also loads a small watcher job
(`<label>.watch`, `/bin/sh`): it waits for utmctl's job to exit, keeps its final `launchctl print`
text in the temp dir (so the caller still reads the exit code), then boots out utmctl's job and
itself; past the caller's timeout + 30 s it boots both out anyway. So a caller killed mid-call
(SIGTERM / SIGKILL skip Python's `finally`, e.g. an MCP client stopping `labhand-mcp`) leaves no
`com.labhand.utmctl.*` job loaded once utmctl ends. The temp dir is `labhand-utmctl-<pid>-*`; the
next call removes those of dead pids.

**Fallback.** labhand calls utmctl directly as before only when utmctl provably did not run:
no launchctl (e.g. Linux), `LABHAND_UTM_LAUNCHD=0`, `bootstrap` returned a non-zero code (e.g. an
SSH login without a GUI session), launchd could not spawn utmctl (`state = spawn scheduled`,
`last exit code = 78: EX_CONFIG`, reported at once, not after the timeout), or the job got -1743
(the Apple Event was refused, so nothing changed). A `bootstrap` that hangs (15 s) or cannot run
is *not* a fallback: the job may already run, so labhand boots the label out and returns an error
(`launchctl bootstrap gave no answer ...; not retried`) instead of risking a second start / stop.
A real `exit 78` of utmctl is its exit code (launchd prints it as `78: EX_CONFIG` too). If the
direct call is denied too, the tool fails with `AUTOMATION_DENIED`, which names the cause and the
fix. `LABHAND_LAUNCHCTL` overrides the launchctl path (tests).

**Diagnose.** Right after a failing call run (zsh's builtin `log` shadows `/usr/bin/log`):

    /usr/bin/log show --last 30s --style compact --predicate 'process == "tccd"' | grep -i appleevents

`responsible=... /usr/local/bin/node` = a direct call from a node tree (route not used: check
`launchctl print gui/$(id -u)` works in this session); `responsible=com.utmapp.utmctl` denied =
allow utmctl > UTM in System Settings > Privacy & Security > Automation. Tests:
`macos/tests/test_utm_launchd.py` (fake launchctl / utmctl); live: `vm_status('kali')` from a node tree.
