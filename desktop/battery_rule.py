"""When a battery is worth a message: once when it gets low, once when it is full.
The same rule as BatteryRule.java and BatteryRule.cs."""
LOW = 20
FULL = 100


class BatteryRule:
    def __init__(self):
        self.said_low = self.said_full = False

    def next(self, percent, charging):
        """"low", "full", or None for nothing new."""
        if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 <= percent <= 100:
            return None
        if charging or percent > LOW + 5:
            self.said_low = False
        if not charging or percent < FULL - 5:
            self.said_full = False
        if not charging and percent <= LOW and not self.said_low:
            self.said_low = True
            return "low"
        if charging and percent >= FULL and not self.said_full:
            self.said_full = True
            return "full"
        return None
