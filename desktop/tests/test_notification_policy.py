import datetime

import notification_policy as policy
import pytest


def test_settings_are_saved_and_loaded(tmp_path):
    path = tmp_path / "settings.json"
    settings = dict(policy.DEFAULTS, allowed_apps=["com.example.chat"])

    policy.save_settings(settings, str(path))

    assert policy.load_settings(str(path))["allowed_apps"] == ["com.example.chat"]


def test_lock_on_disconnect_setting_is_updated_and_persisted(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(policy, "SETTINGS_PATH", str(path))

    policy.set_lock_on_disconnect(True)

    assert policy.load_settings(str(path))["lock_on_disconnect"] is True
    policy.set_lock_on_disconnect(False)
    assert policy.load_settings(str(path))["lock_on_disconnect"] is False


def test_lock_on_disconnect_setting_rejects_non_boolean():
    with pytest.raises(ValueError, match="must be a boolean"):
        policy.set_lock_on_disconnect("yes")


def test_app_allowlist_and_keyword_filtering():
    settings = dict(policy.DEFAULTS, allowed_apps=["com.example.chat"],
                    blocked_keywords=["private"])
    note = {"package": "com.example.chat", "title": "Hello", "text": "there"}

    assert policy.should_forward(note, settings)
    assert not policy.should_forward(dict(note, package="com.example.other"), settings)
    assert not policy.should_forward(dict(note, text="PRIVATE message"), settings)


def test_individual_apps_can_be_blocked():
    settings = dict(policy.DEFAULTS, blocked_apps=["com.example.noisy"])

    assert policy.should_forward({"package": "com.example.chat"}, settings)
    assert not policy.should_forward({"package": "com.example.noisy"}, settings)


def test_quiet_hours_support_overnight_ranges():
    settings = dict(policy.DEFAULTS, quiet_start="22:00", quiet_end="07:00")

    assert not policy.should_forward({}, settings, datetime.datetime(2025, 1, 1, 23, 0))
    assert not policy.should_forward({}, settings, datetime.datetime(2025, 1, 2, 6, 59))
    assert policy.should_forward({}, settings, datetime.datetime(2025, 1, 2, 7, 0))


def test_temporary_mute_expires():
    now = datetime.datetime(2025, 1, 1, 12, 0)
    settings = dict(policy.DEFAULTS, mute_until=now.timestamp() + 60)

    assert not policy.should_forward({}, settings, now)
    assert policy.should_forward({}, settings, now + datetime.timedelta(minutes=1))


def test_invalid_quiet_hours_are_ignored():
    settings = dict(policy.DEFAULTS, quiet_start="25:00", quiet_end="07:00")

    assert policy.should_forward({}, settings, datetime.datetime(2025, 1, 1, 23, 0))


def test_caller_id_alert_is_hidden_but_missed_call_shows():
    from notification_policy import DEFAULTS, should_forward
    settings = dict(DEFAULTS)
    ringing = {"package": "com.truecaller", "title": "Call from MoM", "text": "Identified by Truecaller"}
    missed = {"package": "com.truecaller", "title": "Missed call from MoM", "text": "Tap to call back"}
    other = {"package": "com.whatsapp", "title": "Call from MoM", "text": ""}
    assert should_forward(ringing, settings) is False
    assert should_forward(missed, settings) is True
    assert should_forward(other, settings) is True
    settings["hide_caller_id"] = False
    assert should_forward(ringing, settings) is True
