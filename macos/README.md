# The macOS part

For a Mac as the lab host. A default `rg` (`.ignore`) and a default `pytest` run skip this folder and `labhand/macos/`.

- `labhand/macos/`: the UTM backend (`utmctl`, launchd) of `labhand.utm`. It is in the package, not here, and is loaded
  only for a host with `<NAME>_UTM_VM`. Guide: `macos/docs/UTM.md`.
- `macos/docs/LAB-ISOLATION.md`: the network boundary for VMs in UTM.
- `macos/docs/MAC-HOST.md`, `macos/scripts/install_cua_driver.py`: control of the Mac itself (Cua Driver behind the MCP
  server `labhand-mac`).
- `macos/docs/BEACON.md`: `beacon setup-project --allow-mac`.
- `macos/skills/mac-host/`: the skill for that server. `skills/sync.py` does not copy it. On the Mac, after a sync:
  `cp -R macos/skills/mac-host ~/.claude/skills/`

Search: `rg PATTERN macos labhand/macos`. Tests (fakes, no VM and no Mac needed):

```bash
~/venvs/lab/bin/python -m pytest -q -p no:cacheprovider macos/tests
```
