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


def test_each_system_has_its_own_guide():
    guides = {system: setup_guide.for_phone(system) for system in ("linux", "gleamos", "windows")}
    assert set(setup_guide.GLEAMOS) <= {title for title, *_ in guides["linux"]}
    text = {system: " ".join(step for _t, steps, _a in guide if _t != "Linux and Windows on the same computer"
                             for step in steps) for system, guide in guides.items()}
    assert "systemctl" not in text["windows"] and "sudo" not in text["windows"] and "~/" not in text["windows"]
    assert "Click Share" in text["gleamos"] and "Click Share" not in text["linux"]
    assert not any("Unlock laptop" in words for words in text.values())


def test_every_action_has_a_handler():
    """Each app knows every action of its own side (no dead buttons)."""
    import inspect
    from modules import system
    source = inspect.getsource(system.SettingsPage._guide_action)
    guide = open(os.path.join(os.path.dirname(ASSET), "..", "java", "com", "notifybridge",
                              "GuideActivity.java"), encoding="utf-8").read()
    windows = [(None, None, None, [(label, "phone:" + action) for label, action in actions])
               for _t, _s, actions in setup_guide.for_phone("windows")]
    for _t, _i, _s, actions in setup_guide.SECTIONS + windows:
        for _label, action in actions:
            side, name = action.split(":", 1)
            if side == "pc":
                key = name.split(":", 1)[0] + (":" if name.startswith("page:") else "")
                assert f'"{key}' in source, action
            else:
                assert f'case "{name}"' in guide, action
