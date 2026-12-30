"""Windows that cannot be read whole, and what tells a password field: beside the tests of the same in test_real_round2.py,
that what is ordinary still works."""
import time
import unicodedata

import pytest
from client import until
from played_window import after_a_move, allowed, combined, looked, secret_names
from real_kit import events
from test_real_round2 import calm, opened, over, page, rig, webkit  # noqa: F401

SECRET = ["PIN", "Your pin:", "Passcode", "Client secret", "Security code", "Access key", "API key", "Token", "OTP", "pin_code",
          "Mã PIN", "Mật khẩu", "Mật mã", "Mã xác nhận", "Mã bảo mật", "ＰＩＮ", "New  Password",
          "API-key", "API_KEY", "Access-Key", "Security_code", "Pincode"]
PLAIN = ["Shipping address", "Pinned notes", "Field", "Secretary", "Opinion", "Tokenizer", "Hotpot", "Mã hàng", "Zip code",
         "Shipping-address", "pinned_notes"]


def test_the_names_of_password_fields(_gi):
    assert secret_names(SECRET + PLAIN) == SECRET
    split = [unicodedata.normalize("NFD", name) for name in SECRET]
    assert secret_names(split) == split


@pytest.mark.parametrize("what, said", [("slow", "False False"), ("failed", "False False"), ("empty", "False False"),
                                        ("whole", "True True")])
def test_what_counts_as_read(_gi, what, said):
    assert looked(what) == said


@pytest.mark.parametrize("what", [["GetChildren"], ["GetState"], ["GetInterfaces"], ["GetRole", "nameless"],
                                  ["GetRole", "field"]], ids="-".join)
def test_a_part_that_does_not_tell_its_children_is_not_read_whole(_gi, what):
    """Nobody knows then what lies in it. The same part that tells all does no harm."""
    assert looked(*what) == "True False"
    assert looked(*what[1:]) == "True True"


@pytest.mark.parametrize("what", ["ctrl+Down", "ctrl+shift+Down", "alt+o", "shift+Return", "click"])
def test_a_modifier_is_not_held_while_a_page_is_read(_gi, what):
    """A key that the user types meanwhile would be taken with it."""
    n = 2 * (what.count("+") + 1 if what != "click" else 2)
    assert combined(what) == (n, 0, 0, "sent")


@pytest.mark.parametrize("what", ["alt+o", "shift+Return", "click"])
def test_a_password_dialog_gets_not_even_the_modifier(_gi, what):
    sent, reads, held, said = combined(what, "secret")
    assert (sent, reads, held) == (0, 0, 0) and "password field" in said, said


def test_the_key_is_not_sent_when_the_focus_moved_after_the_modifier(_gi):
    sent, reads, held, said = combined("ctrl+Down", "moves")
    assert (sent, reads, held) == (2, 0, 0) and "the focus moved" in said, said      # Ctrl down, Ctrl up


@pytest.mark.parametrize("read, role, states, typed, pressed", [
    ("whole", "text box", "editable", True, True), ("whole", "document web", "", True, True),
    ("view", "text box", "editable", True, False), ("view", "document web", "", False, False),
    ("unread", "text box", "editable", False, False)])
def test_what_may_be_done_in_a_window_not_read_whole(_gi, read, role, states, typed, pressed):
    said = allowed(read, role, states)
    assert [s == "allowed" for s in said] == [typed, pressed], said
    if read != "whole":
        assert "10000 parts" in said[1] and "hidden screen helps" in said[1], said


@pytest.mark.parametrize("number, said", [("79", "allowed"), ("40", "it is a password field"),
                                          ("error", "it may be a password field")])
def test_a_field_that_does_not_tell_its_role_number_gets_no_text(_gi, number, said):
    """GTK4 calls its password field a text box; only the number tells."""
    typed = allowed("whole", "text box", "editable", number)[0]
    assert typed == said if said == "allowed" else said in typed, typed


def test_a_page_is_read_again_before_each_key(_gi):
    assert "it is a password field" in after_a_move()


def test_keys_that_go_on_into_a_password_field_of_a_page(rig, tmp_path, webkit):  # noqa: F811
    log, *_ = page(rig, tmp_path, "tab")
    r = calm(rig, "key", "Tab a b")
    time.sleep(0.5)
    assert r["status"] == "refused" and "secret" not in str(events(log, "page")), (r, events(log))


def test_a_short_page_takes_text(rig, tmp_path, webkit):  # noqa: F811
    log, pid, _ = page(rig, tmp_path)
    assert until(lambda: any("focused" in n["states"] for n in rig.real.find("", "Command", str(pid)).get("nodes", [])), 20)
    r = calm(rig, "type", "abc")
    assert r["status"] != "refused" and until(lambda: "text abc" in str(events(log, "page")), 5), (r, events(log))


@pytest.mark.parametrize("what", [["button"], ["button", "name=Shipping address"]], ids=["field", "shipping"])
def test_an_ordinary_dialog_takes_text_and_a_press(rig, tmp_path, what):  # noqa: F811
    log, pid, _ = opened(rig, tmp_path, "Connect to Server", *what)
    assert calm(rig, "type", "abc")["status"] == "confirmed" and events(log, "text")[-1][2] == "abc"
    assert calm(rig, "act", rig.ref("button", "Count", pid))["status"] != "refused"
    assert until(lambda: events(log, "clicked"), 5)


@pytest.mark.parametrize("name", ["PIN", "Favourite colour"])
def test_a_gtk4_password_field_is_told_by_its_role_number(rig, tmp_path, name):  # noqa: F811
    log, pid, _ = opened(rig, tmp_path, "Connect to Server", "password", "button", f"name={name}")
    out = [calm(rig, "type", "1234"), calm(rig, "act", rig.ref("button", "Count", pid))]
    assert all(r["status"] == "refused" for r in out) and not events(log, "text", "clicked"), out
