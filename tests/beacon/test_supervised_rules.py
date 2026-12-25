"""setup-project writes the ledger's rules and the stand-alone ones; with --supervised only the ledger's.
Teardown gives CLAUDE.md back byte for byte for both forms and for the block written before the split
(fixtures/worker_rules_before_split.md, that version's WORKER.md)."""
import os
import sys

import pytest

from beacon import cli, project
from beacon.project import MARK_BEGIN, MARK_END, setup_project, teardown_project

HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER, ALONE = "# Beacon worker rules", "## Working without a supervisor's own rules"
ORIGINALS = {"none": None, "empty": b"", "no_newline": b"# P\n\ntext", "one_newline": b"# P\n\ntext\n",
             "blank_line": b"# P\n\ntext\n\n", "crlf": b"# P\r\n\r\ntext\r\n"}


def _file(name):
    with open(os.path.join(project.REPO, "beacon", name), encoding="utf-8") as fh:
        return fh.read().strip()


def _before_split():
    with open(os.path.join(HERE, "fixtures", "worker_rules_before_split.md"), encoding="utf-8") as fh:
        return fh.read()


def _setup(proj, form, monkeypatch):
    with monkeypatch.context() as m:
        if form == "before_split":
            m.setattr(project, "worker_rules", lambda supervised=False: _before_split())
        return setup_project(str(proj), sys.executable, sys.executable, supervised=form == "supervised")


def _block(proj):
    text = (proj / "CLAUDE.md").read_text(encoding="utf-8")
    assert text.count(MARK_BEGIN) == text.count(MARK_END) == 1
    return text.split(MARK_BEGIN, 1)[1].split(MARK_END, 1)[0].strip()


def _proj(tmp_path, original=b"# P\n"):
    proj = tmp_path / "proj"
    proj.mkdir()
    if original is not None:
        (proj / "CLAUDE.md").write_bytes(original)
    return proj


def test_supervised_rules_default_writes_both_files(tmp_path, monkeypatch):
    proj = _proj(tmp_path)
    _setup(proj, "default", monkeypatch)
    assert _block(proj) == _file("WORKER.md") + "\n\n" + _file("WORKER_ALONE.md")


def test_supervised_rules_option_writes_only_the_ledger_rules(tmp_path, monkeypatch):
    proj = _proj(tmp_path)
    _setup(proj, "supervised", monkeypatch)
    assert _block(proj) == _file("WORKER.md")


@pytest.mark.parametrize("flags,alone", [([], True), (["--supervised"], False)])
def test_supervised_rules_command_line(tmp_path, flags, alone):
    proj = _proj(tmp_path)
    assert cli.main(["setup-project", str(proj)] + flags) == 0
    block = _block(proj)
    assert block.startswith(LEDGER) and (ALONE in block) is alone


@pytest.mark.parametrize("case", sorted(ORIGINALS))
@pytest.mark.parametrize("form", ["before_split", "default", "supervised"])
def test_supervised_rules_teardown_restores_the_bytes(tmp_path, monkeypatch, form, case):
    proj = _proj(tmp_path, ORIGINALS[case])
    _setup(proj, form, monkeypatch)
    assert MARK_BEGIN in (proj / "CLAUDE.md").read_text(encoding="utf-8")
    teardown_project(str(proj))
    if ORIGINALS[case] is None:
        assert not (proj / "CLAUDE.md").exists()
    else:
        assert (proj / "CLAUDE.md").read_bytes() == ORIGINALS[case]
    assert not list(proj.glob("CLAUDE.md.*"))


@pytest.mark.parametrize("forms", [("before_split", "supervised"), ("before_split", "default"),
                                   ("default", "supervised"), ("supervised", "default")])
def test_supervised_rules_rerun_switches_the_form_and_teardown_restores(tmp_path, monkeypatch, forms):
    proj = _proj(tmp_path)
    for form in forms:
        assert _setup(proj, form, monkeypatch)
    assert (ALONE in _block(proj)) is (forms[-1] == "default")
    teardown_project(str(proj))
    assert (proj / "CLAUDE.md").read_bytes() == b"# P\n"
