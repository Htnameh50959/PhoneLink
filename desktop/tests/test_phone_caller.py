"""The computer calls phones that aren't here (phone_caller.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import phone_caller as pc  # noqa: E402

A, B = "AA:AA:AA:AA:AA:AA", "BB:BB:BB:BB:BB:BB"


def make(answers=(), comes=()):
    here, calls = set(), []

    def ring(address, wanted):
        calls.append(address)
        assert wanted()
        if address in comes:
            here.add(address)
        return address in answers or address in comes
    return pc.PhoneCaller(lambda: [A, B.lower()], lambda: list(here), lambda _t: None, ring), here, calls


def test_only_absent_phones_are_called():
    caller, here, calls = make()
    here.add(A.lower())
    caller.tick(0)
    assert calls == [B]


def test_often_at_first_then_seldom():
    caller, _here, calls = make()
    caller.hurry(0)
    for now in range(0, 1200, 2):
        caller.tick(now)
    first = calls.count(A)
    assert 14 <= first <= 20
    caller.hurry(1200)
    caller.tick(1200)
    assert calls.count(A) == first + 1       # at once after waking up


def test_a_phone_that_doesnt_come_is_left_alone():
    caller, _here, calls = make(answers=[A])
    caller.hurry(0)
    for now in range(0, 590, 2):
        caller.tick(now)
    assert calls.count(A) == 1


def test_a_phone_that_left_may_come_back_by_itself_first():
    caller, here, calls = make(comes=[A])
    caller.tick(0)
    caller.tick(2)
    assert calls.count(A) == 1
    here.clear()
    caller.tick(100)
    assert calls.count(A) == 1
    caller.tick(131)
    assert calls.count(A) == 2 and A in here
