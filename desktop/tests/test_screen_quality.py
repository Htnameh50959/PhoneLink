from screen_quality import FAST, HD, ScreenQuality


class Link:
    """Sends frames of each level over a link of ``mbit``, in pretend time."""
    KB = {HD[0]: 55, HD[1]: 96, HD[2]: 115, HD[3]: 182, HD[4]: 330, HD[5]: 600,
          FAST[1]: 65, FAST[2]: 105}

    def __init__(self, mbit, fast=False):
        self.now, self.mbit = 0.0, mbit
        self.quality = ScreenQuality(fast, clock=lambda: self.now)
        self.changes = 0

    def run(self, seconds, every=0.0):
        end = self.now + seconds
        while self.now < end:
            level = self.quality.level
            took = self.KB[level] * 8 / 1000 / self.mbit
            self.now += took
            self.changes += self.quality.sent(took)
            self.now += max(every, 1 / level.fps)
        return self.quality.level


def test_fast_internet_gets_the_best_picture():
    assert Link(200).run(20) == HD[-1]


def test_still_screen_climbs_too():
    assert Link(200).run(30, every=1.0) == HD[-1]


def test_slow_internet_stays_low_and_gives_up_retrying():
    link = Link(1.5)
    link.run(60)
    assert link.quality.at <= 1
    before = link.changes
    link.run(300)
    assert link.changes - before <= 12


def test_steps_down_at_once_when_the_link_slows():
    link = Link(200)
    link.run(20)
    link.mbit = 3
    assert HD.index(link.run(6)) <= 2


def test_fast_has_a_lower_limit():
    assert Link(200, fast=True).run(30) == FAST[-1]
