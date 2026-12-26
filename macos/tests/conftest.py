# -*- coding: utf-8 -*-
"""The protection of tests/conftest.py (no real .env, key or VM; this checkout on sys.path), loaded from that file."""
import importlib.util
import pathlib

_SHARED = pathlib.Path(__file__).resolve().parents[2] / "tests" / "conftest.py"
_spec = importlib.util.spec_from_file_location("labhand_tests_conftest", _SHARED)
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))
