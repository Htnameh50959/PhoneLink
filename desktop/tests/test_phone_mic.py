import phone_mic


def _sound_system(monkeypatch, refuse=()):
    """A stand-in for pactl that keeps a list of modules."""
    modules, state = {"7": ("module-other", "sink_name=speakers")}, {"next": 20}

    def pactl(*args):
        if args[0] == "get-default-source":
            return "laptop_mic"
        if args[0] == "list":
            return "\n".join(f"{key}\t{name}\t{arguments}\t" for key, (name, arguments) in modules.items())
        if args[0] == "load-module":
            if args[1] in refuse:
                return None
            state["next"] += 1
            modules[str(state["next"])] = (args[1], " ".join(args[2:]))
            return str(state["next"])
        if args[0] == "unload-module":
            modules.pop(args[1])
            return ""
        raise AssertionError(args)

    monkeypatch.setattr(phone_mic, "_pactl", pactl)
    return modules


def test_made_once_even_after_a_window_was_killed(monkeypatch):
    modules = _sound_system(monkeypatch)
    assert phone_mic.create() and phone_mic.create()
    assert len(modules) == 3
    phone_mic.remove()
    assert list(modules) == ["7"]       # somebody else's stays


def test_no_sound_on_the_speakers_when_refused(monkeypatch):
    modules = _sound_system(monkeypatch, refuse=("module-remap-source",))
    mic = phone_mic.Microphone()
    mic.push(b"\0\0" * 960)
    assert mic.failed and not mic.on
    assert list(modules) == ["7"]


def test_a_window_that_ends_leaves_the_next_ones_microphone(monkeypatch):
    modules = _sound_system(monkeypatch)
    assert phone_mic.create()
    monkeypatch.setattr(phone_mic, "OWNER", "phonelink.owner=pid-another.")
    phone_mic.remove(own=True)
    assert len(modules) == 3
