import os

import setup_guide

ASSET = os.path.join(os.path.dirname(__file__), "..", "..", "android", "app", "src", "main",
                     "assets", "setup_guide.json")


def test_phone_copy_matches():
    """Regenerate with: python3 desktop/setup_guide.py > android/app/src/main/assets/setup_guide.json"""
    with open(ASSET, encoding="utf-8") as f:
        assert f.read() == setup_guide.as_json()


def test_sections_are_complete():
    assert len(setup_guide.SECTIONS) >= 8
    for title, icon, steps, actions in setup_guide.SECTIONS:
        assert title and icon.endswith("-symbolic") and steps
        for label, action in actions:
            assert label and action.split(":", 1)[0] in ("phone", "pc")


def test_every_action_has_a_handler():
    """Each app knows every action of its own side (no dead buttons)."""
    import inspect
    from modules import system
    source = inspect.getsource(system.SettingsPage._guide_action)
    guide = open(os.path.join(os.path.dirname(ASSET), "..", "java", "com", "notifybridge",
                              "GuideActivity.java"), encoding="utf-8").read()
    for _t, _i, _s, actions in setup_guide.SECTIONS:
        for _label, action in actions:
            side, name = action.split(":", 1)
            if side == "pc":
                key = name.split(":", 1)[0] + (":" if name.startswith("page:") else "")
                assert f'"{key}' in source, action
            else:
                assert f'case "{name}"' in guide, action
