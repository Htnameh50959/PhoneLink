"""The phone's microphone as "PhoneLink Microphone" on this computer (GTK-free).

The sound goes into a silent output (SINK), and SOURCE offers what is played there as a
microphone: browsers hide an output's plain "monitor". Nothing reaches the speakers. The two
exist only while the webcam runs; no driver or password is needed.
"""

import os
import subprocess

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

LABEL = "PhoneLink Microphone"
SINK, SOURCE = "phonelink_mic_in", "phonelink_mic"
OWNER = f"phonelink.owner=pid{os.getpid()}."     # module ids are reused, so they don't tell whose it is


def _pactl(*args):
    try:
        done = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _modules():
    """[(module id, arguments)] of ours, also ones left by a window that was killed."""
    rows = [line.split("\t") for line in (_pactl("list", "short", "modules") or "").splitlines()]
    return [(row[0], row[2]) for row in rows if len(row) > 2 and row[0].isdigit()
            and (f"sink_name={SINK} " in row[2] + " " or f"source_name={SOURCE} " in row[2] + " ")]


def create():
    """Make the microphone. False when the sound system refused."""
    remove()
    default = _pactl("get-default-source")
    made = [_pactl("load-module", "module-null-sink", f"sink_name={SINK}", "rate=48000", "channels=1",
                   "channel_map=mono", f"sink_properties=\"device.description=PhoneLink-Microphone-input {OWNER}\"")]
    if made[0]:
        made.append(_pactl("load-module", "module-remap-source", f"source_name={SOURCE}", f"master={SINK}.monitor",
                       f"source_properties=\"device.description='{LABEL}' {OWNER}\""))
    if not all(made):
        remove()
        return False
    if default and _pactl("get-default-source") != default:
        _pactl("set-default-source", default)       # the user chooses it per app
    return True


def remove(own=False):
    """Take the microphone away: any of ours, or only what this process made."""
    for module, arguments in reversed(_modules()):
        if not own or OWNER in arguments:
            _pactl("unload-module", module)


class Microphone:
    """Plays the phone's samples into the microphone. Started by the first sound."""

    def __init__(self):
        self.muted = False
        self.failed = False
        self.pipe = self.src = None

    def push(self, data):
        if self.pipe is None:
            if self.failed or not self._start():
                self.failed = True
                return
        if self.muted:
            data = bytes(len(data))
        self.src.emit("push-buffer", Gst.Buffer.new_wrapped(data))

    @property
    def on(self):
        return self.pipe is not None

    def _start(self):
        if not create():        # never play on the default output: that is the speakers
            return False
        # Leaky: after a Wi-Fi stall the old sound is dropped instead of staying late for good.
        self.pipe = Gst.parse_launch(
            "appsrc name=src is-live=true do-timestamp=true format=time max-bytes=19200 leaky-type=downstream "
            "caps=audio/x-raw,format=S16LE,rate=48000,channels=1,layout=interleaved "
            "! queue leaky=downstream max-size-time=200000000 max-size-buffers=0 max-size-bytes=0 "
            f"! audioconvert ! audioresample ! pulsesink device={SINK} buffer-time=60000 latency-time=20000")
        self.src = self.pipe.get_by_name("src")
        if self.pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.stop()
            return False
        return True

    def stop(self):
        if self.pipe is not None:
            self.pipe.set_state(Gst.State.NULL)
            self.pipe = self.src = None
        remove(own=True)        # a new window may have made its own already
