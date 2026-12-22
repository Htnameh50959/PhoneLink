"""How good the computer's screen looks over the internet: as good as the link can carry.

The picture starts modest. While frames leave quickly it climbs a step at a time, up to
the computer's full resolution with sharp text; when they start to hold each other up it
steps down at once, and waits longer each time before it tries a step that failed.

What counts is how long sending a frame takes compared with the time between two frames,
not frames per second: GNOME sends few frames while nothing on the screen moves.
"""

import time
from collections import namedtuple

# width 0: the screen's own. full_colour: 4:4:4, so coloured text and thin lines stay sharp.
Level = namedtuple("Level", "width jpeg full_colour fps")

HD = (Level(960, 45, False, 8), Level(1280, 55, False, 8), Level(1280, 65, False, 12),
      Level(1600, 75, False, 15), Level(0, 82, False, 20), Level(0, 92, True, 24))
FAST = (Level(960, 45, False, 8), Level(960, 55, False, 15), Level(1280, 60, False, 24))
MAX_FPS = 24

CLIMB_S = 3.0          # this long without trouble before the next step up
EASY, HARD = 0.4, 1.5  # sending a frame took this share of the time between two frames
STUCK_S = 1.0          # one frame that took this long is enough to step down
RETRY_S, MAX_RETRY_S = 10.0, 120.0


class ScreenQuality:
    def __init__(self, fast=False, clock=time.monotonic):
        self.levels = FAST if fast else HD
        self.at = 0 if fast else 1
        self.clock = clock
        self.recent = []            # how long the last frames took, on this level
        self.since = clock()        # when this level started, or last had trouble
        self.wait = {}              # level -> (not before, how long to wait next time)

    @property
    def level(self):
        return self.levels[self.at]

    def sent(self, took):
        """A frame took ``took`` seconds to send. True when the level changed."""
        now, gap = self.clock(), 1.0 / self.level.fps
        self.recent = (self.recent + [took])[-3:]
        slow = took > STUCK_S or (len(self.recent) == 3 and sum(self.recent) / 3 > HARD * gap)
        if slow:
            self.since = now
            if self.at == 0:
                return False
            _until, pause = self.wait.get(self.at, (0, RETRY_S))
            self.wait[self.at] = (now + pause, min(pause * 2, MAX_RETRY_S))
            return self._go(self.at - 1, now)
        if took > EASY * gap:
            self.since = now
            return False
        if (now - self.since < CLIMB_S or len(self.recent) < 3 or self.at + 1 >= len(self.levels)
                or now < self.wait.get(self.at + 1, (0, 0))[0]):
            return False
        return self._go(self.at + 1, now)

    def _go(self, level, now):
        self.at, self.recent, self.since = level, [], now
        return True
