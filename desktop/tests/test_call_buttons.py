"""The call buttons, in the call window and on the Calls page."""
from types import SimpleNamespace

import pytest

import call_window
from modules import phone_calls

WINDOW = call_window.CallWindow
PAGE = next(c for c in vars(phone_calls).values() if isinstance(c, type) and "_act" in vars(c))


@pytest.fixture(params=[WINDOW, PAGE], ids=["window", "page"])
def buttons(request, monkeypatch):
    clock = SimpleNamespace(now=100.0)
    sent = []
    replies = {"ok": True}
    monkeypatch.setattr(call_window.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(call_window.hub, "control", lambda req, **_k: sent.append(req["action"]) or dict(replies))
    ui = SimpleNamespace(call={"key": "tel", "state": "ringing", "phone": "id"}, presses=call_window.Presses(),
                         _say=lambda _t: None, toast=lambda _t: None, _poll=lambda: None, refresh=lambda: None)
    return SimpleNamespace(press=lambda action: request.param._act(ui, action), sent=sent, clock=clock,
                           replies=replies)


def test_double_click_sends_once(buttons):
    buttons.press("answer")
    buttons.press("answer")
    assert buttons.sent == ["answer"]


def test_decline_works_after_answer(buttons):
    buttons.press("answer")
    buttons.press("decline")
    assert buttons.sent == ["answer", "decline"]


def test_answer_can_be_pressed_again_if_nothing_happened(buttons):
    buttons.press("answer")
    buttons.clock.now += 4
    buttons.press("answer")
    assert buttons.sent == ["answer", "answer"]


def test_failed_press_can_be_repeated_at_once(buttons):
    buttons.replies["ok"] = False
    buttons.press("answer")
    buttons.press("answer")
    assert buttons.sent == ["answer", "answer"]
