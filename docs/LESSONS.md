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
