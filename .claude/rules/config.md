---
paths:
  - "labhand/config.py"
  - "labhand/hosts.py"
  - ".env.example"
  - "tests/test_hosts.py"
  - "tests/test_workdir.py"
---
# Configuration

Full rules: `docs/DESIGN.md`, "Configure". Example: `.env.example`.

- labhand reads `.env` and `.ssh_keys/` next to the package; `LABHAND_ENV` and `LABHAND_SSH_KEY` override them.
- **Hosts are a named inventory:** `LABHAND_HOSTS=kali,windows`, per host `<NAME>_HOST`, `<NAME>_USER`, `<NAME>_OS`
  (`linux` or `windows`), optional `<NAME>_PYTHON`, `<NAME>_UTM_VM` or `<NAME>_LIBVIRT_VM`,
  `<NAME>_GHIDRA_HEADLESS`, `<NAME>_PYTHON_ARM64`. The old `KALI_*` / `WIN_*` keys must keep working.
- **`LABHAND_WORKDIR`** (default `samples`, under the SSH user's home): every tool starts there; spills, jobs and
  uploads land there.
- **`LABHAND_SCRATCH_PREFIX`** (default `_lh_`, or `random`) starts every scratch name.
