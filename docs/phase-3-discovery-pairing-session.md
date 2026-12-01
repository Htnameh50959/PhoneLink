# Phase 3 — discovery, pairing UX, session authentication, reconnection

Scope of this phase: make the first connection trustworthy and observable. Before
it, trust was a Bluetooth address in `trusted.json` with no proof that the app on
the other end knew anything, discovery was "pair in Bluetooth first", and the
pairing dialog showed a static code with no idea whether the phone ever used it.

Nothing below claims to have been tested against a phone: no Android device is
attached to the machine where this was written. The protocol, the parsers, the
UI and the receiver wiring are exercised locally (details in §6); the physical
handshake is not.

---

## 1. What changed, by file

| File | Change |
|---|---|
| `desktop/session.py` | **New.** Pairing-code model (`BTPAIR2` with a 256-bit key and expiry), HMAC-SHA256 challenge/response, replay window, phone-hello normalisation, reconnect ledger. Standard library only. |
| `desktop/discovery.py` | **New.** BlueZ adapter state and discoverability, mDNS advertiser, DNS-SD parser, adb/USB probe, LAN address. Pure parsers. |
| `desktop/phone_notify_receiver.py` | Trust check now also enforces pairing expiry, sends the challenge, holds traffic until the key is proven, records every link event, advertises `_phonelink._tcp`, and upgrades `--qr-generate` / `--qr-scan` / `--list-trusted` plus a new `--pair-code`. |
| `desktop/fastlink.py` | `pc_hello` announces protocol 2; the phone's hello is normalised into capabilities; status carries per-phone session details and the mDNS record; new `reconnect_phone` command. |
| `desktop/hub.py` | `trusted_entry`, `save_trusted_entry`, `remove_trusted`, `pairing_state`, `session_history`, `session_summary`; phones now pass through address, app and capabilities. |
| `desktop/phone_notify_app.py` | `PairingDialog`: live states, countdown, regenerate, copy, revoke; home dashboard counts verified pairings separately from pending ones. |
| `desktop/modules/collab.py` | Devices page: session pill, Reconnect action, "This computer" panel (adapter, discoverability, mDNS, network scan, USB scan), session/app/protocol/capability rows, updated method table. |
| `desktop/modules/system.py` | Trusted rows show Key / Pending / Address; new "Reconnects and rejected attempts" ledger view. |
| `android/.../Prefs.java` | Stores the pairing secret; `clearDevice` removes it. |
| `android/.../BluetoothSender.java` | Hello protocol 2 with app version, Android version and capabilities; answers `auth_challenge`, verifies the server proof, stops retrying with a readable reason on failure, handles `session_reconnect`. |
| `android/.../FastLink.java` | Routes the handshake messages; `sessionFailed` surfaces a rejection instead of looping silently. |
| `android/.../MainActivity.java` | Parses `BTPAIR2` codes (key + expiry, rejects expired), clears the key for legacy codes, and adds **Find computers on this network**. |
| `android/.../LanDiscovery.java` | **New.** NsdManager browse of `_phonelink._tcp`, TXT `bt` extraction, deduplicated results. |
| `desktop/tests/test_session.py` | **New**, 22 tests: code parsing/expiry, MAC binding, replay, attempt limits, server proof, hello, ledger. |
| `desktop/tests/test_discovery.py` | **New**, 9 tests over captured BlueZ/Avahi/adb output plus merge rules. |
| `desktop/tests/test_hub.py` | +3 tests: pairing states, ledger through hub, session pass-through. |

Untouched: the transfer protocol, the notification pipeline, the remote-control
path, the mirroring stream and the installer.

---

## 2. The pairing code

```
BTPAIR2|<computer Bluetooth address>|<name>|<64 hex chars>|<unix expiry>
```

* A key is 32 random bytes (`secrets.token_hex(32)`).
* Default lifetime is 15 minutes (`session.DEFAULT_TTL`).
* `BTPAIR|address|name` is still accepted and provisions **address trust only**;
  the UI labels that state, it does not call it secure.
* Codes with an invalid key, a broken expiry, or an expired timestamp are
  refused with the reason (`--qr-scan` exits 1, the phone toasts).

The dialog writes the pending record into `trusted.json` immediately, so the
receiver accepts a connection from that address only while the code is valid.
A successful handshake clears `pending` and adds `verified`; an expired pending
record makes the receiver log `Rejected … the pairing code expired` and drop the
link instead of silently trusting it.

## 3. The handshake

```
pc   → phone   {"type":"auth_challenge","v":1,"nonce":"<32 hex>"}
phone→ pc      {"type":"auth_response","v":1,"nonce":"<same>",
                "mac": HMAC-SHA256(key, "phonelink-auth-v1|nonce|AA:BB:CC:DD:EE:FF")}
pc   → phone   {"type":"auth_ok","v":1,
                "mac": HMAC-SHA256(key, "phonelink-auth-v1-pc|nonce")}
pc   → phone   {"type":"auth_failed","reason":"…"}   then the link is closed
```

Properties:

* The nonce is fresh per connection; a response is only accepted for the
  challenge that was just sent, and the used nonce is remembered, so a captured
  response cannot be replayed (`replayed authentication response`).
* The MAC covers the computer's Bluetooth address, so a response for one
  computer is not valid for another.
* Both sides prove the key: the phone verifies `auth_ok` before it treats the
  session as authenticated (`BluetoothSender.acceptSession`).
* Three wrong answers close the session (`MAX_ATTEMPTS`); the phone suppresses
  its reconnect loop and shows the reason rather than reconnecting forever.
* Until `auth_response` verifies, the receiver accepts only `hello` (needed for
  the display name) and drops everything else. It logs this once per connection.
* A phone with no stored secret cannot answer: it stops with "This computer
  requires a session key: pair again with its QR code". That is the correct
  outcome for a key-protected computer; legacy pairings are the ones without a
  key.

Limits, stated plainly: this authenticates the app session over an
already-bonded RFCOMM link; it is not a replacement for Bluetooth bonding, it has
no forward secrecy (the key lives in `trusted.json` and `SharedPreferences`), and
it does not encrypt the stream — Bluetooth's link encryption does that. Rotating
a key means pairing again.

## 4. Discovery

* **mDNS / DNS-SD.** The receiver publishes `_phonelink._tcp` while it runs:
  instance name = hostname, TXT `bt=<adapter address>`, `v=2`. It stops the
  publisher on shutdown, reports `LAN discovery is off: <reason>` when Avahi is
  missing, and the Devices page shows the live advertisement state from
  `status.mdns`.
* **BlueZ.** `bluetoothctl show` feeds the adapter panel; **Make discoverable**
  runs `discoverable on`/`pairable on` (and the reverse), then re-reads the
  adapter to confirm the change instead of trusting the request.
* **Phone side.** `LanDiscovery` browses the same service with `NsdManager` and
  shows computers by name; picking one stores its advertised Bluetooth address.
  Discovery grants no trust: the receiver still applies the pairing rules, so an
  unknown advertiser cannot connect.
* **USB.** `adb devices -l` is parsed and listed. There is no USB bridge in this
  build and the UI says so.

## 5. Reconnection

* `session-history.json` records `connected`, `disconnected`, `auth_ok`,
  `auth_failed`, `rejected` and `reconnect_requested` with address, name, time
  and a short detail; capped at 200 events, written atomically.
* Settings shows the last twelve events and each trusted phone shows its mode.
* **Reconnect** on the Devices page sends `session_reconnect`, waits 0.6 s and
  drops the socket: the phone's keeper reconnects, re-authenticates, and the
  ledger shows the cycle. This exercises the real path instead of asserting it.

## 6. Verification performed

| Check | Result |
|---|---|
| `python3 -m compileall -q .` (desktop) | pass |
| `python3 -m pytest -q` | **84 passed** (was 50; +22 session, +9 discovery, +3 hub) |
| Live mDNS publish + browse (`avahi-publish-service`, `avahi-browse -rtp`) | advertised, discovered, TXT `bt`/`v` parsed, advertisement stopped cleanly |
| `bluetoothctl show` parse on this machine | address + alias read, powered off reported as "Bluetooth is turned off" |
| `adb devices -l` | no devices attached; empty list, no error |
| CLI: `--pair-code` | pending record written; `--list-trusted` shows "pairing pending" |
| CLI: `--qr-scan` with a bad key / expired code | refused with reason, exit 1 |
| GTK smoke: all 18 routes + Devices discovery panel + Settings ledger + PairingDialog build/copy/regenerate/tick | 0 exceptions, 0 problems |
| Android `./gradlew :app:compileDebugJavaWithJavac --offline` | pass (only a deprecated-API note) |

Not verified, because no phone is attached: a real pairing scan, the handshake
against `BluetoothSender`, reconnect across sleep/wake, reboot, radio loss, and
the Android NSD browse on a real network. Those need the hardware; the code paths
exist and are the ones above.

## 7. Residual work for later phases

* Session key rotation and a "forget key" command on the phone side.
* Key exchange with forward secrecy (ephemeral X25519) if the threat model grows
  beyond a bonded Bluetooth link.
* Per-device windows (Phase 4), mirroring metrics (Phase 5).
* A USB/adb transport if it is ever wanted; today adb is detection only.
