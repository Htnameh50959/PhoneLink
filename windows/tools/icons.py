#!/usr/bin/env python3
"""Writes src/PhoneLink/icons.txt from the GNOME symbolic icons the Linux app uses.

    python3 tools/icons.py [/usr/share/icons/Adwaita/symbolic]

One path a line: name <tab> opacity <tab> path data, for a 16x16 picture. The path data is
rewritten with every number apart, because WPF doesn't read SVG's run-together arc flags."""
import os, re, sys, xml.etree.ElementTree as ET

NAMES = """applets-screenshooter audio-input-microphone audio-volume-high audio-volume-low audio-volume-muted audio-x-generic
bluetooth-active bluetooth call-incoming call-missed call-outgoing call-start call-stop camera-photo computer dialog-error
dialog-information dialog-warning document-edit document-open document-send drive-harddisk edit-clear edit-clear-all edit-copy
edit-paste edit-select-all emblem-ok emblem-photos emblem-system folder folder-documents folder-download folder-music folder-new
folder-open folder-pictures folder-videos go-home go-next go-previous go-up help-browser image-x-generic input-keyboard
input-mouse insert-link list-add mail-send mail-unread media-playback-pause media-playback-start media-playback-stop
media-record media-skip-backward media-skip-forward network-offline network-wireless network-wireless-hotspot
network-wireless-offline network-workgroup emblem-synchronizing microphone-disabled preferences-desktop-display object-flip-horizontal dialog-password pan-down phone power-profile-performance preferences-system-notifications
process-stop security-high selection-mode system-lock-screen system-run system-shutdown text-x-generic user-trash
utilities-terminal video-display video-x-generic view-app-grid view-fullscreen view-grid view-list view-more view-refresh
window-close window-new x-office-calendar x-office-document object-rotate-right find-location notifications-disabled""".split()
ROOTS = [*sys.argv[1:], "/usr/share/icons/Adwaita/symbolic", "/usr/share/icons/Adwaita/scalable", "/usr/share/icons/hicolor", "/usr/share/icons/Yaru/scalable"]
ARGS = dict(M=2, L=2, H=1, V=1, C=6, S=4, Q=4, T=2, A=7, Z=0)
NUM = re.compile(r"[\s,]*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
FLAG = re.compile(r"[\s,]*([01])")

def apart(d):
    out, i, cmd = [], 0, None
    while True:
        while i < len(d) and d[i] in " ,\t\r\n": i += 1
        if i >= len(d): return " ".join(out)
        if d[i].isalpha():
            cmd = d[i]; i += 1
            if cmd in "Zz": out.append(cmd); continue
        if cmd is None or cmd in "Zz": raise ValueError("bad path")
        out.append(cmd)
        for k in range(ARGS[cmd.upper()]):
            m = (FLAG if cmd in "Aa" and k in (3, 4) else NUM).match(d, i)
            if not m: raise ValueError(f"bad path at {i}")
            out.append(m[1]); i = m.end()
        cmd = {"M": "L", "m": "l"}.get(cmd, cmd)

def shape(e, tag):
    f = lambda k: float(re.sub("[a-z%]+$", "", e.get(k, "0")))
    if tag == "path": return e.get("d", "")
    if tag == "circle": x, y, r = f("cx"), f("cy"), f("r"); return f"M {x-r} {y} A {r} {r} 0 1 0 {x+r} {y} A {r} {r} 0 1 0 {x-r} {y} Z"
    if tag == "rect":
        x, y, w, h, r = f("x"), f("y"), f("width"), f("height"), f("rx") or f("ry")
        if not r: return f"M {x} {y} h {w} v {h} h {-w} Z"
        return f"M {x+r} {y} h {w-2*r} a {r} {r} 0 0 1 {r} {r} v {h-2*r} a {r} {r} 0 0 1 {-r} {r} h {-(w-2*r)} a {r} {r} 0 0 1 {-r} {-r} v {-(h-2*r)} a {r} {r} 0 0 1 {r} {-r} Z"
    raise ValueError(f"<{tag}> isn't handled")

def read(path):
    out = []
    root = ET.parse(path).getroot()
    if [float(re.sub("px", "", root.get(k, "16"))) for k in ("width", "height")] != [16, 16] and root.get("viewBox") != "0 0 16 16": raise ValueError("not 16x16")
    def walk(e, moves, alpha):
        tag = e.tag.split("}")[-1]
        if tag in ("defs", "metadata", "title", "desc", "clipPath", "mask", "namedview", "filter", "linearGradient"): return
        style = dict(p.split(":", 1) for p in e.get("style", "").split(";") if ":" in p); get = lambda k, d=None: style.get(k, e.get(k, d))
        if get("display") == "none" or get("visibility") == "hidden": return
        if t := e.get("transform"): moves = moves + [t]
        alpha *= float(get("opacity", 1))
        if tag in ("svg", "g"):
            for c in e: walk(c, moves, alpha)
            return
        if get("fill") == "none":
            if get("stroke", "none") == "none": return
            raise ValueError("drawn with a line")
        if moves: raise ValueError("moved with a transform")
        out.append((round(alpha * float(get("fill-opacity", 1)), 2), apart(shape(e, tag))))
    walk(root, [], 1.0)
    return out

lines, bad = [], []
for name in NAMES:
    why = "missing"
    for root in ROOTS:
        hit = next((os.path.join(d, name + "-symbolic.svg") for d, _s, f in os.walk(root) if name + "-symbolic.svg" in f), None)
        if not hit: continue
        try: got = read(hit)
        except ValueError as e: why = f"{hit}: {e}"; continue
        lines += ["\t".join((name, str(a), d)) for a, d in got if d]; why = ""; break
    if why: bad.append(f"{name}: {why}")
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../src/PhoneLink/icons.txt"), "w").write("\n".join(lines) + "\n")
print(len(NAMES) - len(bad), "icons"); print("\n".join(bad))
