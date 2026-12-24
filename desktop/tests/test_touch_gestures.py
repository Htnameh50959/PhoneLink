"""The phone's touchpad gestures (TouchGestures.java), with made-up finger traces."""
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
SOURCE = HERE.parents[1] / "android/app/src/main/java/com/notifybridge/TouchGestures.java"
IDS = ([f"S{n:02}" for n in range(1, 12)] + [f"E{n:02}" for n in range(1, 16)] + [f"T{n:02}" for n in range(1, 11)]
       + [f"G{n}" for n in range(12, 23)] + ["P07", "P09", "A08", "A09", "A10", "A11", "A12", "steps"])
PHONE = (62, 95, 6, 6)       # the pad on a phone, in mm, with its edge strips
STEP = 0.008

pytestmark = pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")


@pytest.fixture(scope="module")
def play(tmp_path_factory):
    classes = tmp_path_factory.mktemp("classes")
    subprocess.run(["javac", "-d", classes, SOURCE, HERE / "TouchGesturesDriver.java"], check=True)

    def run(*fingers, size=PHONE, ids=IDS, keys="", pointer=False):
        """Each finger: [(time, x, y), …], down from its first point to its last."""
        lines = [f"new {' '.join(map(str, size))} {','.join(ids)}", f"keys -{keys}"]
        end, t, before = max(f[-1][0] for f in fingers), 0.0, None
        while t <= end + 2 * STEP:
            now = []
            for n, f in enumerate(fingers):
                for (t0, x0, y0), (t1, x1, y1) in zip(f, f[1:]):
                    if t0 <= t <= t1:
                        k = (t - t0) / (t1 - t0) if t1 > t0 else 1
                        now.append(f"{n} {x0 + k * (x1 - x0)} {y0 + k * (y1 - y0)}")
                        break
            lines.append(f"f {t} {' '.join(now)}" if now != before else f"t {t}")
            before = now
            t += STEP
        out = subprocess.run(["java", "-cp", classes, "com.notifybridge.TouchGesturesDriver"], check=True,
                             input="\n".join([*lines, "end"]), capture_output=True, text=True).stdout.split()
        if pointer:
            return "pointer" in out
        return [g.split(":")[0] if g[0] in "TE" else g for g in out if g != "pointer"]
    return run


def line(x0, y0, x1, y1, took, start=0.0, rest=0.0):
    points = [(start, x0, y0), (start + took, x1, y1)]
    return points + ([(start + took + rest, x1, y1)] if rest else [])


def fingers(n, dx, dy, took=.25, wait=0.0, scale=1.0):
    out = []
    for i in range(n):
        x, y = 12 + 11 * i, 45 + (8 if i % 2 else 0)
        end = (31 + (x - 31) * scale + dx, 49 + (y - 49) * scale + dy)
        out.append(([(0, x, y)] if wait else []) + [(wait, x, y), (wait + took, *end)])
    return out


def test_slides_and_edge_swipes(play):
    assert set(play(line(59, 70, 59, 30, .5))) == {"S01"}
    assert set(play(line(3, 30, 3, 70, .5))) == {"S04"}
    assert set(play(line(12, 3, 50, 3, .5))) == {"S05"}
    assert play(line(10, 92, 50, 92, .3)) == ["S07"]
    assert play(line(5, 45, 40, 47, .2)) == ["E01"]         # anywhere in the strip will do
    assert play(line(57, 45, 25, 45, .2)) == ["E03"]
    assert play(line(30, 4, 31, 40, .2)) == ["E05"]
    assert play(line(3, 45, 60, 46, .3)) == ["E15"]


def test_taps_and_holds_at_the_edges(play):
    assert play([(0, 4, 4), (.1, 4, 4)]) == ["T01"]
    assert play([(0, 58, 91), (.1, 58, 91)]) == ["T04"]
    assert play([(0, 4, 4), (.1, 4, 4)], keys="c") == ["T05"]
    assert play([(0, 58, 4), (.1, 58, 4)], keys="s") == ["T09"]
    assert play([(0, 31, 92), (.1, 31, 92)]) == ["S10"]
    assert play([(0, 3, 45), (1.2, 3, 45)]) == ["E09"]
    assert play([(0, 3, 30), (1, 3, 30)], [(.02, 3, 60), (1, 3, 60)]) == ["A09"]


def test_three_and_four_fingers(play):
    for n, first in ((3, 12), (4, 19)):
        for way, (dx, dy) in enumerate(((0, -20), (0, 20), (-10, 0), (10, 0))):
            assert play(*fingers(n, dx, dy)) == [f"G{first + way}"]
    assert play(*fingers(4, 0, 0, scale=.5)) == ["G17"]
    assert play(*fingers(4, 0, 0, scale=1.6)) == ["G18"]
    assert play(*fingers(4, 30, 0)) == ["G22", "G22"]       # keeps going
    without = [i for i in IDS if i != "steps"]
    assert play(*fingers(4, 30, 0), ids=without) == ["G22"]
    assert play(*fingers(5, 0, 0, scale=.5)) == ["A12"]
    assert play(*fingers(3, 0, 3)) == []


def test_multi_finger_taps_holds_and_drag(play):
    assert play(*fingers(3, 0, 0, took=.12)) == ["P07"]
    assert play(*fingers(4, 0, 0, took=.12)) == ["A11"]
    assert play(*fingers(3, 0, 0, took=.9)) == ["A10"]
    assert play(*fingers(3, 15, 5, wait=.5)) == ["G16:begin", "G16:end"]


def test_fingers_landing_and_lifting_one_by_one(play):
    a, b, c = fingers(3, 0, -20)
    late = [[(t + d, x, y) for t, x, y in f] for f, d in ((a, 0), (b, .03), (c, .05))]
    assert play(*late) == ["G12"]


def test_pointing_still_works(play):
    middle = line(20, 40, 45, 60, .3)
    assert play(middle) == [] and play(middle, pointer=True)
    slow = line(4, 45, 40, 60, 1.5)                         # starts in a strip, turns into pointing
    assert play(slow) == [] and play(slow, pointer=True)
    assert not play(line(59, 70, 59, 30, .5), pointer=True)  # a volume slide leaves the pointer alone


def test_nothing_set_leaves_everything_to_the_pointer(play):
    assert play(line(59, 70, 59, 30, .5), ids=["G12"]) == []
    assert play(line(59, 70, 59, 30, .5), ids=["G12"], pointer=True)
    assert play([(0, 4, 4), (.1, 4, 4)], ids=["G12"]) == []
