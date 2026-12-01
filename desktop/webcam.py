"""Virtual-camera helpers for "phone as webcam" (GTK-free, unit-tested).

PhoneLink writes the phone's camera into a v4l2loopback device. Apps open it
directly (V4L2) or through PipeWire, which lists v4l2loopback devices as
cameras, so the GNOME camera portal and Flatpak apps see it as well.
"""

import glob
import os

LABEL = "PhoneLink Camera"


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


def module_available():
    import subprocess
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
