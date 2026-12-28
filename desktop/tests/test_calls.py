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
    calls.notification_details = []

    def notify(_replaces, summary, body, actions, urgency, ringing):
        notification_id = len(notifications) + 1
        notifications.append(notification_id)
        calls.notification_details.append((summary, body, actions, urgency, ringing))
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


def test_call_notification_does_not_show_internal_phone_id():
    calls, _notifications = make_calls()
    phone_id = "b3f4a24710669284e578"

    calls.on_call({"key": "active", "state": "active", "app": "Phone"}, phone_id)

    assert calls.notification_details[0][1] == "Phone"
    assert phone_id not in calls.notification_details[0][1]


def test_ringing_call_offers_silence_and_hides_it_once_silenced():
    calls, notifications = make_calls()
    sent = []
    calls.send = lambda message, phone: sent.append((message, phone)) or True
    calls.on_call({"key": "tel", "state": "ringing", "name": "Mom", "can_silence": True,
                   "can_reply": True}, "phone-a")
    assert "silence" in calls.notification_details[-1][2]

    calls._on_action(None, None, None, None, None, Signal(notifications[-1], "silence"))

    assert sent == [({"type": "call_action", "key": "tel", "action": "silence"}, "phone-a")]
    summary, _body, actions, _urgency, ringing = calls.notification_details[-1]
    assert summary == "Mom is calling (silenced)"
    assert "silence" not in actions and "answer" in actions
    assert ringing is False  # no ringtone on the redrawn notification


def test_reply_needs_text_and_carries_it_to_the_phone():
    calls, _notifications = make_calls()
    sent = []
    calls.send = lambda message, phone: sent.append((message, phone)) or True
    calls.on_call({"key": "tel", "state": "ringing", "can_reply": True}, "phone-a")

    try:
        calls.act("phone-a", "tel", "reply", "   ")
        raise AssertionError("an empty reply must be refused")
    except ValueError:
        pass
    calls.act("phone-a", "tel", "reply", "Call you later.")

    assert sent == [({"type": "call_action", "key": "tel", "action": "reply", "text": "Call you later."},
                     "phone-a")]


def test_action_on_a_finished_call_is_refused():
    calls, _notifications = make_calls()
    try:
        calls.act("phone-a", "tel", "answer")
        raise AssertionError("no call, nothing to answer")
    except ValueError:
        pass


def test_dial_keeps_only_dialable_characters():
    calls, _notifications = make_calls()
    sent = []
    calls.send = lambda message, phone: sent.append((message, phone)) or True

    assert calls.dial("+91 98765-43210", "phone-a") == "+919876543210"
    assert sent == [({"type": "call_dial", "number": "+919876543210"}, "phone-a")]
    try:
        calls.dial("abc")
        raise AssertionError("letters aren't a number")
    except ValueError:
        pass


def test_snapshot_hides_notification_ids():
    calls, _notifications = make_calls()
    calls.on_call({"key": "tel", "state": "active", "name": "Mom"}, "phone-a")
    (call,) = calls.snapshot()
    assert "id" not in call and call["name"] == "Mom" and call["state"] == "active"


def test_ringing_opens_the_call_window_once():
    calls, _notifications = make_calls()
    opened = []
    calls.auto_window = True
    calls._window_wanted = lambda: True
    calls.open_window = lambda phone, key: opened.append((phone, key))
    calls.on_call({"key": "tel", "state": "ringing", "name": "Mom"}, "phone-a")
    calls.on_call({"key": "tel", "state": "ringing", "name": "Mom", "detail": "+91"}, "phone-a")
    calls.on_call({"key": "tel", "state": "active", "name": "Mom"}, "phone-a")
    assert opened == [("phone-a", "tel")]


def test_call_made_on_the_phone_opens_the_window_once():
    calls, _notifications = make_calls()
    opened = []
    calls.auto_window = True
    calls._window_wanted = lambda: True
    calls.open_window = lambda phone, key: opened.append((phone, key))
    calls.on_call({"key": "tel", "state": "active"}, "phone-a")
    calls.on_call({"key": "tel", "state": "active", "name": "Mom"}, "phone-a")
    assert opened == [("phone-a", "tel")]


def test_number_dialled_in_the_call_window_opens_no_second_window():
    calls, _notifications = make_calls()
    opened = []
    calls.auto_window = True
    calls._window_wanted = lambda: True
    calls.request_log = lambda *_args: True
    calls.open_window = lambda phone, key: opened.append((phone, key))
    calls.dial("12345", "phone-a", from_window=True)
    calls.on_call({"key": "tel", "state": "active"}, "phone-a")
    assert opened == []
    calls.on_call({"key": "tel", "state": "ended"}, "phone-a")
    calls.on_call({"key": "tel", "state": "active"}, "phone-a")  # the next one is made on the phone
    assert opened == [("phone-a", "tel")]


def test_number_dialled_on_the_calls_page_opens_the_window():
    calls, _notifications = make_calls()
    opened = []
    calls.auto_window = True
    calls._window_wanted = lambda: True
    calls.open_window = lambda phone, key: opened.append((phone, key))
    calls.dial("12345", "phone-a")
    calls.on_call({"key": "tel", "state": "active"}, "phone-a")
    assert opened == [("phone-a", "tel")]


def test_call_log_is_kept_per_phone_and_newest_wins():
    calls, _notifications = make_calls()
    calls.history = {}
    calls.on_log({"calls": [{"name": "Mom", "kind": "missed", "at": 1}]}, "phone-a")
    calls.on_log({"calls": [], "error": "no permission"}, "phone-b")
    assert calls.call_log("phone-a")["calls"][0]["name"] == "Mom"
    assert calls.call_log()["phone"] == "phone-b"
    assert calls.call_log()["error"] == "no permission"


def test_request_log_goes_to_the_phone_over_bluetooth():
    calls, _notifications = make_calls()
    sent = []
    calls.send = lambda message, phone: sent.append((message, phone)) or True
    assert calls.request_log("phone-a")
    assert sent == [({"type": "call_log_request", "limit": 50}, "phone-a")]
