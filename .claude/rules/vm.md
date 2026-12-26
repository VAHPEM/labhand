---
paths:
  - "labhand/utm.py"
  - "labhand/_libvirt.py"
  - "scripts/lab/*"
  - "tests/test_utm*.py"
  - "tests/test_libvirt.py"
  - "tests/test_lab_setup.py"
  - "tests/fake_virsh.py"
---
# VM power and the lab machines

- `labhand/utm.py`: `vm_status`, `vm_start`, `vm_stop`, `vm_revert`, `vm_snapshot`. It runs `virsh` for
  a libvirt host (`labhand/_libvirt.py`, `docs/LIBVIRT.md`) and `utmctl` for a UTM one (`macos/docs/UTM.md`).
- `scripts/lab/` builds the libvirt lab: `docs/LAB-SETUP.md`. What isolates it: `docs/LAB-ISOLATION.md`.
- What a sample can see of the lab: `docs/LAB-FINGERPRINTS.md`.
