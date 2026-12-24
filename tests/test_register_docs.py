# -*- coding: utf-8 -*-
"""The documented Claude Code registration names things the package really has."""
import io
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
CMD = re.compile(r"^claude mcp add --scope user labhand -e (\w+)=<checkout>/\.env -- <python env>/bin/([\w-]+)$",
                 re.M)


def _read(*parts):
    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("doc", ["README.md", os.path.join("docs", "LAB-SETUP.md")])
def test_register_docs_command(doc):
    found = CMD.findall(_read(doc))
    assert len(found) == 1, f"{doc}: expected the registration command once"
    var, prog = found[0]
    scripts = _read("pyproject.toml").split("[project.scripts]")[1].split("\n[")[0]
    assert re.search(rf'^{re.escape(prog)} = "labhand\.mcp_server:main"$', scripts, re.M), prog
    # labhand/hosts.py is where the .env path is read
    assert f'env_path("{var}"' in _read("labhand", "hosts.py"), var
