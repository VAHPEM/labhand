# -*- coding: utf-8 -*-
"""The macOS part stays apart: not loaded, not searched, not collected by default, yet complete in a package copy."""
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _python(code, cwd):
    p = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, '.')\n" + code], cwd=cwd,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def test_importing_the_packages_does_not_load_the_macos_part():
    pytest.importorskip("mcp")
    assert _python("import labhand, labhand.utm, labhand.mcp_server, beacon.cli, beacon.mcp_server, beacon.project\n"
                   "print([n for n in sys.modules if 'macos' in n])", ROOT) == "[]"


def test_a_copy_of_the_two_packages_alone_has_the_utm_backend(tmp_path):
    """Running jobs load a copy of labhand/ and beacon/ without the top macos/ folder."""
    for d in ("labhand", "beacon"):
        shutil.copytree(ROOT / d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__"))
    out = _python("from labhand import utm\nutm.utmctl_path = lambda: None\nprint(utm._utmctl(['list'])[1])\n"
                  "print(sys.modules['labhand.macos.utmctl'].__file__)", tmp_path)
    assert "utmctl not found" in out and str(tmp_path) in out


def test_every_package_folder_is_listed_in_pyproject():
    listed = re.search(r"^packages = \[(.*)\]$", (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
    found = {".".join(p.parent.relative_to(ROOT).parts) for d in ("labhand", "beacon")
             for p in (ROOT / d).rglob("__init__.py")}
    assert set(re.findall(r'"([^"]+)"', listed)) == found


def test_pytest_collects_macos_only_when_named():
    def collect(*args):
        return subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *args],
                              cwd=ROOT, capture_output=True, text=True, timeout=300).stdout
    assert "test_install_cua_driver.py::" in collect("macos/tests")
    # `.` rather than no argument: testpaths does not apply, so only norecursedirs keeps macos/ out
    out = collect(".", "--ignore=tests/beacon")
    assert "tests/test_utm.py::" in out and not re.search(r"^macos/", out, re.M)


@pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep is not installed")
def test_a_default_ripgrep_skips_macos_and_a_named_folder_is_searched():
    def files(*args):
        return subprocess.run(["rg", "--files", "--no-messages", *args], cwd=ROOT, capture_output=True, text=True,
                              env={k: v for k, v in os.environ.items() if k != "RIPGREP_CONFIG_PATH"}).stdout.split()
    default = files()
    assert "labhand/utm.py" in default and not [f for f in default if "macos/" in f]
    named = files("macos", "labhand/macos")
    assert "macos/README.md" in named and "labhand/macos/utmctl.py" in named
