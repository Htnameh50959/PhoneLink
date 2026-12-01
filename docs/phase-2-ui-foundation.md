# Phase 2 — design system and desktop UI foundation

What this phase delivered, how it is verified, and what it deliberately does not
claim. Phase 1's analysis (architecture, audit, screen map, backend plan,
dependencies, checklist) lives in `docs/architecture-phase-1.md`.

---

## 1. Files

### Added

| File | Purpose |
|---|---|
| `desktop/theme.py` | Design tokens for light and dark, the application stylesheet, and ~18 composable blocks (`card`, `panel`, `pill`, `stat`, `alert`, `empty_state`, `list_row`, `page_header`, …). The palette is re-applied when `Adw.StyleManager::dark` changes. |
| `desktop/hub.py` | GTK-free data layer: control-socket requests, receiver unit state, notification log tail, trusted devices, settings, received files, clipboard read/write, BlueZ paired list, formatting helpers. Unit-tested. |
| `desktop/modules/__init__.py` | Module package marker. |
| `desktop/modules/collab.py` | Cross-Screen Collaboration, Screen Mirroring, Screen Extension, Infinite Collaboration, Remote PC. |
| `desktop/modules/files.py` | File EasyShare. |
| `desktop/modules/productivity.py` | Notes, Calendar, Task Handoff, Super Clipboard, AI Assistant. |
| `desktop/modules/media.py` | Gallery, Camera, Media. |
| `desktop/modules/system.py` | Notifications, Settings, live diagnostics. |
| `desktop/tests/test_hub.py` | 9 tests for the data layer (relative times, size formatting, media kinds, battery reporting, phone parsing, trust round-trip, missing log, stopped receiver). |
| `docs/architecture-phase-1.md` | Phase 1 report. |
| `docs/phase-2-ui-foundation.md` | This document. |

### Rewritten

| File | Change |
|---|---|
| `desktop/phone_notify_app.py` | Now a shell only: header, collapsible sidebar, stack, live dashboard, actions, shortcuts, persisted state. |
| `desktop/workspaces.py` | Now the `Page` base, the SQLite schema (typos fixed, `note_versions`, `device_layout`, `preferences` added), shared helpers and the lazy module registry. |

No backend module was modified: `fastlink.py`, `filetransfer.py`, `remote.py`,
`phone_screen.py`, `p2p_helper.py`, `notification_policy.py`, `calls.py`,
`tray.py`, `store.py` and the whole Android project are untouched, so every
previously working behaviour is preserved.

---

## 2. Design system

Tokens live in `theme.LIGHT` / `theme.DARK`:

| Token | Light | Dark |
|---|---|---|
| `bg` | `#F5F6F8` | `#17191D` |
| `surface` | `#FFFFFF` | `#22252B` |
| `text` / `text_dim` | `#202124` / `#777D87` | `#F2F3F5` / `#9AA1AC` |
| `border` | `#E3E6EB` | `#2E323A` |
| `accent` | `#3563D6` | `#7BA3FF` |
| `success` / `warning` / `error` | `#1E8E4A` / `#A86800` / `#C0392B` | `#48C07C` / `#E0A23D` / `#F07A6B` |

Structural classes: `pl-sidebar`, `pl-nav-item` (with `:checked` indicator),
`pl-card`, `pl-hero`, `pl-panel`, `pl-quick`, `pl-toolbar`, `pl-pill`,
`pl-row`/`pl-row-active`, `pl-meter`, `pl-empty`, `pl-alert`, `pl-device-shell`.
Shape language: 16–20 px cards, 9–12 px controls, 1 px borders, one soft shadow
on cards only, 120 ms hover transitions. The palette is *inspired by* the
reference product's layout conventions; it is not a claim about vivo's official
values, and all branding and artwork are original to PhoneLink (the device
illustration and logo are drawn from theme colours, not copied assets).

---

## 3. Shell

* Default 1440×900, minimum 1100×700, restored from the `preferences` table.
* Sidebar 248 px, collapses to 76 px (labels hidden, tooltips kept); state
  persisted.
* Sidebar groups: **Workspace** (Home, Cross-Screen Collaboration, Screen
  Mirroring, Screen Extension, File EasyShare, Super Clipboard, Task Handoff,
  Infinite Collaboration), **Personal** (Notes, Gallery, Camera, Calendar),
  **Control** (Notifications, Remote PC, Media, AI Assistant, Settings).
* Header: collapse toggle, page title/subtitle, live connection pill, active
  phone selector, notification button (accented while there are unseen
  entries), Settings.
* Dashboard: greeting + date, connection pill, device hero (drawn phone, name,
  state pills, battery/signal/last-sync, Open device / Mirror screen / Send
  files), eight quick-action cards, recent activity from the real notification
  log, connected-device list and trusted-device count.
* Shortcuts: `Ctrl+1` Home, `Ctrl+2` Files, `Ctrl+3` Notifications,
  `Ctrl+,` Settings, `Ctrl+P` pairing, `Ctrl+M` mirror, `F9` sidebar, `Ctrl+Q`
  quit.
* Every command reports the receiver's own error text through a toast; nothing
  is reported as successful before the receiver answers.

Refresh model: one `hub.status()` poll every 2 s on a 0.8 s socket timeout, then
the visible page's `on_tick`. Pages that own a list (notifications, files,
devices) rebuild only when their source signature changes.

---

## 4. Page-by-page: live versus explicit

| Page | Live in this build | Explicitly not |
|---|---|---|
| Home | connection, battery/charging/signal, last sync, activity, trusted count | connection quality, device model (not in the protocol) |
| Cross-Screen Collaboration | device list, select, ring/stop, media, open link, disconnect, QR payload, BlueZ paired-device scan, trust removal | local-network discovery, USB/ADB (labelled) |
| Screen Mirroring | start session, detect the live mirror window, open again | desktop-side quality/FPS/bitrate (Phase 5), metrics in this page |
| Screen Extension | display-server and video-path probes | virtual monitor (Phase 10) |
| File EasyShare | received-file index, search, sort, grid/list, open/reveal/copy path/delete, send files, live progress, cancel | browsing phone folders, upload target selection (Phase 6) |
| Super Clipboard | history, add from clipboard, add typed text, copy, send to phone, delete, clear, sensitive-value masking | automatic PC→phone clipboard watching |
| Task Handoff | URL/text send, paste, history, resend, delete, clear | documents/photos/app state (Phase 11) |
| Infinite Collaboration | device arrangement with persisted order, real device list | cross-device cursor/keyboard (Phase 10) |
| Notes | create, edit, autosave, favourite, category, search, delete, version history with restore | phone sync (Phase 9) |
| Gallery | real thumbnails, filters, search, viewer window, open externally, delete | albums, timeline backup engine (Phase 9) |
| Camera | capability probes | preview, virtual camera (Phase 8) |
| Calendar | create, edit, delete, list | reminders, phone sync (Phase 9) |
| Notifications | receiver start/stop + login autostart, rules and privacy (real `settings.json`), history with search/app filter, open/reply/dismiss on the phone, clear | — |
| Remote PC | live probes of the Mutter path, session type | desktop→PC control (Phase 11) |
| Media | this PC's playback and volume through `playerctl`/`wpctl`/`pactl` | phone audio streaming (Phase 8) |
| AI Assistant | local search across notes, clipboard history and received files, consent persisted | any external provider (Phase 11) |
| Settings | colour scheme, login autostart, received folder, trusted devices, diagnostics, data deletion, about | transfer concurrency and mirroring defaults that have no backend yet |

Buttons that cannot work in this build are disabled with the reason in their
tooltip, or list their absence in the page; none of them toast a fake success.

---

## 5. Verification performed

```
cd PhoneLink/desktop
python3 -m compileall -q .          # OK
python3 -m pytest -q                # 50 passed (41 pre-existing + 9 new)
```

A UI smoke script built the real `App`, walked all 18 sidebar routes, toggled
the sidebar twice, switched the palette to dark and back, opened the pairing
dialog, and reported zero exceptions; GTK printed **no** criticals or theme
parser warnings.

Not verified: pixel-level inspection. The window was not screenshotted or
clicked through (no screenshot tool was used against the desktop session), and
nothing was exercised against a real phone — no phone is connected to this
machine, so the connected-phone states are unverified in practice, and the
receiver-independent parts (empty states, local workspaces, probes) are the only
ones seen running. Real-device pairing, mirroring and transfer testing remain
Phase 3 work.

---

## 6. Running it

```sh
cd PhoneLink
python3 desktop/phone_notify_app.py          # the suite window
systemctl --user status phone-notify.service # the receiver that feeds it
```

Optional extras used by individual pages: `playerctl` (Media),
`wl-clipboard` or `xclip` (clipboard history), `python3-qrcode` (QR dialog),
`gstreamer1.0-libav` (mirror decoding).

Next: Phase 3 — discovery, QR pairing flow, authenticated sessions and
automatic-reconnection verification.
