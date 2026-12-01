# PhoneLink — Phase 1 architecture report and feature audit

Scope: the repository as it stood before Phase 2, inspected file by file. Nothing
in this document is inferred from the README alone; every claim below was checked
against the sources under `desktop/` and `android/app/src/`.

---

## 1. Existing architecture

### 1.1 Languages and frameworks actually in the tree

| Layer | Reality |
|---|---|
| Android app | **Java** (`android/app/src/main/java/com/notifybridge/*.java`, 8.7k lines). There are no Kotlin sources and no Kotlin Gradle plugin, so the brief's "Kotlin" assumption does not match the code. |
| Desktop app | **Python 3 + GTK 4 + libadwaita** (`desktop/`, 6k lines before this phase). |
| IPC on the PC | A Unix stream socket per user (`$XDG_RUNTIME_DIR/phone-notify.sock`), newline-delimited JSON. |
| Phone ↔ PC control | Bluetooth RFCOMM (BlueZ, service class `0x1101`, default channel 22). |
| Phone ↔ PC files | HTTP over Wi-Fi or a private Wi-Fi Direct group, with resume and SHA-256 verification. |
| Phone → PC screen | H.264 access units framed as `>IB` (length, kind) over the stream the receiver pipes into `phone_screen.py`. |
| PC → phone screen | GNOME/Mutter remote-desktop PipeWire stream, served to the phone over HTTP. |
| Persistence | JSON files (`settings.json`, `trusted.json`, `state.json`, `notifications.jsonl`) plus SQLite for the Phase 2 workspaces. |

### 1.2 Process and data flow

```text
Android (NotificationForwarder, CallRelay, ClipboardReceiver, FileTransfer, FastLink)
    │  Bluetooth RFCOMM (JSON messages, one per line)
    ▼
desktop/phone_notify_receiver.py  ── spawns ──► desktop/phone_screen.py  (GTK window, H.264 via GStreamer)
    │  imports                                        ▲ stdin
    ├── fastlink.Bridge        (devices, transfers, clipboard, offers, progress)
    ├── filetransfer.TransferNode (HTTP, multicast discovery, resume, SHA-256)
    ├── remote.Remote          (Mutter RemoteDesktop, pointer/keys, media, power, PC screen)
    ├── calls.CallRelay        (ring state, media pause/resume)
    └── notification_policy / notification_popups / tray / store
    │
    ▼  ~/.local/share/phone-notify/{notifications.jsonl,state.json,trusted.json}
       ~/.config/phone-notify/{settings.json,commands.json}
    │
    ▼  Unix socket "phone-notify.sock"  ◄── desktop GTK window, tray, GNOME extension
```

The control socket today accepts: `send_files`, `clipboard`, `phone_screen`,
`ring`, `stop_ring`, `notification_action`, `open_url`, `phone_media`,
`cancel_transfer`, `select_phone`, `disconnect_phone`, `forget_phone`, `status`.
`status` reports the active phone, Wi-Fi Direct state, transfer port, live
transfer progress (bytes, speed, ETA, direction, failure) and per-phone
`battery` / `charging` / `signal`.

### 1.3 What was structurally wrong before Phase 2

1. **A functional regression.** `phone_notify_app.py` built two content areas: a
   new "dashboard" and the original control page. `_on_navigation` showed the
   dashboard for `home` and the workspace stack for everything else — the
   original page (`home_scroll`) was **never shown**. Its receiver switch, QR
   pairing row, phone selector, ring/media/link controls, notification filters
   and history list were unreachable from the UI.
2. **Stub workspaces.** `CapabilityWorkspace` rendered a probe table titled like
   a feature (e.g. "File EasyShare"), and several pages contained buttons whose
   only effect was a toast claiming success ("Phone storage refreshed").
3. **Fabricated state.** The received-files panel drew `Gtk.ProgressBar(1.0)`
   for every file already on disk — fake transfer progress.
4. **Dead code and typos.** Two `if module_id == "remote"` branches (second
   unreachable); `TEXT NOT NOT NULL` in the SQLite schema patched at runtime by
   a `.replace()`; an unused legacy page built on every startup.
5. **No collapsed sidebar, no shortcuts, no state persistence, no scrollable
   navigation** (17 items plus 3 group headings overflow at 700 px height).

Phase 2 (below) fixed all five. No working backend behaviour was removed.

---

## 2. Feature audit

### 2.1 Fully implemented (verified in source)

| Feature | Where |
|---|---|
| Notification forwarding with per-notification payload, app label and device name | `NotificationForwarder.java` → `phone_notify_receiver.show()` |
| Notification history log + desktop popups (`notify-send` / Custom Island) | `notification_popups.py`, `LOG_PATH` |
| Filters: allowed apps, blocked keywords, quiet hours (incl. across midnight), one-hour mute, canned replies | `notification_policy.py` |
| Notification actions: open, dismiss, inline reply (only where Android exposes them) | `fastlink._control_client` + `NotificationForwarder.RemoteActions` |
| OTP detection with clipboard copy and 60 s expiry, redacted in history | `phone_notify_receiver.show()` |
| Trusted-device pinning and unknown-device rejection | `store.py`, `trusted.json`, `--trust` / `--qr-scan` |
| Multi-phone tracking and active-phone selection | `fastlink.Bridge.phone_devices`, `select_phone` |
| Text and image clipboard transport (PNG/JPEG/WebP ≤ 1 MB) | `fastlink.send_clipboard*`, `ClipboardReceiver` |
| Phone → PC and PC → phone file transfer, 3 concurrent, resume from offset, cancel, destination folder | `filetransfer.py`, `phone_send.py`, `FileTransfer.java` |
| Wi-Fi Direct group management through a privileged helper | `p2p_helper.py`, `notifybridge-p2p.service` |
| Phone ring / stop ring / media play-pause-next-previous / open URL / share status | `fastlink` commands, `RemoteActivity` |
| Phone screen mirroring **with input**: click, drag, scroll, keyboard, paste | `phone_screen.py`, `ScreenStream.java`, `MirrorService.java`, `TouchpadView`, `KeySink` |
| Phone drives the PC: pointer, keyboard, screen view, media, slides, power, custom commands | `remote.py`, `RemoteActivity.java` |
| QR pairing (code generation + phone scanner) | `phone_notify_app._show_pairing_qr`, `QrScannerActivity.java` |
| Call surface on the PC with answer/decline/hang-up and media pause | `calls.py`, `CallRelay.java`, `AnswerReceiver.java` |
| Tray icon and GNOME Shell extension with status and shortcuts | `tray.py`, `gnome-extension/` |

### 2.2 Partially implemented

| Feature | State | Gap |
|---|---|---|
| Automatic reconnection | Implemented in both link services (backoff, boot receiver, service restart) | Not validated across real sleep/wake, reboot and radio loss; no test matrix |
| Session authentication | Trusted-Bluetooth-address pinning + one-time tokens for Wi-Fi Direct and screen streams | No per-session key exchange, no replay window, no forward secrecy |
| Multiple devices | Transport and selection are real; the desktop now lists and selects phones | No independent window per phone; no per-device settings |
| File management | Transfer and receipt work; Phase 2 added browsing/search/sort/delete of received files | No remote browsing of phone folders, no rename/new folder/upload targets on the phone |
| Clipboard | Bidirectional text/image transport | No history UI before Phase 2 (now local); phone → PC still needs Island on Android 10+ |
| Task handoff | URL and text handoff work and are recorded | No document/photo/state payloads, no app-specific continuation |
| Photo backup | None | No incremental engine, album model or backup ledger |
| Notes and calendar | Phase 2 delivers a local-only workspace | No phone sync, no conflict resolution |

### 2.3 UI existed, backend missing

Before Phase 2 this category was large: File EasyShare, Screen Extension,
Camera, AI Assistant, Media and Remote PC pages were probe tables with
feature-sounding headings, and some buttons toasted success without doing
anything. Phase 2 replaced them with pages that either call a real command or
state plainly that the capability is not implemented.

### 2.4 Not implemented

* Screen Extension (a genuine virtual monitor).
* Phone-as-webcam (no CameraX capture, no WebRTC sender, no v4l2loopback feed).
* Notes/gallery/calendar **synchronisation** with the phone.
* Bluetooth-HID or network input from the desktop to the phone (Infinite Collaboration).
* Desktop → another PC remote control.
* Any AI provider integration.

### 2.5 Broken or needing refactor (status after Phase 2)

| Item | Status |
|---|---|
| Unreachable control page | Fixed: controls moved into Devices, Notifications and Settings pages |
| Stub pages that implied working features | Fixed: real pages or explicit "not implemented" states |
| Fake transfer bars | Removed |
| Duplicate `remote` branch, schema typo, orphan page | Removed |
| Non-scrollable sidebar, no collapse, no shortcuts, no layout persistence | Implemented |
| `phone_notify_app.py` mixing view, service control and settings | Split: shell + `theme.py` + `hub.py` + `modules/*` |
| Android build artifacts and `.gradle` caches in the tree | Still present in the repository (not touched; see §6) |

---

## 3. Proposed UI screen map

Sidebar (persistent, collapsible; three groups) → 18 routes:

| Route | Window class | Backend behind it |
|---|---|---|
| Home | `Window._build_home` | `status`, notification log, trusted devices |
| Cross-Screen Collaboration | `modules.collab.DevicesPage` | `status`, `select_phone`, `ring`, `stop_ring`, `phone_media`, `open_url`, QR pairing, BlueZ paired list |
| Screen Mirroring | `modules.collab.MirrorPage` | `phone_screen`, process check of the mirror window |
| Screen Extension | `modules.collab.ExtensionPage` | display-server probes; explicitly unimplemented |
| File EasyShare | `modules.files.FilesPage` | received-file index, `send_files`, `cancel_transfer`, live progress |
| Super Clipboard | `modules.productivity.ClipboardPage` | `clipboard` command, local history, system clipboard |
| Task Handoff | `modules.productivity.HandoffPage` | `open_url`, `clipboard`, handoff ledger |
| Infinite Collaboration | `modules.collab.InfinitePage` | device list, saved arrangement, honest capability notes |
| Notes | `modules.productivity.NotesPage` | local SQLite + version table |
| Gallery | `modules.media.GalleryPage` | received media, thumbnails, viewer window |
| Camera | `modules.media.CameraPage` | probes; explicitly unimplemented |
| Calendar | `modules.productivity.CalendarPage` | local SQLite events |
| Notifications | `modules.system.NotificationsPage` | receiver unit, `notification_action`, log, `settings.json` |
| Remote PC | `modules.collab.RemotePage` | probes of the Mutter remote-desktop path |
| Media | `modules.media.MediaPage` | `playerctl` / `wpctl` / `pactl` on this PC |
| AI Assistant | `modules.productivity.AssistantPage` | local search only; consent gate |
| Connected Devices | (superseded by Cross-Screen Collaboration) | — |
| Settings | `modules.system.SettingsPage` | systemd unit, trusted list, diagnostics, data deletion |

Windows: main suite window (1440×900 default, 1100×700 minimum), independent
phone mirror window (`phone_screen.py`, `NON_UNIQUE` application so several can
exist), QR pairing dialog, version-history dialog, gallery viewer window, native
file chooser, toast overlay.

---

## 4. Component and window architecture

```
phone_notify_app.Window           shell: header, sidebar, stack, dashboard, actions
├── theme.py                      design tokens, stylesheet, ~18 building blocks
├── hub.py                        GTK-free data layer (socket + state files + helpers)
├── workspaces.py                 Page base, SQLite schema, shared helpers, registry
└── modules/
    ├── collab.py                 Devices, Mirror, Extension, Infinite, Remote
    ├── files.py                  File EasyShare
    ├── productivity.py           Notes, Calendar, Handoff, Clipboard, Assistant
    ├── media.py                  Gallery, Camera, Media
    └── system.py                 Notifications, Settings, diagnostics
```

Contracts: every page subclasses `Page` (header + body + `toast`, `command`,
`refresh`, `on_tick`, `on_show`). The shell polls `hub.status()` every 2 s with a
0.8 s socket timeout and pushes the result to the visible page; pages never open
their own sockets for status. Commands go through `Page.command` /
`hub.control`, so failures surface as the receiver's own error message.

Window state (size, collapsed sidebar, colour scheme, last module, notifications
seen marker) lives in the `preferences` table of
`~/.local/share/phone-notify/workspaces.sqlite3`.

---

## 5. Backend implementation plan (remaining phases)

1. **Session layer.** Versioned JSON envelope with sequence numbers, an
   ephemeral X25519/Ed25519 session key exchanged over the existing trusted
   RFCOMM channel, replay rejection and a capability handshake so the desktop
   renders only the features the phone reports.
2. **Device controller.** One `PhoneSession` object per phone (link state,
   capabilities, last status, pending requests), replacing ad-hoc calls into
   `Bridge`; lets each phone own a window (Phase 4).
3. **Discovery.** mDNS/DNS-SD advertisement for LAN pairing plus an ADB path,
   keeping Bluetooth as the trusted bootstrap.
4. **Mirroring quality.** Desktop-side quality/FPS/bitrate request in the
   Android `ScreenStream.Quality` negotiation, plus metrics callback so the
   desktop can show resolution, FPS, bitrate and latency instead of deferring to
   the phone window.
5. **Files.** A phone-side storage service (`MediaStore` + SAF) with list, stat,
   mkdir, rename, delete and ranged reads, reusing the existing HTTP transfer.
6. **Screen extension.** Mutter virtual-monitor support where the session offers
   it, X11 `xrandr` output path otherwise, an Android secondary-display client,
   and explicit capability reporting per compositor.
7. **Camera.** CameraX capture → H.264/WebRTC → `v4l2loopback` sink on Linux;
   PipeWire node registration where available.
8. **Sync.** Notes/gallery/calendar CRDT-ish document sync (last-writer wins per
   field with tombstones) over the same authenticated session; SQLite schema
   migration path is already versioned by the `preferences` table.

---

## 6. Missing dependencies

**Desktop runtime (Linux Mint / GNOME):** `gir1.2-gtk-4.0`, `gir1.2-adw-1`,
`python3-gi`, `python3-dbus`, `python3-qrcode`, `bluez`, `notify-send`,
`gstreamer1.0-plugins-{base,good,bad}` plus `gstreamer1.0-libav` for
`avdec_h264`, `iproute2`.

**Optional / feature-specific:** `wl-clipboard` or `xclip` (clipboard history
read/write), `playerctl` (Media page), `gnome-remote-desktop` (phone → PC
control), `v4l2loopback-dkms` + `v4l2-utils` (future camera), `pipewire` tools.
`--user` unit and the Wi-Fi Direct helper need no sudo beyond the documented
one-time `desktop/install-wifi-direct.sh`.

**Android:** existing ZXing only. CameraX, WebRTC and Room are **not** in
`android/app/build.gradle`; adding them is a Phase 8/9 task and must not be
assumed present.

**Tooling:** pytest 8 (present). No Python formatter is configured; `ruff`
line-length 120 is declared but ruff is not installed in CI.

---

## 7. Phase-wise checklist

- [x] **Phase 1** — repository inventory, architecture assessment, feature
      audit, screen map, component architecture, backend plan, dependency list.
      Baseline: 41 passing desktop tests.
- [x] **Phase 2** — design system (tokens, light/dark), shell (sidebar,
      header, stack, shortcuts, persistence), live home dashboard, real pages
      for every reachable sidebar entry, removal of fabricated state, honest
      unimplemented states, UI smoke test over all 18 routes.
- [x] **Phase 3** — discovery (mDNS `_phonelink._tcp`, adapter discoverability,
      adb/USB detection), QR pairing UX with a live state machine, HMAC-SHA256
      session-key authentication with replay rejection, reconnect command and a
      real reconnect ledger. See `docs/phase-3-discovery-pairing-session.md`.
      Still open: verification across sleep/wake, reboot and radio loss on
      physical hardware.
- [x] **Phase 2 correction pass** — rendering every page headlessly found
      icon-only buttons, non-scrolling pages, a window forced to 1596 px at the
      1100 px minimum, a stretching sidebar and a blank activity panel; all
      fixed. See `docs/phase-4-device-windows.md` §1.
- [x] **Phase 4** — independent per-phone windows (compact mode, per-device
      size, offline/reconnect handling), measured link quality (ping/pong RTT,
      loss, idle, drops), per-phone mirror sessions and input routing, mirror
      window screenshot/record/freeze/stats/fullscreen, online + remembered
      device roster with local rename and removal. See
      `docs/phase-4-device-windows.md`. Still open: running the new receiver
      and APK against the phone.
- [ ] **Phase 5** — mirroring quality controls and desktop-side metrics.
- [ ] **Phase 6** — remote phone storage browsing, upload/rename/new folder,
      drag and drop into and out of the suite.
- [ ] **Phase 7** — clipboard history on both sides, notification privacy
      refinements.
- [ ] **Phase 8** — CameraX/WebRTC capture and virtual camera; audio routing.
- [ ] **Phase 9** — notes, gallery and calendar synchronisation with conflict
      resolution.
- [ ] **Phase 10** — screen extension and infinite collaboration input routing.
- [ ] **Phase 11** — task handoff payloads and a consent-gated AI provider.
- [ ] **Phase 12** — performance, security review, packaging, real-device test
      matrix.

### Repository hygiene (not changed in this phase)

`android/app/build/`, `android/.gradle/`, `NotifyBridge.apk` and
`android/app/release-keystore.jks` are committed. A signing keystore in the tree
is a security issue; removing it and the build outputs is recommended, but it is
destructive to history and therefore left to the project owner.
