# -*- coding: utf-8 -*-
"""The repository is public: no tracked file names a real person's home folder. A path under
/home, /Users or C:\\Users may only use one of the neutral names below."""
import os
import re
import subprocess

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# placeholders and made-up users; `kali` is the distribution's default account
NEUTRAL = {"analyst", "dev", "kali", "lab", "o'neil", "o''neil", "public", "shared", "t", "test", "u", "user",
           "x", "you"}
# /home/<n>, /Users/<n>, and C:\Users\<n> with any number of (escaped) backslashes.
# `<you>`, `$USER`, `{user}` and `*` do not start like a name, so they never match.
_HOME = re.compile(r"(?:/home/|/Users/|\bUsers\\+)([A-Za-z0-9_][A-Za-z0-9._'-]*)", re.I)


def personal(text):
    """The names in `text` that are used as a home folder and are not neutral."""
    names = (m.group(1).rstrip(".'-") for m in _HOME.finditer(text))
    return [n for n in names if n.lower() not in NEUTRAL]


def test_no_personal_paths_in_tracked_files():
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    found = []
    for rel in out.stdout.decode("utf-8").split("\0"):
        path = os.path.join(REPO, rel)
        if not rel or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            for n, line in enumerate(fh, 1):
                found += [f"{rel}:{n}: {name}" for name in personal(line)]
    assert not found, "home folder of a real person (use a neutral name):\n" + "\n".join(found)


@pytest.mark.parametrize("parts", [
    ("/home/", "jsmith/venv"), ("/Users/", "jsmith/.local"), ("C:\\Users\\", "jsmith\\x"),
    ("C:\\\\Users\\\\", "jsmith"), ("C:/Users/", "jsmith/x"),
])
def test_no_personal_paths_guard_sees_each_form(parts):
    # joined here so that this file does not trip its own scan
    assert personal("".join(parts)) == ["jsmith"]


def test_no_personal_paths_guard_allows_placeholders():
    text = "/home/<you> /Users/<you>/x /home/{user}/v /home/$USER /home/analyst/v C:\\Users\\test."
    assert personal(text) == []
