# -*- coding: utf-8 -*-
"""labhand.macos.utmctl, called through its one seam labhand.utm, with fake utmctl scripts."""
import pytest

from labhand import hosts, utm


@pytest.fixture(autouse=True)
def _direct_utmctl(monkeypatch):
    """These tests run fake utmctl scripts directly; the launchd route has its own tests (test_utm_launchd)."""
    monkeypatch.setenv("LABHAND_UTM_LAUNCHD", "0")


def test_snapshots_refused_with_the_measured_reason_on_old_utm(monkeypatch):
    calls = []

    def old_utmctl(args, timeout=60):
        calls.append(list(args))
        return 0, "4.7.4" if args == ["version"] else "SUBCOMMANDS:\n  version\n  list\n  status\n  start\n  stop\n"
    hosts.reload({"KALI_HOST": "k", "KALI_USER": "u", "KALI_UTM_VM": "Kali Linux"})
    monkeypatch.setattr(utm, "_utmctl", old_utmctl)
    try:
        r = utm.vm_snapshot("create", "kali", name="clean")
    finally:
        hosts.reload()
    assert not r.ok
    assert "needs UTM >= 5.0.6" in r.summary and "macOS 26" in r.summary and "UTM 4.7.4" in r.summary
    assert not any(c[0] == "snapshot" for c in calls)


def test_utmctl_missing(monkeypatch):
    monkeypatch.setattr(utm, "utmctl_path", lambda: None)
    rc, out = utm._utmctl(["list"])
    assert rc is None and "utmctl not found" in out


def test_automation_denial_is_named_not_reported_as_a_missing_vm(tmp_path, monkeypatch):
    """Measured 2026-11-15: without Automation permission utmctl status says only "Virtual machine not
    found"; utmctl list shows OSStatus -1743. labhand now says which it is and how to allow it."""
    fake = tmp_path / "utmctl"
    fake.write_text('#!/bin/sh\ncase "$1" in\n'
                    '  list) echo "Error from event: The operation could not be completed. (OSStatus error -1743)."; '
                    'echo "UUID Status Name"; exit 0;;\n'
                    '  *) echo "Error: Virtual machine not found."; exit 1;;\nesac\n')
    fake.chmod(0o755)
    monkeypatch.setattr(utm, "utmctl_path", lambda: str(fake))
    rc, out = utm._utmctl(["status", "Kali Linux"])
    assert rc == 1 and "Automation" in out and "-1743" in out and "Virtual machine not found" in out
    rc, out = utm._utmctl(["list"])
    assert rc == 1 and out.startswith(utm.AUTOMATION_DENIED)


def test_a_really_missing_vm_is_still_reported_as_missing(tmp_path, monkeypatch):
    fake = tmp_path / "utmctl"
    fake.write_text('#!/bin/sh\ncase "$1" in\n  list) echo "UUID Status Name"; exit 0;;\n'
                    '  *) echo "Error: Virtual machine not found."; exit 1;;\nesac\n')
    fake.chmod(0o755)
    monkeypatch.setattr(utm, "utmctl_path", lambda: str(fake))
    rc, out = utm._utmctl(["status", "Nope"])
    assert rc == 1 and out == "Error: Virtual machine not found."


def test_every_moved_name_is_reachable_and_patched_through_labhand_utm(monkeypatch):
    from labhand.macos import utmctl
    for name in ("UTMCTL_DEFAULT", "SNAPSHOT_NEEDS", "AUTOMATION_DENIED"):
        assert getattr(utm, name) == getattr(utmctl, name)
    monkeypatch.setattr(utm, "utmctl_path", lambda: "/fake/utmctl")
    monkeypatch.setattr(utm, "_run_utmctl", lambda exe, args, timeout: (0, f"{exe} {args[0]}"))
    assert utm._utmctl(["list"]) == utmctl._utmctl(["list"]) == (0, "/fake/utmctl list")
    monkeypatch.undo()
    monkeypatch.setenv("LABHAND_UTM_LAUNCHD", "0")
    monkeypatch.setattr(utm, "_run_direct", lambda exe, args, timeout: (0, "direct"))
    assert utm._run_utmctl("/fake/utmctl", ["list"], 5) == (0, "direct")
    monkeypatch.setattr(utm, "_utmctl", lambda args, timeout=60: (0, "snapshot  manage"))
    assert utm.snapshots_supported() == (True, "")
