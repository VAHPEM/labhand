# CLAUDE.md — labhand

Rules for one area are in `.claude/rules/<area>.md`; Claude Code loads each when you open a file of that area.

## What this is

**labhand, the Muscle:** a deterministic, `$0` Python library that lets an AI operate lab machines over SSH, today a
Kali Linux VM and a Windows VM. Every function runs something on a machine and returns the raw output as a
`VMResult`. The Brain is whoever imports it or drives it over MCP.
**beacon** lives in the same repository: it supervises long Claude Code runs with a ledger.

## Map

- `labhand/`: the library. Calls and their arguments: `docs/TOOLS.md`. Settings, `VMResult`, design and a list of
  the modules: `docs/DESIGN.md`.
- `labhand/mcp_server.py`: the same tools as the MCP server `labhand` (command `labhand-mcp`).
- `labhand/desktop/`: another MCP server, `labhand-desktop`: a hidden GNOME session on this machine. `docs/DESKTOP.md`.
- `beacon/`: the supervisor. `beacon/README.md`.
- `skills/`: the agent skills. The copies in `.claude/skills/` are generated.
- `scripts/lab/`: builds the lab on a Linux host. `docs/LAB-SETUP.md`.
- `macos/` and `labhand/macos/`: the macOS part, which searches and tests skip. Only for a Mac: `macos/README.md`.
- `docs/`: also `LINUX-UI.md`, `LIBVIRT.md`, `LAB-ISOLATION.md` and `LAB-FINGERPRINTS.md`.
- `tests/`: pytest without any VM; beacon's are in `tests/beacon/`.
- The research study is in a git-ignored workspace: read its own CLAUDE.md and STATUS.md first.

`docs/LESSONS.md` tells what went wrong before: read it before you set up a machine, add a line when something new
bites.

## Rules for every change

- **The repository is public.** Never commit `.env`, `.env.*`, `.ssh_keys/` or a private key (all git-ignored), nor a
  real user name, home path, host name or address.
- **No interpretation.** labhand returns raw output and knows no "flag", "challenge" or "task"; the Brain concludes.
  It makes no model calls.
- **A failure is a `VMResult` with `ok=False`**, never an exception.
- **A killed call leaves no process on the VM, and a finished call leaves no scratch file.**
- **The lab is free-action; network isolation is the boundary.** `docs/LAB-ISOLATION.md`.
- A changed tool, setting or behaviour changes its page in `docs/` too. License: Apache-2.0.

## Tests

Run the tests related to your change: the touched test files, or `-k <keyword>`:

```bash
~/venvs/lab/bin/python -m pytest -q -p no:cacheprovider tests/test_shell_files.py | tail -n 20
```

The full suite (`tests`) runs once before merging, by whoever supervises the work.

Working without a supervisor: find with `rg -n` and read line ranges, keep output small, use subagents only for wide
read-only searches, and stop at a checkpoint past about 150,000 tokens of context (Haiku: 90,000).
- Between unrelated tasks, start fresh (clear or compact) rather than carrying context over; a pause over 5 minutes expires the prompt cache, so compact before stepping away.
- Pipe every Bash that can dump output through `| tail -n 20` (or `head -n 20`); read files with `Read` by offset/limit and search with `rg -n` — never `cat` or `grep` in Bash.
