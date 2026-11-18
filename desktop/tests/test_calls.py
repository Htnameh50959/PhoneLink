import threading

from calls import Calls


class Remote:
    def pause_media(self):
        return []

    def resume_media(self, _players):
        pass


class Signal:
    def __init__(self, notification_id, action):
        self.notification_id = notification_id
        self.action = action

    def unpack(self):
        return self.notification_id, self.action


def make_calls():
    calls = Calls.__new__(Calls)
    calls.log = lambda _message: None
    calls.send = lambda *_args: True
    calls.remote = Remote()
    calls.lock = threading.Lock()
    calls.calls = {}
    calls.paused = []
    notifications = []

    def notify(_replaces, *_args):
        notification_id = len(notifications) + 1
        notifications.append(notification_id)
        return notification_id

    calls._notify = notify
    calls._close = lambda _notification_id: None
    return calls, notifications


def test_same_call_key_on_multiple_phones_is_independent():
    calls, _notifications = make_calls()

    calls.on_call({"key": "incoming", "state": "ringing"}, "phone-a")
    calls.on_call({"key": "incoming", "state": "ringing"}, "phone-b")

    assert set(calls.calls) == {("phone-a", "incoming"), ("phone-b", "incoming")}

    calls.end_phone("phone-a")

    assert set(calls.calls) == {("phone-b", "incoming")}


def test_call_action_is_sent_to_the_phone_that_started_it():
    calls, notifications = make_calls()
    sent = []
    calls.send = lambda message, phone: sent.append((message, phone)) or True
    calls.on_call({"key": "incoming", "state": "ringing"}, "phone-a")
    calls.on_call({"key": "incoming", "state": "ringing"}, "phone-b")

    calls._on_action(None, None, None, None, None, Signal(notifications[1], "answer"))

    assert sent == [
        ({"type": "call_action", "key": "incoming", "action": "answer"}, "phone-b")
    ]
