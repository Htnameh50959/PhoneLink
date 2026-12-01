# Phase 4 — device windows, connection quality, multi-device

This phase also includes a **Phase 2 correction pass**. The Phase 2 report said
the UI had been smoke-tested but never looked at. This time every page was
rendered to PNG in a private headless GNOME Shell, at 1440×900 and at the
1100×700 minimum, in light and dark. That turned up layout defects the smoke
test could not see (§1).

Tested against: the real receiver and a real phone (vivo V2307, Android 15) for
read-only status, plus synthetic streams and fake phone links for the parts that
need the updated receiver or phone app (§6).

---

## 1. Phase 2 defects found by rendering, now fixed

| Defect | Cause | Fix |
|---|---|---|
| Every "icon + text" button showed only its icon ("Ring phone", "Send files", "Show pairing QR code", …) | `Gtk.Button(label=…, icon_name=…)` keeps only the last property set | `theme.button` uses `Adw.ButtonContent` when given both |
| Opening Devices, Mirror or Files made the window 1194 px tall on a 900 px screen | Pages were not scrollable | Each page sits in a vertical `Gtk.ScrolledWindow` |
| At 1100 px wide the window was forced to 1596 px | Devices had three fixed columns (min 1348 px); Gallery and Files printed full paths without ellipsis; the homogeneous `Gtk.Stack` applied the widest page's minimum to every page | `Adw.Breakpoint` below 1360 px moves the Devices side column under the main column; paths ellipsize; the stack is not homogeneous; Home quick actions wrap (`Gtk.FlowBox`) |
| Sidebar grew to 340 px on Home | `hexpand` on the nav buttons propagated to the sidebar | Sidebar `hexpand=False` |
| Home phone illustration stretched to 380 px wide | Same propagation from the drawn screen | Shell `hexpand=False`, centred |
| "Recent activity" was blank with no empty state | The first refresh compared `None == None` and skipped the build | Sentinel initial signature |
| Missing icons (`qrscanner-symbolic`, `usb-symbolic`) rendered as broken images | Not in the installed icon theme | Replaced with installed icons |
| Suggested/destructive buttons used the system accent colour, not the PhoneLink tokens | No override | `button.suggested-action` / `.destructive-action` use the design tokens |
| Lighter strip around pages in dark mode | Default window background showed around the page | `.pl-content` background on the stack |

## 2. Files

### Added

| File | Purpose |
|---|---|
| `desktop/quality.py` | `LinkMonitor` (ping sequence, matching pongs, round trips, losses, last heard) and `score()`. Standard library only. |
| `desktop/mirror_sessions.py` | One mirror session per phone: replacement, stop, stats capture, status snapshot. Standard library only. |
| `desktop/device_window.py` | `DeviceWindow` (independent per-phone window with a compact mode), `send_files_dialog`, formatting helpers. |
| `desktop/tests/test_quality.py` | 8 tests. |
| `desktop/tests/test_mirror_sessions.py` | 4 tests. |
| `docs/phase-4-device-windows.md` | This report. |

### Changed

| File | Change |
|---|---|
| `desktop/remote.py` | Screen tokens remember the phone that sent them; mirror windows are per phone (a second phone no longer kills the first one's window); window input and `remote_status` replies go to the owning phone; `stop_mirror`, `mirror_status`. |
| `desktop/fastlink.py` | A `LinkMonitor` per Bluetooth link, a 10 s ping loop for phones that advertise `ping`, pong handling, per-phone `link` (round trip, jitter, losses, idle, drops in the last hour, quality verdict) and `mirror` in `status`; `phone_screen` honours `phone`; new `stop_mirror` command. |
| `desktop/phone_notify_receiver.py` | Every received line marks the link alive; the bridge gets the reconnect ledger. |
| `desktop/phone_screen.py` | Toolbar: screenshot, record (MP4, no re-encode), freeze picture, live stats overlay, fullscreen. Writes `{"e":"stats"}` every 2 s. Leaves with `os._exit` so a blocked stdin reader no longer aborts with a core dump on close. |
| `desktop/hub.py` | `known_devices` (online phones plus offline trusted phones), local display names (`device-names.json`), `device_key`, link/mirror pass-through. |
| `desktop/modules/collab.py` | Devices page: "Connected" / "Remembered" roster, link quality and round trip, Open window, overflow menu (ring, stop, reconnect, disconnect, rename, remove pairing), send clipboard, responsive layout. Mirror page: one live row per phone with measured stats and Stop / Mirror. |
| `desktop/phone_notify_app.py` | Device-window registry, breakpoint, per-phone `send_files` / `start_mirroring`, "Open device" opens the phone's window, Phase 2 fixes. |
| `desktop/theme.py`, `desktop/modules/files.py`, `desktop/modules/media.py` | Phase 2 fixes above; `set_pill` helper. |
| `android/.../FastLink.java` | Answers `{"type":"ping","seq"}` with `{"type":"pong","seq"}` straight away (never queued). |
| `android/.../BluetoothSender.java` | Advertises the `ping` capability in its hello. |
| `NotifyBridge.apk` | Rebuilt from this tree with the same signing certificate as before, so it installs over the existing app. |

## 3. Connection quality

```
pc → phone  {"type":"ping","seq":N}        every 10 s, only if the hello lists "ping"
phone → pc  {"type":"pong","seq":N}        sent live, never queued behind notifications
```

* Round trip = time from sending ping *N* to receiving pong *N*. A pong with an
  unknown or already-used sequence number is ignored.
* A ping not answered within 6 s counts as lost. Loss is measured over roughly
  the last 12 pings, not the whole session.
* **Score** (0–100) starts at 100. It loses points for median round trip above
  400 ms, jitter above 250 ms, lost pings, more than 45 s without hearing from
  the phone, and drops in the last hour (from `session-history.json`). The
  label bands are Excellent ≥ 85, Good ≥ 65, Fair ≥ 40, Poor below that.
* **Calibration.** The first version penalised anything above 80 ms. On the real
  phone, an idle link in Bluetooth sniff mode measured 190–360 ms (±140–175 ms)
  with zero losses over 11 pings and was rated "Fair (53)", which is wrong for
  a healthy link. The thresholds were raised to match that measurement, and a
  test pins it.
* With no measurement the verdict has **no score**: "Measuring…" until the first
  pong, or "Not measured" for phone apps without the capability. The one
  exception is a phone silent for 90 s, which is flagged "Stalled", because
  silence is itself a measurement.

## 4. Device windows

* Opened from Home (**Open device**) or Cross-Screen Collaboration (**Open
  window**, or double-click a phone). One window per phone; asking again just
  brings that window forward.
* A separate top-level `Adw.ApplicationWindow`, not a dialog. It can be moved,
  resized, minimised and maximised independently, and polls the receiver on its
  own 2 s timer, so it keeps working with the main window closed.
* Shows battery, signal, link quality, round trip, connection time, session
  mode, the phone's mirroring session with live stats and Stop, actions (send
  files, send clipboard, ring / stop, open link, media keys, reconnect,
  disconnect, remove pairing), connection-quality details and the phone's own
  link history.
* Matched by Bluetooth address. When the phone drops, the window stays open
  and shows "Offline · last seen …" with actions disabled, then resumes on
  reconnect.
* **Compact mode** shrinks the window to a 340×560 card (name, battery, Mirror,
  Files, Clipboard, Ring).
* **Rename** stores a local name in `~/.local/share/phone-notify/device-names.json`.
  The name the phone reports is kept and shown alongside.
* Window size is remembered per phone (`device_window:<address>` in the
  workspace preferences).

## 5. Multi-phone mirroring

Each phone now gets its own `phone_screen.py` window. The receiver learns which
phone a stream belongs to from the one-time token that the phone sends over its
own Bluetooth link before it POSTs `/mirror`. No protocol change was needed. A
new share from the same phone replaces only that phone's window. Clicks, keys
and scrolls in a window go to the phone that owns it, rather than to whichever
phone is "active". The window's `stats` lines are kept by the receiver, not
forwarded to the phone, and appear in `status.phones[].mirror` and
`status.mirrors`.

## 6. Verification

| Check | Result |
|---|---|
| `python3 -m compileall -q desktop` | pass |
| `python3 -m pytest -q` (desktop) | **99 passed** (84 before; +8 quality, +4 mirror sessions, +3 hub) |
| `./gradlew :app:compileDebugJavaWithJavac --offline` and `:app:assembleRelease --offline` | pass; APK signer SHA-256 `34eb5929…ba166`, identical to the previous APK |
| Bridge smoke test: real `fastlink.Bridge` in an isolated runtime dir with two fake phone links | tokens map to their phone; pong gives 42 ms → "Excellent 100"; phone without `ping` → "Not measured"; `mirror_request` reaches only the requested phone; `stop_mirror` without a session is refused |
| Mirror window driven by a synthetic 540×1200 H.264 stream in the phone's packet format | decoded with `vah264dec`; stats lines on stdout (fps, kb/s, size, decoder, dropped); overlay `540×1200 · 9.5 fps · 34 kb/s · vah264dec`; screenshot PNG shows the frame; recording is a valid 5 s H.264 MP4 (`gst-discoverer`); exit is clean |
| Headless GNOME Shell renders of all 17 routes, pairing dialog and device window at 1100×700 (dark) and key pages at 1440×900 (light) | no exceptions or GTK criticals; window stays exactly 1100 / 1440 wide; no clipping |
| Device window against the running receiver and real phone | name, Android 15, app 2.0, address, battery 34 %, signal 4, address-trust state shown live |

**On hardware (after the receiver restart and APK install on 2026-11-30).** The
phone advertises `ping` and answers every ping: 11 of 11 answered, median
~320 ms, phone heard from less than 1 s ago. Multi-phone mirror routing and the
mirror statistics still need a mirroring session approved on the phone.
Commands used:

```sh
systemctl --user restart phone-notify      # load the Phase 4 receiver
adb install -r NotifyBridge.apk            # or copy the APK to the phone
```

Then open the phone's window: round trip and quality should fill in within
about 20 s, and **Mirror screen** should open a window whose stats appear in the
device window and on the Mirroring page.

## 7. Limits

* **Always-on-top** is not offered. GTK 4 has no API for it and GNOME on
  Wayland does not let clients request it. Use the window menu
  (Alt+Space → Always on Top) in GNOME.
* Rotation and resolution selection need encoder control on the phone. The
  mirror window shows what the phone sends; desktop-side quality requests are
  Phase 5.
* Recording starts at the next keyframe. If the phone's screen is static and
  its encoder sends no keyframe, the window says nothing was recorded rather
  than writing an empty file.
* Link quality measures the Bluetooth control link. Wi-Fi Direct transfer and
  mirroring throughput are shown separately (transfer speed and mirror bitrate).
