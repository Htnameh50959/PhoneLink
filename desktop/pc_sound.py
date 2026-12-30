"""This computer's sound on the phone: GET /sound sends what the speakers play, until the phone
hangs up (GTK-free). 16-bit stereo at 48 kHz: a quarter of the smallest screen picture, so it
isn't packed. Only over Wi-Fi; the phone's side is SoundService.java."""
import shutil
import socket
import subprocess
import time

try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
except (ValueError, ImportError):
    Gst = None

RATE, CHANNELS = 48000, 2
SILENCE = bytes(RATE * CHANNELS * 2 // 50)      # 20 ms
FOLLOW_S = 2.0      # how often to look whether the sound now plays on another output


def default_sink():
    """The output's name, or None when that can't be asked here."""
    if not shutil.which("pactl"):
        return None
    try:
        return subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True,
                              timeout=3, check=False).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def available():
    return Gst is not None and Gst.ElementFactory.find("pulsesrc") is not None


def why_not(policy, ip):
    """(HTTP status, reason) when the phone may not or can't listen, else None."""
    if policy.get("privacy"):
        return 403, ("Privacy mode is on: the computer's sound isn't shared. "
                     "Turn it off in PhoneLink → Remote PC on the computer.")
    if not policy.get("media"):
        return 403, "Media is turned off on the computer (PhoneLink → Remote PC)"
    if ip.startswith("127."):       # the internet relay reaches us from this computer itself
        return 503, "The computer's sound needs the same Wi-Fi. It doesn't go over the internet."
    if not available():
        return 503, "The computer can't record its sound: gstreamer1.0-plugins-good is missing"
    return None


class Capture:
    """What the speakers play, as raw samples."""

    def __init__(self, sink=None):
        device = f"{sink}.monitor" if sink else "@DEFAULT_MONITOR@"
        self.pipe = Gst.parse_launch(
            "pulsesrc name=src client-name=PhoneLink buffer-time=80000 latency-time=10000 "
            f"! audioconvert ! audioresample ! audio/x-raw,format=S16LE,rate={RATE},channels={CHANNELS},layout=interleaved "
            "! appsink name=out max-buffers=12 drop=true sync=false")
        self.pipe.get_by_name("src").set_property("device", device)
        self.out = self.pipe.get_by_name("out")
        if self.pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.close()
            raise RuntimeError("The computer's sound system didn't answer")

    def read(self):
        """The next few milliseconds, b"" when nothing came, or RuntimeError when it broke."""
        sample = self.out.emit("try-pull-sample", Gst.SECOND // 5)
        if sample:
            buffer = sample.get_buffer()
            return buffer.extract_dup(0, buffer.get_size())
        message = self.pipe.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
        if message:
            raise RuntimeError(message.parse_error()[0].message if message.type == Gst.MessageType.ERROR
                               else "The sound output went away")
        return b""

    def close(self):
        self.pipe.set_state(Gst.State.NULL)


def stream(h, still, touch, log, ip):
    """Answer the request ``h`` with sound for as long as still() says so. RuntimeError before
    the first byte: nothing has been answered yet."""
    sink = default_sink()
    capture = Capture(sink)
    sent = 0
    try:
        first = capture.read()
        h.close_connection = True
        h.send_response(200)
        h.send_header("Content-Type", "application/x-notifybridge-pcm")
        h.send_header("Cache-Control", "no-store")
        h.send_header("X-Sound-Rate", str(RATE))
        h.end_headers()
        h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # A sixth of a second: on a slow network rather a gap than sound that stays late.
        h.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32 * 1024)
        log(f"Sound: {ip} is listening")
        data, looked, touched = first, time.monotonic(), 0.0
        while still():
            h.wfile.write(data or SILENCE)
            sent += len(data)
            now = time.monotonic()
            if now - touched > 10:
                touch()             # keeps Wi-Fi Direct up
                touched = now
            if sink and now - looked > FOLLOW_S:
                looked = now
                if default_sink() not in (sink, None):
                    log("Sound: it plays on another output now")
                    break           # the phone asks again at once
            data = capture.read()
    except OSError:
        pass                        # the phone left
    except RuntimeError as error:
        if not sent:
            raise
        log(f"Sound: {error}")
    finally:
        capture.close()
        if sent:
            log(f"Sound: {ip} stopped listening ({sent / 1e6:.1f} MB)")
