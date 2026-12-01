from remote import command_allowed, input_allowed, remote_policy


def test_defaults_allow_everything_but_privacy():
    policy = remote_policy({})
    assert input_allowed(policy, "move") and input_allowed(policy, "text")
    assert command_allowed(policy, "power") and not policy["privacy"]


def test_switches_are_enforced():
    policy = remote_policy({"remote": {"keyboard": False, "power": False, "timeout_s": 5}})
    assert input_allowed(policy, "abs") and not input_allowed(policy, "key")
    assert not command_allowed(policy, "power") and command_allowed(policy, "media")
    assert command_allowed(policy, "status")            # status replies are never blocked
    assert policy["timeout_s"] == 30                     # clamped
