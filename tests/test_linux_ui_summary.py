# -*- coding: utf-8 -*-
"""linux_ui_tree(summary=True): the opt-in summary view (L6, 2026-11-21). VM-free.

* the pure renderer (_ui_summary) on the fake accessor of test_linux_ui;
* its ids are the same entries as the full tree's, and the per-call driver (run against the
  fake Atspi of test_linux_ui) writes them to ids.json, so linux_ui_click / linux_ui_type
  resolve and verify a summary id exactly like a tree id (and refuse it when it changed);
* the default output is unchanged: golden copies of the pre-summary renderer's and driver's
  output (captured from HEAD 8700014) must still come out byte for byte;
* the tool and the MCP tool pass summary=True through and the MCP tool stays read-only."""
import json
import re

import pytest

from labhand import linux_ui as lu
from test_linux_ui import (DRIVER_TREE, SH, FakeAcc, app_tree, driver, el,  # noqa: F401
                           fake_host)

GOLDEN_RENDER = json.loads('[[{}, "#1 [application] \'mousepad\'\\n  #2 [frame] \'Untitled 1 - Mousepad\' (active)\\n    #3 [menu bar] \'\'\\n      #4 [menu] \'File\' actions=click  [closed menu: 2 items not walked]\\n      #5 [menu] \'Edit\' (selected) actions=click\\n        #6 [menu item] \'Undo\' actions=click\\n    #7 [button] \'Save\' actions=click|press|activate|a4|+2\\n    #8 [button] \'Reload\' (disabled)\\n    #9 [text] \'\' (focused,editable,multi-line) text=\'hello\'\\n    #10 [button] \'\' desc=\'<html>CodeBrowser\' actions=click", {"1": {"path": [0], "role": "application", "name": "mousepad", "showing": false}, "2": {"path": [0, 0], "role": "frame", "name": "Untitled 1 - Mousepad", "showing": true, "pn": 1}, "3": {"path": [0, 0, 0], "role": "menu bar", "name": "", "showing": true, "pn": 6}, "4": {"path": [0, 0, 0, 0], "role": "menu", "name": "File", "showing": true, "pn": 2}, "5": {"path": [0, 0, 0, 1], "role": "menu", "name": "Edit", "showing": true, "pn": 2}, "6": {"path": [0, 0, 0, 1, 0], "role": "menu item", "name": "Undo", "showing": true, "pn": 1}, "7": {"path": [0, 0, 2], "role": "button", "name": "Save", "showing": true, "pn": 6}, "8": {"path": [0, 0, 3], "role": "button", "name": "Reload", "showing": true, "pn": 6}, "9": {"path": [0, 0, 4], "role": "text", "name": "", "showing": true, "pn": 6}, "10": {"path": [0, 0, 5], "role": "button", "name": "", "showing": true, "pn": 6}}, 10], [{"match": "EDIT"}, "#1 [application] \'mousepad\'\\n  #2 [frame] \'Untitled 1 - Mousepad\' (active)\\n    #3 [menu bar] \'\'\\n      #4 [menu] \'Edit\' (selected) actions=click\\n        #5 [menu item] \'Undo\' actions=click", {"1": {"path": [0], "role": "application", "name": "mousepad", "showing": false}, "2": {"path": [0, 0], "role": "frame", "name": "Untitled 1 - Mousepad", "showing": true, "pn": 1}, "3": {"path": [0, 0, 0], "role": "menu bar", "name": "", "showing": true, "pn": 6}, "4": {"path": [0, 0, 0, 1], "role": "menu", "name": "Edit", "showing": true, "pn": 2}, "5": {"path": [0, 0, 0, 1, 0], "role": "menu item", "name": "Undo", "showing": true, "pn": 1}}, 5], [{"limit": 3}, "#1 [application] \'mousepad\'\\n  #2 [frame] \'Untitled 1 - Mousepad\' (active)\\n    #3 [menu bar] \'\'\\n[... 7 more lines not shown (limit=3): narrow with match= or raise limit]", {"1": {"path": [0], "role": "application", "name": "mousepad", "showing": false}, "2": {"path": [0, 0], "role": "frame", "name": "Untitled 1 - Mousepad", "showing": true, "pn": 1}, "3": {"path": [0, 0, 0], "role": "menu bar", "name": "", "showing": true, "pn": 6}}, 10], [{"match": "menu bar"}, "#1 [application] \'mousepad\'\\n  #2 [frame] \'Untitled 1 - Mousepad\' (active)\\n    #3 [menu bar] \'\'\\n      #4 [menu] \'File\' actions=click  [closed menu: 2 items not walked]\\n      #5 [menu] \'Edit\' (selected) actions=click\\n        #6 [menu item] \'Undo\' actions=click", {"1": {"path": [0], "role": "application", "name": "mousepad", "showing": false}, "2": {"path": [0, 0], "role": "frame", "name": "Untitled 1 - Mousepad", "showing": true, "pn": 1}, "3": {"path": [0, 0, 0], "role": "menu bar", "name": "", "showing": true, "pn": 6}, "4": {"path": [0, 0, 0, 0], "role": "menu", "name": "File", "showing": true, "pn": 2}, "5": {"path": [0, 0, 0, 1], "role": "menu", "name": "Edit", "showing": true, "pn": 2}, "6": {"path": [0, 0, 0, 1, 0], "role": "menu item", "name": "Undo", "showing": true, "pn": 1}}, 6]]')
GOLDEN_DRIVER_OUT = "app: no pid recorded; 1 app(s) on the session bus; 9 elements walked (showing only) in 0.00 s; 9 lines\n#1 [application] 'app'\n  #2 [frame] 'Main'\n    #3 [button] 'OK' actions=press|click\n    #4 [button] 'OK' actions=click\n    #5 [button] 'Apply' actions=jump\n    #6 [text] 'gtk entry' (editable) text='old'\n    #7 [entry] 'firefox entry' (editable) text='initial'\n    #8 [entry] 'chromium entry' (editable) text=''\n    #9 [text] 'no xdo entry'\n__LH_UI_RC=0\n"
GOLDEN_DRIVER_IDS = json.loads('{"ids": {"1": {"path": [0], "role": "application", "name": "app", "showing": false, "desc": "", "ext": [10, 20, 100, 30]}, "2": {"path": [0, 0], "role": "frame", "name": "Main", "showing": true, "pn": 1, "desc": "", "ext": [10, 20, 100, 30]}, "3": {"path": [0, 0, 0], "role": "button", "name": "OK", "showing": true, "pn": 7, "desc": "", "ext": [10, 20, 100, 30]}, "4": {"path": [0, 0, 1], "role": "button", "name": "OK", "showing": true, "pn": 7, "desc": "", "ext": [10, 20, 100, 30]}, "5": {"path": [0, 0, 2], "role": "button", "name": "Apply", "showing": true, "pn": 7, "desc": "", "ext": [10, 20, 100, 30]}, "6": {"path": [0, 0, 3], "role": "text", "name": "gtk entry", "showing": true, "pn": 7, "desc": "", "ext": [10, 20, 100, 30]}, "7": {"path": [0, 0, 4], "role": "entry", "name": "firefox entry", "showing": true, "pn": 7, "desc": "", "ext": [10, 20, 100, 30]}, "8": {"path": [0, 0, 5], "role": "entry", "name": "chromium entry", "showing": true, "pn": 7, "desc": "", "ext": [10, 20, 100, 30]}, "9": {"path": [0, 0, 6], "role": "text", "name": "no xdo entry", "showing": true, "pn": 7, "desc": "", "ext": [10, 20, 100, 30]}}, "next": 10}')


def _nodes(tree=None):
    nodes, _ = lu._ui_collect([tree or app_tree()], FakeAcc())
    return nodes


# ---------------------------------------------------------------- the renderer

def test_linux_ui_summary_lists_windows_roles_and_named_interactive_elements():
    text, ids, kept = lu._ui_summary(_nodes())
    lines = text.splitlines()
    assert lines[0] == ("roles: 3 button, 2 menu, 1 frame, 1 menu bar, 1 menu item, 1 text")
    assert lines[1] == "app 'mousepad'"
    assert lines[2] == ("  #1 [frame] 'Untitled 1 - Mousepad' (active)  -- 8 elements, "
                        "7 interactive, 0 headings")
    assert "    #2 [menu] 'File' actions=click  [closed menu: 2 items not walked]" in lines
    assert "    #5 [button] 'Save' actions=click|press|activate|a4|+2" in lines
    assert "    #7 [text] '' (focused,editable,multi-line) text='hello'" in lines  # editable
    assert "    #8 [button] '' desc='<html>CodeBrowser' actions=click" in lines    # icon-only
    assert not any("menu bar" in ln and "#" in ln for ln in lines)   # no name, not a control
    assert len(ids) == 8 and kept == len(_nodes())


def test_linux_ui_summary_ids_are_the_full_trees_entries():
    nodes = _nodes()
    _, tids, _ = lu._ui_render(nodes)
    _, sids, _ = lu._ui_summary(nodes)
    by_path = {tuple(e["path"]): e for e in tids.values()}
    for e in sids.values():
        assert e == by_path[tuple(e["path"])]          # path, role, name, showing, pn


def test_linux_ui_summary_cap_keeps_controls_before_links_and_counts_the_rest():
    kids = [el("link", "link %d" % i, actions=["jump"]) for i in range(70)]
    kids.insert(50, el("heading", "Results"))
    kids.insert(65, el("entry", "", SH + ["editable"], text=""))
    kids += [el("label", "plain label"), el("push button", "Go", actions=["press"])]
    tree = el("application", "firefox", [], [
        el("frame", "Page - Mozilla Firefox", SH + ["active"], [
            el("document web", "Page", SH, kids)])])
    text, ids, _ = lu._ui_summary(_nodes(tree))
    assert "[heading] 'Results'" in text and "[push button] 'Go'" in text
    assert "[entry] '' (editable)" in text and "[document web] 'Page'" in text
    assert "plain label" not in text                    # a label is neither control nor heading
    assert len(ids) == 1 + lu._UI_SUMMARY_MAX           # the window + the cap
    assert text.splitlines()[-1].startswith(
        "[... 14 more interactive elements / headings not shown (summary cap 60): 14 link")
    assert "-- 75 elements, 73 interactive, 1 headings" in text
    # printed in tree order: the heading (child 50) comes after link 49 and before link 50
    order = [ln.strip() for ln in text.splitlines()]
    i49 = next(i for i, ln in enumerate(order) if ln.endswith("'link 49' actions=jump"))
    assert "[heading] 'Results'" in order[i49 + 1]
    # a smaller limit lowers the cap, a larger one never raises it above _UI_SUMMARY_MAX
    assert len(lu._ui_summary(_nodes(tree), limit=5)[1]) == 6
    assert len(lu._ui_summary(_nodes(tree), limit=5000)[1]) == 1 + lu._UI_SUMMARY_MAX


def test_linux_ui_summary_match_summarises_one_subtree():
    text, ids, kept = lu._ui_summary(_nodes(), match="edit")
    assert "[menu] 'Edit'" in text and "[menu item] 'Undo'" in text
    assert "'Save'" not in text and "'File'" not in text
    assert "#1 [frame]" in text                         # the ancestor window stays for context
    assert kept == len(lu._ui_match_order(_nodes(), "edit"))
    assert lu._ui_summary(_nodes(), match="nothing here")[0] == ""


def test_linux_ui_summary_unreadable_and_empty():
    assert lu._ui_summary([]) == ("", {}, 0)
    nodes, _ = lu._ui_collect([app_tree()], FakeAcc(fail={"Save"}))
    text, ids, _ = lu._ui_summary(nodes)
    assert "'Save'" not in text and "[button] 'Reload'" in text


def test_linux_ui_summary_multiple_windows_group_their_elements():
    tree = el("application", "app", [], [
        el("frame", "Main", SH, [el("push button", "A", actions=["press"])]),
        el("dialog", "Confirm", SH + ["modal"], [el("push button", "B", actions=["press"])])])
    lines = lu._ui_summary(_nodes(tree))[0].splitlines()
    assert lines[2].startswith("  #1 [frame] 'Main'") and "'A'" in lines[3]
    assert lines[4].startswith("  #3 [dialog] 'Confirm' (modal)") and "'B'" in lines[5]


def test_linux_ui_summary_drops_wrapper_items_and_placeholder_text():
    """Firefox (live 2026-11-21): `[list item] 'Donate' > [link] 'Donate'` and
    text='\ufffc\ufffc' on frames / documents were half of the summary's noise."""
    tree = el("application", "firefox", [], [
        el("frame", "W", SH, [
            el("document web", "Doc", SH, [
                el("list item", "Donate", SH, [el("link", "Donate", actions=["jump"])],
                   text="\ufffc"),
                el("list item", "Options Toggle Options", SH, [
                    el("link", "Options", actions=["jump"]),
                    el("push button", "Toggle Options", actions=["press"])]),
                el("list item", "Plain row", SH, actions=["click"]),
                el("list item", "Row", SH, [el("label", "Row")]),
            ], text="\ufffc\ufffc")], text="\ufffc")])
    text, ids, _ = lu._ui_summary(_nodes(tree))
    assert "[list item] 'Donate'" not in text and "[link] 'Donate' actions=jump" in text
    assert "[list item] 'Options Toggle" not in text and "[link] 'Options'" in text
    assert "[list item] 'Plain row' actions=click" in text       # no child: kept
    assert "[list item] 'Row'" in text                           # child is not interactive
    assert "\ufffc" not in text
    assert "#1 [frame] 'W'  -- 9 elements, 6 interactive, 0 headings" in text
    # an editable field keeps its text even when it is only placeholders / empty
    tree2 = el("application", "a", [], [el("frame", "W", SH, [
        el("entry", "E", SH + ["editable"], text="\ufffc")])])
    assert "text='\ufffc'" in lu._ui_summary(_nodes(tree2))[0]


# ---------------------------------------------------------------- default unchanged

def test_linux_ui_summary_default_render_is_unchanged():
    nodes = _nodes()
    for kw, text, ids, kept in GOLDEN_RENDER:
        assert lu._ui_render(nodes, **kw) == (text, ids, kept), kw


def _no_time(s):
    return re.sub(r"in \d+\.\d\d s;", "in T s;", s)


def test_linux_ui_summary_default_driver_output_is_unchanged(driver):
    out, rc, _ = driver({"op": "tree"})
    assert rc == 0 and _no_time(out) == _no_time(GOLDEN_DRIVER_OUT)
    assert json.loads((driver.sess / "ids.json").read_text()) == GOLDEN_DRIVER_IDS


def test_linux_ui_summary_default_args_carry_no_summary_key(fake_host):
    fake_host["replies"].append("ok\n__LH_UI_RC=0\n__LH_RC=0\n")
    lu.linux_ui_tree("mp-1")
    src = fake_host["written"][0][1]
    args = json.loads(__import__("base64").b64decode(
        re.search(r"^_ARGS_B64 = '([^']+)'", src, re.M).group(1)))
    assert "summary" not in args
    fake_host["replies"].append("ok\n__LH_UI_RC=0\n__LH_RC=0\n")
    lu.linux_ui_tree("mp-1", summary=True)
    src = fake_host["written"][1][1]
    args = json.loads(__import__("base64").b64decode(
        re.search(r"^_ARGS_B64 = '([^']+)'", src, re.M).group(1)))
    assert args["summary"] is True
    compile(src, "driver", "exec")


# ---------------------------------------------------------------- ids work like tree ids

def test_linux_ui_summary_driver_ids_click_and_type_like_tree_ids(driver):
    out, rc, _ = driver({"op": "tree", "summary": True})
    assert rc == 0, out
    assert "7 ids in the summary" in out.splitlines()[0]
    assert "  #1 [frame] 'Main'  -- 7 elements, 6 interactive, 0 headings" in out
    ids = json.loads((driver.sess / "ids.json").read_text())
    assert ids["next"] == 8 and "no xdo entry" not in out  # plain text: not a control
    # same stored identity as the full tree's id of that element (path, role, name, desc,
    # parent's child count, extents): the act tools' validity rules apply unchanged
    by_path = {tuple(e["path"]): e for e in GOLDEN_DRIVER_IDS["ids"].values()}
    for e in ids["ids"].values():
        assert e == by_path[tuple(e["path"])]
    n_ok = re.search(r"#(\d+) \[button\] 'OK' actions=press\|click", out).group(1)
    out, rc, log = driver({"op": "click", "target": "#" + n_ok})
    assert rc == 0 and "do_action OK click" in log, out
    summ, rc, _ = driver({"op": "tree", "summary": True})       # a fresh summary, new ids
    n_gtk = re.search(r"#(\d+) \[text\] 'gtk entry'", summ).group(1)
    out, rc, log = driver({"op": "type", "target": "#" + n_gtk, "text": "typed"})
    assert rc == 0 and "set_text_contents typed" in log, out
    # the element at that path changed -> refused like a tree id, nothing clicked
    driver({"op": "tree", "summary": True})
    changed = json.loads(json.dumps(DRIVER_TREE))
    changed[0]["children"][0]["children"][0]["name"] = "Cancel"
    out, rc, log = driver({"op": "click", "target": "#" + n_ok}, tree_data=changed)
    assert rc == 2 and "changed since the last tree" in out and "do_action" not in log


# ---------------------------------------------------------------- MCP

def test_linux_ui_summary_mcp_exposes_it_read_only(monkeypatch):
    pytest.importorskip("mcp")
    import asyncio
    from labhand import mcp_server
    from labhand._result import VMResult
    tools = {t.name: t for t in asyncio.run(mcp_server.mcp.list_tools())}
    t = tools["linux_ui_tree"]
    schema = getattr(t, "inputSchema", None) or getattr(t, "input_schema", None)
    assert "summary" in schema["properties"]
    a = t.annotations
    ro = getattr(a, "readOnlyHint", None)
    ro = getattr(a, "read_only_hint", None) if ro is None else ro
    assert ro is True
    seen = {}
    monkeypatch.setattr(lu, "linux_ui_tree", lambda *a, **k: seen.update(k) or VMResult(True, "t"))
    mcp_server.linux_ui_tree("s-1", summary=True)
    assert seen["summary"] is True
