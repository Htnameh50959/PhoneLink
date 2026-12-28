"""Virtual-camera helpers for "phone as webcam" (GTK-free, unit-tested).

PhoneLink writes the phone's camera into a v4l2loopback device. Apps open it
directly (V4L2) or through PipeWire, which lists v4l2loopback devices as
cameras, so the GNOME camera portal and Flatpak apps see it as well.
"""

import glob
import os
import subprocess
import time

LABEL = "PhoneLink Camera"
# What the phone is used for. It leaves the other one off, not just unused here.
MODES = (("both", "Camera and microphone"), ("camera", "Camera only"), ("mic", "Microphone only"))
CONFIG_KEYS = ("mode", "facing", "width", "height", "fps")      # camera settings the phone gets


def mode(settings):
    """The chosen mode; settings from before there was a choice mean both."""
    value = (settings or {}).get("mode")
    return value if value in [name for name, _label in MODES] else "both"


def mode_index(value):
    return [name for name, _label in MODES].index(value)


def uses_camera(value):
    return value != "mic"


def uses_mic(value):
    return value != "camera"


def loopback_devices(sysfs="/sys/class/video4linux"):
    """[(device path, name)] for every v4l2loopback device, PhoneLink's first."""
    found = []
    for entry in sorted(glob.glob(os.path.join(sysfs, "video*"))):
        try:
            with open(os.path.join(entry, "name"), encoding="utf-8") as handle:
                name = handle.read().strip()
        except OSError:
            continue
        driver = ""
        try:
            driver = os.path.basename(os.path.realpath(os.path.join(entry, "device", "driver")))
        except OSError:
            pass
        if (LABEL in name or "loopback" in name.lower() or name.startswith("Dummy video device")
                or "v4l2loopback" in driver):
            found.append(("/dev/" + os.path.basename(entry), name))
    found.sort(key=lambda item: LABEL not in item[1])
    return found


def loopback_device(sysfs="/sys/class/video4linux"):
    devices = loopback_devices(sysfs)
    return devices[0][0] if devices else None


def set_up():
    """Create the "PhoneLink Camera" device, now and at every start. Asks for the password in a
    dialog (pkexec), so call it off the main thread. Returns an error message, or None."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "install-webcam.sh")
    try:
        result = subprocess.run(["pkexec", "bash", script], capture_output=True, text=True,
                                timeout=600, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return f"Virtual camera: {error}"
    if result.returncode in (126, 127):
        return "Virtual camera: cancelled"
    if result.returncode:
        reason = (result.stderr or result.stdout).strip().splitlines()
        return f"Virtual camera failed: {reason[-1] if reason else result.returncode}"
    for _ in range(30):         # the device and our access to it follow a moment later
        device = loopback_device()
        if device and os.access(device, os.W_OK):
            return None
        time.sleep(0.1)
    return "The virtual camera isn't there yet. Restart the computer once."


def sink(device, width, height):
    """The GStreamer branch into the virtual camera. Always the same size, with bars at the
    sides when the phone is upright: an app in a call can't follow a change of size."""
    return (f"t. ! queue leaky=downstream max-size-buffers=2 ! videoconvert ! videoscale add-borders=true "
            f"! video/x-raw,format=YUY2,width={width},height={height},pixel-aspect-ratio=1/1 "
            f"! v4l2sink device={device} sync=false ")


def module_available():
    try:
        return subprocess.run(["modinfo", "v4l2loopback"], capture_output=True,
                              timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def flip_methods(rotate, mirror):
    """GStreamer videoflip ``method`` values for a rotation (degrees) and mirroring."""
    rotation = {0: "none", 90: "clockwise", 180: "rotate-180", 270: "counterclockwise"}.get(
        int(rotate) % 360, "none")
    return rotation, "horizontal-flip" if mirror else "none"


def output_size(width, height, rotate):
    """Frame size after rotation."""
    return (height, width) if int(rotate) % 180 == 90 else (width, height)
