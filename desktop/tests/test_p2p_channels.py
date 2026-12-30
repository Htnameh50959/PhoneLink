import types

import p2p_helper as p2p


def test_channels_that_may_not_start_a_network_are_left_out(monkeypatch):
    text = """\t\t\t* 2437.0 MHz [6] (22.0 dBm)
\t\t\t* 2484.0 MHz [14] (disabled)
\t\t\t* 5180.0 MHz [36] (22.0 dBm) (no IR)
\t\t\t* 5260 MHz [52] (22.0 dBm) (radar detection)
\t\t\t* 5745 MHz [149] (22.0 dBm)
"""
    monkeypatch.setattr(p2p, "run", lambda *a, **k: types.SimpleNamespace(stdout=text))
    assert p2p.usable_channels() == {2437, 5745}


def test_5_ghz_first_where_allowed():
    both = {2412, 2437, 2462, 5180, 5745}
    assert p2p.group_freqs(5180, both) == [5180, 5745, 2437, 2412, 2462]
    assert p2p.group_freqs(5220, both | {5220})[0] == 5220       # the card is on that channel already
    assert p2p.group_freqs(2412, both) == [5180, 5745, 2412, 2437, 2462]
    assert p2p.group_freqs(None, both)[0] == 5180


def test_2_4_ghz_where_5_isnt_allowed():
    two = {2412, 2437, 2462}
    assert p2p.group_freqs(None, two) == [2437, 2412, 2462]
    assert p2p.group_freqs(5180, two) == [2437, 2412, 2462, 5180]
