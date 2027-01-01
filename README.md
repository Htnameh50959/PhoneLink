# PhoneLink

Your Android phone's notifications on your Linux or Windows PC, over Bluetooth. No internet, Wi-Fi or account needed.

- **`android/`**: the **PhoneLink** phone app. It reads your notifications and sends them to the PC.
- **`desktop/`**: the **PhoneLink** receiver for the PC. It shows each notification as a desktop pop-up, and has a small window showing the connection and recent notifications.
- **`NotifyBridge.apk`**: the ready-built phone app.
- **`windows/`**: the PC side for Windows. Download `PhoneLink-Setup.exe` from the [releases page](https://github.com/Htnameh50959/PhoneLink/releases). From [What you need](#what-you-need) on, this page is mostly about the Linux version.

## Setup

Set up the computer first, then the phone.

| | Linux | Windows | Phone |
|---|---|---|---|
| Needs | Ubuntu 24.04, Mint 22, Debian 13, GleamOS or newer, with Bluetooth | Windows 10 (2004) or 11, 64-bit, with Bluetooth | Android 8 or newer |
| Download | [.deb package](https://github.com/Htnameh50959/PhoneLink/releases/download/linux-v1.7.1/phonelink_1.7.1_all.deb) | [PhoneLink-Setup.exe](https://github.com/Htnameh50959/PhoneLink/releases/download/windows-v1.7.1/PhoneLink-Setup.exe) | [NotifyBridge.apk](https://github.com/Htnameh50959/PhoneLink/releases/download/windows-v1.7.1/NotifyBridge.apk) |

### Linux

1. Download the .deb package, open a terminal in the folder it's in and run:

   ```sh
   sudo apt install ./phonelink_1.7.1_all.deb
   ```
2. In GNOME, log out and back in for the top-bar menu.
3. Open **PhoneLink** from the app menu.
4. Optional extras (Wi-Fi Direct, webcam, control over the internet): run `phonelink-setup` in a terminal. It asks before each one.

* **Update:** PhoneLink offers new versions itself, or install the newer .deb.
* **Remove:** `sudo apt remove phonelink`
* **From this folder instead:** `./setup.sh`, see [Install](#install).

### Windows

1. Download and open **PhoneLink-Setup.exe**.
2. If Windows shows "Windows protected your PC", click **More info → Run anyway**. The program has no paid signature.
3. Open **PhoneLink** from the Start menu.

* **Update:** open a newer PhoneLink-Setup.exe.
* **Remove:** Windows **Settings → Apps**.
* **PhoneLink, Island and Laptop Gestures together:** [AllApps-Setup.exe](https://github.com/Htnameh50959/PhoneLink/releases/download/all-windows-v1.1.0/AllApps-Setup.exe)

### Phone app

1. Pair the phone and the computer in the Bluetooth settings of both.
2. Open the NotifyBridge.apk link on the phone, open the file and allow installing from your browser when Android asks.
3. Open **PhoneLink** on the phone and follow its steps: notification access, Bluetooth, your computer. If Android says "restricted setting": **Settings → Apps → PhoneLink → ⋮ → Allow restricted settings**.
4. On the computer, show the QR code in PhoneLink and scan it with the phone app.
5. Tap **Send test message**. It should pop up on the computer.

* **Update:** install a newer APK over the old one. Don't uninstall first, or you have to pair again.

### Linux and Windows on one computer (dual boot)

Pair the phone in Windows last, then let Linux take over that pairing: see [the steps](#linux-and-windows-on-the-same-computer).

### Control over the internet (optional)

For using the computer from the phone when it isn't nearby. It needs a free Cloudflare account and Node.js 22.19 or newer. On Linux run `./setup.sh remote` (package: `phonelink-setup remote`), then open PhoneLink on the phone once near the computer.

## What you need

- An Android phone (Android 8 or newer) and a Linux PC with Bluetooth.
- On the PC: BlueZ, Python 3 with `dbus` and GObject, and `notify-send`. On Ubuntu:

  ```sh
  sudo apt install bluez python3-dbus python3-gi python3-qrcode gir1.2-gtk-3.0 gir1.2-secret-1 libnotify-bin
  ```

  The PhoneLink window also needs GTK 4 and libadwaita (`gir1.2-gtk-4.0 gir1.2-adw-1`), already installed on Ubuntu 24.04 and newer. Some sidebar pages use optional tools: `sudo apt install playerctl` for **Media**, `sudo apt install xclip` for the clipboard, `sudo apt install avahi-utils` so the receiver can advertise `_phonelink._tcp` for **Find computers on this network**, and `sudo apt install android-tools-adb` to list USB-attached phones (detection only).

## Install

**One file for Windows and Linux:** [Install-PhoneLink.cmd](https://github.com/Htnameh50959/PhoneLink/releases/download/linux-v1.7.1/Install-PhoneLink.cmd) finds the newest version for the computer it runs on, checks it and installs it. In Windows double-click it. In Linux (Ubuntu, Mint, Debian, GleamOS) run `bash Install-PhoneLink.cmd` in its folder.

From this folder, **quickest:** pair the phone and the PC in Bluetooth settings, plug the phone in over USB (USB debugging on), then run:

```sh
./setup.sh            # every step below, asking before each
./setup.sh --help     # or only some: deps app control phone clipboard wifi webcam remote
```

It installs the packages PhoneLink needs (Ubuntu, Mint and Debian; only the missing ones), the PC side, access for the phone's touchpad and keyboard (GleamOS and others without GNOME), the phone app, the phone's one-time permissions, the Wi-Fi Direct helper, the webcam device and internet access. Each step can be run again. All but the packages and that access are also buttons in **PhoneLink › Setup guide** on the phone and **Settings › Setup guide** on the PC. The manual steps follow.

### As a .deb package (Ubuntu 24.04, Mint 22, Debian 13 and newer)

**[⬇ Download phonelink_1.7.1_all.deb](https://github.com/Htnameh50959/PhoneLink/releases/download/linux-v1.7.1/phonelink_1.7.1_all.deb)**, then `sudo apt install ./phonelink_1.7.1_all.deb` in the folder it's in. Or build it yourself:

```sh
packaging/build-deb.sh          # makes dist/phonelink_VERSION_all.deb
sudo apt install ./dist/phonelink_VERSION_all.deb
```

Then open **PhoneLink** from the app menu, and log out and back in for GNOME's top-bar menu. `phonelink-setup` takes the place of `./setup.sh`: the phone app over USB, Wi-Fi Direct, webcam and internet access. Remove it with `sudo apt remove phonelink`.

Installed from this folder before? Run `desktop/uninstall.sh` first: those copies in your home folder would be used instead of the package's.

### 1. Pair the phone and the PC

In Bluetooth settings on both, pair them once. Skip this if they're already paired.

### 2. Install the receiver on the PC

```sh
cd PhoneLink
desktop/install.sh
```

This adds **PhoneLink** to your app menu and starts its receiver now and at each graphical login. No `sudo` needed.

### 3. Install the app on the phone

Copy `NotifyBridge.apk` to the phone and open it, or with USB debugging on:

```sh
adb install -r NotifyBridge.apk
```

### 4. Set up the app

Open **PhoneLink** and go through the steps:

1. Allow notification access. If Android calls it a "restricted setting", go to **Settings → Apps → PhoneLink → ⋮ → Allow restricted settings**, then try again.
2. Allow Bluetooth.
3. Choose your computer from the list of paired devices.
4. Allow **Fast transfers** (Nearby devices), for sending files over Wi-Fi Direct.
5. Tap **Send test message**. A pop-up should appear on the PC.

After pairing and selecting the PC once, PhoneLink requests reconnection after the phone restarts and when Android disconnects its notification service. Keep notification access enabled; some Android versions also require allowing PhoneLink to run in the background or enabling its auto-start setting. Android does not deliver startup broadcasts to an app that has been force-stopped; open PhoneLink once after force-stopping it.

### 5. Fast transfers: set up Wi-Fi Direct on the PC (once)

Files travel over Wi-Fi Direct: the phone and the PC link directly, with no router and no shared network, at Wi-Fi speed (typically 50–200 Mbit/s, against 1–2 Mbit/s for Bluetooth). Your PC stays on its normal Wi-Fi and the phone keeps its own Wi-Fi and data.

Starting Wi-Fi Direct needs admin rights, so a small helper is installed once:

```sh
sudo desktop/install-wifi-direct.sh
```

It only switches Wi-Fi Direct on while files are moving, and closes it after two idle minutes.


### Updates

On Linux, PhoneLink asks GitHub once a day (when you open it) whether there is a newer version, and **Settings › About › Check for updates** asks now. Installed as a package, it updates itself after your password. Turn the daily look off in the same place.

### Error log

Both apps keep one: **⋮ › Error log** on the phone, **Settings › Error log** on the computer. It has connection problems and crashes, never your notifications' text. Copy it when you ask for help.

### Linux and Windows on the same computer

**Works in one system but not in the other?** The phone shows "read failed, socket might closed or timeout" although PhoneLink is running. The pairing no longer matches. Both systems use the same Bluetooth chip, so the phone sees one computer and keeps only the newest pairing: pairing in Linux breaks Windows, and the other way round.

**First, pair in Windows**

1. On the computer: **Settings → Bluetooth & devices**, your phone, **⋮ → Remove device**.
2. On the phone: in the Bluetooth settings, unpair the computer. It may be listed under its Linux name. Don't uninstall PhoneLink.
3. Pair the two again and accept the code on both.
4. Open PhoneLink on both. If it doesn't connect within a minute, click **Pair a device** in PhoneLink on Windows and scan the QR code with the phone app.

**Then share that pairing with Linux (one time)**

1. In Windows choose **Restart**, not Shut down, and start Linux. Don't pair the phone again there.
2. Open a terminal and run the line that fits. It asks for your password:

   ```sh
   sudo /usr/share/phonelink/desktop/install-dualboot.sh   # installed with the .deb
   sudo desktop/install-dualboot.sh                        # in the project folder
   ```
3. Open PhoneLink. If it doesn't connect, scan its QR code once in Linux too.

From then on Linux takes over the Windows pairing each time it starts. Windows' files are only read. **If you ever pair again, do it in Windows.** The phone app (1.4 or newer) remembers the keys of both systems and uses the right one.

If Windows is encrypted with BitLocker, Linux can't read it at startup: open its drive in Files first, then run the line above.

## Android app features

The phone app's **Settings** tab gives each capability its own on/off switch:

| Category | Feature | What it does |
|---|---|---|
| Notifications & calls | Forward notifications | Sends phone notifications to the computer over Bluetooth. |
| Notifications & calls | Ongoing notifications | Includes ongoing items such as music and downloads. |
| Notifications & calls | Calls on computer | Shows caller and call controls on the computer. |
| Notifications & calls | Open notifications on phone | Lets the computer open the original phone notification. |
| Notifications & calls | Dismiss notifications | Lets the computer dismiss a notification on both devices. |
| Notifications & calls | Reply to notifications | Enables inline replies when the phone app supports them. |
| Notifications & calls | Open notification links | Sends web links from notifications for opening on the computer. |
| Notifications & calls | Share verification codes | A one-time code found in a notification goes to the computer's clipboard for a minute, with the sender shown. |
| Clipboard sync | Send copied text | What you copy on the phone, to paste on the computer. |
| Clipboard sync | Send copied pictures | The same for pictures. The phone makes those over 1 MB smaller first. |
| Clipboard sync | Receive copied text | What you copy on the computer, to paste on the phone. |
| Clipboard sync | Receive copied pictures | PNG, JPEG and WebP up to 1 MB. |
| Clipboard sync | Clipboard history | The computer's history on the phone: copy, open links, pin. |
| File transfer | Send files and photos | Enables sending files from the phone to the computer. |
| File transfer | Receive files and photos | Enables receiving files sent from the computer. |
| File transfer | Open what is continued here | A picture or PDF the chosen computer sends with **Continue on phone** opens by itself. Off unless you turn it on, for each computer apart. |
| Computer controls | Computer touchpad | Moves/clicks the computer pointer and scrolls. |
| Computer controls | Computer keyboard | Types and sends keyboard shortcuts to the computer. |
| Computer controls | View computer screen | Streams the computer screen to the phone for viewing and touch control. |
| Computer controls | Control computer media | Controls playback, volume and brightness on the computer. |
| Computer controls | Control slides | Uses the phone as a presentation clicker. |
| Computer controls | Computer power controls | Locks, sleeps, restarts, shuts down or signs out of the computer. |
| Computer controls | Open links on computer | Lets the phone send an `http`/`https` link to the computer's browser. |
| Computer controls | Custom computer commands | Runs commands configured by the user on the computer. |
| Phone controls | Share phone screen | Allows starting a phone-screen stream to the computer; Android still asks for confirmation. |
| Phone controls | Control phone from computer | Allows remote touch, scrolling and typing; requires Accessibility; with the `WRITE_SECURE_SETTINGS` grant PhoneLink turns it on only during a control session. |
| Phone controls | Ring phone remotely | Allows the computer to ring or stop ringing the phone. |
| Phone controls | Control phone media | Allows playback controls from the computer. |
| Phone controls | Open links on phone | Allows the computer to open web links on the phone. |
| Phone controls | Share phone status | Sends battery, charging and signal status to the computer. |
| History | Recently sent list | Shows or hides recent notifications sent to the computer. |

Most switches default to the app's previous behavior. Phone control from the computer remains opt-in and requires Android Accessibility access. Pairing, QR setup, sending a test message, and transfer cancel controls are on-demand setup or actions rather than background features.

### Using and testing the feature switches

Keep the phone and computer paired and connected before testing. In the phone app, turn on only the switch you want to use; then perform the matching action below. Turn the switch off afterward if you do not want that capability enabled. Android permissions and desktop setup still apply even when a switch is on.

| Category | How to use and safely test |
|---|---|
| **Notifications & calls** | Turn on **Forward notifications**, then tap **Send test** on the app's main screen; the test notification should appear on the computer. To test real notification forwarding, create a harmless notification on the phone. For **Ongoing notifications**, start a music playback or download and confirm its ongoing notification appears. Test **Open**, **Dismiss**, **Reply**, and **Open notification links** with a non-sensitive notification that offers the relevant action; replies only work for apps that expose Android inline replies, and link opening needs a web link in the notification. For **Calls on computer**, grant the requested phone/call permissions and test only with a consenting caller or a test call; the computer should show the call and available controls. **Share verification codes** can expose sensitive codes to the paired computer, so leave it off unless you need it and do not test it with a real login code. |
| **Clipboard sync** | Turn on the directions you want, then copy harmless sample text or an image on one device and paste on the other. Phone → computer is automatic after the one-time USB setup under "Sending files and the clipboard". Pictures are PNG, JPEG or WebP up to 1 MB on the way; the phone shrinks larger ones. |
| **File transfer** | Enable the direction you need. To send from the phone, use Android Share and choose **PhoneLink**; to receive, send a small, non-private test file from the computer. Check the destination in `~/Downloads/Phone` on the computer or **Download/PhoneLink** on the phone. Computer-to-phone transfers also need the PC Wi-Fi Direct helper installed. The phone's **Transfers** screen can show or cancel active transfers. |
| **Computer controls** | Open **Remote control** on the phone. **Touchpad**, **Keyboard**, **Screen**, **Media**, and **Slides** use their matching tabs; first test pointer and typing in a harmless text editor, screen viewing with no private content visible, media with a disposable audio/video track, and slides with a test presentation. **Open URL on computer** sends a safe `https://` link to the computer browser. **Power** controls and **Custom commands** can cause significant changes on the computer: do not use restart, shut down, sign out, or an unfamiliar command as a test. Custom commands only work when configured on the computer in `~/.config/phone-notify/commands.json`. Remote desktop controls require a supported GNOME session. |
| **Phone controls** | **Share phone screen**: start a screen-sharing request from the computer and approve Android's screen-capture prompt on the phone. **Control phone from computer**: enable PhoneLink under Android Accessibility settings, then test touch or typing only on a harmless screen; without the `WRITE_SECURE_SETTINGS` grant the Android service stays enabled in system settings (PhoneLink blocks its own controls when the switch is off); with it, PhoneLink turns the service on only during a control session. **Ring phone remotely**: start ringing from the computer and use its stop control. **Control phone media**: play a test track and use the computer's media controls. **Open links on phone**: send a safe `https://` link from the computer and confirm Android opens it. **Share phone status**: check the computer's Phone section for battery, charging, and signal. |
| **History** | Turn on **Recently sent list**, send the test notification, and confirm it appears in the phone app's **Recently sent** section. Turn the switch off to hide the list and clear its recent entries. |

#### Test results so far

The Android debug build and installation succeeded. In the connected test setup, the app displayed **Connected**, and the active desktop receiver logged the expected notification after **Send test** was tapped. The other features require their matching real-world conditions above and have not all been exercised end to end.

## Sending files and the clipboard

| From | How |
|---|---|
| Phone → PC | Share any files or photos to **PhoneLink** ("Send to computer"). They arrive in `~/Downloads/Phone`. |
| PC → phone | **Send files** in the PhoneLink window, right-click → **Scripts → Send to phone** in Files, or `desktop/phone_send.py FILE...`. They arrive in **Download/PhoneLink** on the phone. |
| Continue | See "Continue on another device" below. |
| Clipboard | Copy text or a picture on one device and paste on the other. Phone → computer is automatic after the one-time setup below; without it, it works only while PhoneLink is open (or with **Send clipboard to computer** / the share sheet). Switch it off in the phone app. |

**One-time phone setup over USB** (Android 10+ hides copies from apps in the background):

```sh
adb shell pm grant com.notifybridge android.permission.READ_LOGS              # notice copies in any app
adb shell appops set com.notifybridge SYSTEM_ALERT_WINDOW allow               # read them without a tap
adb shell pm grant com.notifybridge android.permission.WRITE_SECURE_SETTINGS  # Accessibility only during control
adb shell cmd appops set com.notifybridge RECEIVE_SENSITIVE_NOTIFICATIONS allow   # one-time codes, Android 15 and newer
```

Open PhoneLink once afterwards; Android 13+ asks to allow log access (answer **Allow**; it asks again after a reboot or when the app is restarted). Android 12+ shows a short "PhoneLink pasted from your clipboard" note on each copy it sends.

Android 15 and newer hide notifications with one-time codes from apps, which then see "Sensitive notification content hidden" instead. The last command allows PhoneLink to see them; older versions don't have it and need nothing.

**Clipboard history.** The computer keeps the last 100 copied texts, encrypted, with the key in the desktop's own key store (GNOME Keyring, KWallet or KeePassXC on Linux; Windows' data protection on Windows). Without a key store nothing is kept. Passwords, keys and card numbers are never kept; codes and text that an app marked as private leave after 10 minutes. Pinned entries stay. The phone shows the same list and keeps an encrypted copy of it for when the computer is away; turn that off on the computer's **Super Clipboard** page.

**Payment apps ("risky app" warning).** UPI and banking apps warn about any app whose Accessibility service is on. With `WRITE_SECURE_SETTINGS` granted, PhoneLink turns its Accessibility service on only while the computer controls the phone (mirror with control, shared mouse) and turns it off 10 s after. Payment apps will still warn during a mirror or control session, and that warning is correct. Without that grant, the service stays on as long as you leave it on in Settings › Accessibility, so turn it off there when you aren't using control.

Like LocalSend, every file travels on a connection of its own, three at a time, so several files share the link's full speed and notifications never wait behind a big file.

## Continue on another device

- **From the phone:** Share, or select text, and choose **Continue on computer**. A link opens in the computer's browser, text goes to its clipboard, and a single picture or PDF opens when it arrives, if you turned that on for the phone on the computer's **Task Handoff** page.
- **From the computer:** copy a link, text, a picture or files, then press `Super+Alt+C` (GNOME) or `Win+Alt+C` (Windows), or use **Continue on phone** in the menus. On other desktops, give `desktop/phone_send.py --continue` a shortcut in the keyboard settings. Links open on the phone; a picture or PDF does too, if **Open what is continued here** is on in the phone app.

Only `http` and `https` links are opened, and the receiving side checks them again. Files open by themselves only one at a time and only if they really are a picture or a PDF. When Android doesn't let PhoneLink open a screen from the background, a notification offers it: tap to open.

## When Bluetooth isn't connected

The phone goes on by itself, at once: over the same Wi-Fi if the computer is there, else over the internet if you set that up. Bluetooth takes over again when it's back.

- **Once first over Bluetooth:** the phone gets its key for this computer that way. That happens by itself, once PhoneLink is 1.3.1 or newer on the computer and 1.7 or newer on the phone.
- Nothing to set up for Wi-Fi. A guest Wi-Fi often keeps devices apart; the phone's hotspot works. With a firewall on the computer, allow TCP ports 53318 and 53321.
- The Wi-Fi link is encrypted with that key, and whoever doesn't have it gets no answer. To turn it off: `"wifi_link": false` in `~/.config/phone-notify/settings.json`.
- **Lock PC on disconnect** still goes by Bluetooth: that tells whether you walked away.

## What the computer runs

The phone app fits itself to the computer: names of keys (⌘ Cmd and Option on GleamOS, ⊞ Win on Windows), a row of that system's own shortcuts, help and the setup guide. The computer says what it runs when it connects; you can also choose it under **Computer runs** on the app's home screen. With two systems on one computer, each keeps its own keys.

## GleamOS and other desktops without GNOME

PhoneLink runs on GleamOS (the Cutefish desktop) too. Notifications, codes, calls, files, clipboard, history, links, ringing, media, volume, locking the screen, and **touchpad, keyboard and screen from the phone** don't need GNOME.

- **Touchpad and keyboard** use a virtual mouse and keyboard. The .deb package, or `./setup.sh control` in the project folder, gives the person at the computer access to `/dev/uinput` for that, on computers without GNOME and on GleamOS. Any program that person runs can then do the same. Nothing is typed or clicked while the screen is locked.
- **Screen:** the first time you open **Screen** on the phone, the computer asks whether PhoneLink may show it. Click **Share**. It remembers that; if you stop the sharing on the computer, it asks again.

- **The icon in the top bar** (or tray, in KDE, Cinnamon and Xfce): click it for the same quick panel as in GNOME (battery, calls, tiles, media), right-click for a short menu. Turn it off under **Settings › Lock, battery and top bar**.

What does need GNOME:

- **The second screen.** Other desktops don't let PhoneLink add a monitor.
- **The touchpad gestures of Laptop Gestures**, made on the phone.
- **Hearing of each copy.** With automatic computer-to-phone clipboard sync on, PhoneLink looks at the clipboard every two seconds there instead, while a phone is connected and the screen is unlocked. Of several copies within two seconds only the last is sent.
- **The top-bar menu of the GNOME extension and its shortcuts.** Other desktops have an icon with the same panel (above). For "Continue on phone", give this command a shortcut in the keyboard settings: `python3 /usr/share/phonelink/desktop/phone_send.py --continue`.

GleamOS doesn't install a package's recommended packages. For everything optional too: `sudo apt install --install-recommends ./phonelink_*_all.deb`.

## Taskbar in Windows

PhoneLink's icon is next to the clock: click it for the quick panel (battery, calls, tiles, media), right-click for its menu. In Windows 11 PhoneLink takes it out from behind the arrow once; in Windows 10 drag it there. For a button on the taskbar too, open PhoneLink, right-click its button and choose **Pin to taskbar** (Windows lets no program do that itself). A right-click on that button sends files, shows the phone's screen or rings it.

## On the phone: fixing the connection, tiles and batteries

- **⋮ › Fix connection** finds out why the computer can't be reached over Bluetooth, and offers what helps.
- **Quick Settings tiles:** pull down Quick Settings, edit them, and add **Lock PC**, **Send clipboard** and **PC touchpad**.
- **Battery alerts:** each side says once when the other's battery is low (20%) or full. Both have a switch.

## Voice typing, sound, waking and the other system

These need PhoneLink 1.7 on the computer and phone app 1.11.

- **Voice typing:** Remote control → **🎤 Speak**, over the keys. The phone's own voice typing listens, and the words are typed on the computer.
- **The computer's sound on the phone:** Remote control → **Media → Listen here**. It plays on the phone or its headphones until you tap **Stop**, also with the screen off. It needs the same Wi-Fi (or Wi-Fi Direct) and doesn't go over the internet. The computer keeps playing too: mute it there if you don't want both. Privacy mode and turning Media off on the computer stop it.
- **Restart in the other system:** on a computer with Linux and Windows, Remote control → **Power → Restart in Windows** (or Linux). Set it up once in each system: PhoneLink → **Remote PC → From the phone**. It asks for your password or Windows' approval once. It needs UEFI, and it only changes the next start: after that the computer starts as usual.
- **Wake from sleep:** turn on **Wake from the phone** on the same page. On the phone, **Wake from sleep** then appears on the home page while the computer isn't connected. The phone must be on the network the computer sleeps in. It works from sleep, not when the computer is shut down, and not every network card or router supports it: with a cable it works most often.
- **Text from a picture:** share a picture to **Text from picture**, or use ⋮ in the app. Correct the text, then copy it or send it to the computer's clipboard. The picture is read on the phone and doesn't leave it. Only Latin letters.

## SMS chats on the computer

Needs PhoneLink 1.7 on the computer. The **Messages** page shows your phone's SMS chats: read them, search, answer, or write to a new number.

- It needs the second phone app, **NotifyBridge-messages.apk** from the [releases page](https://github.com/Htnameh50959/PhoneLink/releases). Install it over the normal one: your pairing and settings stay. Then allow **Messages** under **Computer access** in the app.
- **Why a second app:** in some countries, India among them, Google Play Protect can block apps from outside the Play Store that ask to read SMS. So the normal app doesn't ask. If Android refuses the second one, keep the normal app: everything else works the same.
- Only SMS text. Pictures (MMS) and RCS chats stay on the phone. Sending costs what your mobile plan charges.
- Nothing is kept on the computer. With **Share verification codes** turned off on the phone, messages with one-time codes are hidden here too.

## Names

- **⋮ › Rename computer** in the phone app: what the computer is called on the phone.
- **⋮ › Rename this phone**: what computers call the phone. A name you gave the phone on a computer stays there.
- **Files:** hold a received file in **Transfers** (or tap it in the history there) to rename it. Computer files are renamed from the phone too: hold one, then **Rename**.

## Calls on the computer

When the phone rings, the computer shows who's calling with **Answer** and **Decline**, and pauses any music or video playing on it; once you answer, the notification turns into **Hang up**, and playback resumes when the call is over. It works for phone calls and for calling apps like WhatsApp. The conversation itself stays on the phone. Turn it off with **Calls on computer** in the app; allow it to answer and end calls when asked, so the buttons work even when the dialer's notification has none.

## Notification actions and rules

When the phone and computer are connected, desktop notifications can open the original notification on the phone, dismiss it on both devices, and show canned replies or a reply box when the messaging app supports Android's inline-reply action. If a notification contains a web link, the desktop notification can open it in the computer's browser.

In the PhoneLink desktop window, **Notification settings** lets you:

- Allow only selected Android app package names (leave empty to allow all).
- Suppress notifications containing comma-separated keywords.
- Set quiet-hour start and end times in `HH:MM` using the computer's local clock; ranges that cross midnight work.
- Mute desktop notifications for one hour.
- Edit the comma-separated canned replies shown on actionable notifications.
- Optionally lock the computer five seconds after its Bluetooth link to the phone drops. This is off by default because a temporary radio interruption can also trigger it.

Settings are stored in `~/.config/phone-notify/settings.json`. Verification codes labelled as an OTP, 2FA, or verification/authentication code are copied to the computer clipboard for 60 seconds. PhoneLink clears the clipboard only if the code is still there, and redacts the detected code in its notification history. Automatic expiry requires `wl-copy` and `wl-paste` on Wayland or `xclip` on X11; if neither is available, PhoneLink logs that the code could not be copied safely.

The desktop window is one suite shell: a collapsible sidebar with **Home**, **Screen Mirroring**, **Screen Extension**, **File EasyShare**, **Super Clipboard**, **Task Handoff**, **Infinite Collaboration**, **Gallery**, **Camera & Mic**, **Calendar**, **Notifications**, **Remote PC**, **Media** and **Settings**, plus a dashboard that reports only what the phone actually sends. Shortcuts: `Alt+Left` back (or the arrow at the top left), `Ctrl+1` Home, `Ctrl+2` Files, `Ctrl+3` Notifications, `Ctrl+,` Settings, `Ctrl+P` pairing, `Ctrl+M` mirror, `F9` sidebar, `Ctrl+Q` quit. What is complete, partial and not implemented yet is listed in [docs/architecture-phase-1.md](docs/architecture-phase-1.md); pages for unfinished capabilities say so instead of showing sample data.

**File EasyShare and Gallery without a shared network.** On the same Wi-Fi (or the phone's hotspot) these pages talk to the phone over HTTP, as before. With no shared network, folder lists, thumbnails, the viewer's 1280-pixel preview, calendar, and new folder / rename / delete go over the Bluetooth link instead, so the computer stays on its own Wi-Fi. At most two requests are in flight at once, so the touchpad and calls keep working. File contents never go over Bluetooth: downloading or uploading a file starts Wi-Fi Direct, which briefly takes the computer off its Wi-Fi; the phone's hotspot must be off for that. Photo backup and other background sync still need a shared Wi-Fi. For testing, `"phone_api_force_tunnel": true` in `settings.json` uses Bluetooth even on a shared Wi-Fi.

**Computer files (phone app).** The mirror of File EasyShare: the phone browses this computer, starting in your home folder, and can go up to `/`. Folder listings travel over Bluetooth, so browsing works with no shared network. Tap a file to download it into the phone's `Download/PhoneLink`: it moves like any other transfer, on the same Wi-Fi, else over Wi-Fi Direct, and because the phone asked for it, the phone's Accept prompt is skipped. Long-press to select several files, rename or move to Trash. **Upload here** sends phone files into the folder on screen without the computer's Accept prompt. Changes (upload, new folder, rename, Trash) work only inside your home folder, and Trash uses `gio trash`, so nothing is deleted for good from the phone. Turn it off in **Remote PC → Computer files** (`settings.json` `remote.files`).

**Pairing and sessions.** The pairing QR code carries a 256-bit session key (`BTPAIR2|address|name|key|expiry`). On every connection the receiver sends an `auth_challenge` nonce and the phone answers with HMAC-SHA256 over `phonelink-auth-v1|nonce|address`; the receiver replies with its own proof, so both ends know the key. Replays are rejected and three wrong answers close the link. Phones paired with the older `BTPAIR|address|name` code (or pinned with `--trust`) keep working on address trust and are labelled "Address trust only" rather than shown as secure. The pairing dialog reports the real state — waiting, expired, or verified — by reading `trusted.json`, never optimistically.

**Discovery and reconnection.** While it runs, the receiver advertises `_phonelink._tcp` over Avahi with `bt=<this computer's Bluetooth address>` and `v=2`; the phone's **Add a computer → Find computers on this network** browses that record, and the desktop's **Scan network** lists the same services. **Devices** can make the adapter discoverable through BlueZ, list USB-attached phones through adb, and reconnect a phone on demand. Each connect, drop, rejection and handshake result is written to `~/.local/share/phone-notify/session-history.json`, and **Settings → Reconnects and rejected attempts** shows that ledger, so reconnection is observed rather than assumed.

**Device windows and mirroring.** **Open device** on Home (or **Open window** / double-click in **Devices**) opens a phone in its own resizable window with its battery, signal, measured link quality and round trip, its mirroring session, link history and every phone action; several can be open at once, they keep working with the main window closed, and a compact mode shrinks one to a small card. Phones are matched by Bluetooth address, so a window shows its phone as offline and picks it up again on reconnect. Each phone mirrors into its own window, and clicks in a window go to that phone. The mirror window can take screenshots (`Ctrl+S`, to `~/Pictures/PhoneLink`), record the phone's H.264 stream to MP4 without re-encoding (`~/Videos/PhoneLink`), freeze the picture, show live resolution / frame rate / bitrate, and go fullscreen (`F11`). Link quality needs the phone app built from this tree (it answers the receiver's pings); older apps show "Not measured". After updating the desktop files, restart the receiver once: `systemctl --user restart phone-notify`. Details: [docs/phase-4-device-windows.md](docs/phase-4-device-windows.md).

Use **Phone controls → Open a link on your phone** to open a link on the phone; use **Remote control → Power → Open a link** in the phone app to open a link on this computer. Links without a scheme are opened as HTTPS. Active file transfers can be cancelled from the desktop or the phone's Transfers screen.

PhoneLink can keep multiple phones connected; choose a phone in the desktop window before sending files or links. Image clipboard sync supports PNG, JPEG, and WebP images up to 1 MB and can be disabled in **Privacy & safety**. Interrupted file uploads resume from the received byte offset while both apps remain running and the active transfer session is still valid. On GNOME, `desktop/install.sh` installs and enables a PhoneLink top-bar icon with live receiver/phone status and grouped shortcuts for phone controls, transfers, notifications, clipboard, and desktop settings. Use the extension's **Preferences** to place its icon on the left, center beside the date, or right side of the top bar, and to choose which shortcuts the menu shows and in what order.

**Phone hotspot from the computer.** The **Hotspot** shortcut (also in the desktop window's phone menu) turns the phone's mobile hotspot on or off. On Android 11 to 15, allow **Rotate screen and hotspot** (Modify system settings) in **Computer access** on the phone; some phones then let PhoneLink switch it directly. Where Android refuses, and on Android 16 and newer, PhoneLink opens the hotspot settings and presses the switch, which needs **Control from computer** and an unlocked phone. Failing that, a notification on the phone opens those settings. Once the hotspot is on, the computer leaves the Wi-Fi it is on and joins the hotspot by itself, if it has joined that hotspot once before. This only happens when the hotspot was asked for from the computer.

## Controlling the computer from the phone

Open **PhoneLink → Remote control**. Like KDE Connect and Chrome Remote Desktop, with nothing extra to install on the PC:

| Tab | What it does |
|---|---|
| **Touchpad** | Move with one finger, tap to click, two-finger tap for right-click, two fingers to scroll, long-press (or tap then hold) to drag, pinch to zoom. With the **Laptop Gestures** extension on the PC, its touchpad gestures work here too (see below). **⌨ Keyboard** types on the PC; the key row has Esc, Tab, arrows, Ctrl/Alt/Shift/Super (tap once to hold for the next key, e.g. Ctrl then C) and more. |
| **Screen** | The PC's screen, live (over your Wi-Fi, or Wi-Fi Direct when there isn't one). Tap to click there, two-finger tap to right-click, long-press to drag, two fingers to scroll, pinch to zoom. **High speed** keeps the delay lowest while staying sharp; the overlay shows frames per second, bandwidth and how far behind the picture is. **⛶** goes full screen. |
| **Media** | Play/pause, next, previous and ±10 s for whatever is playing (browser, Spotify, VLC…), volume and mute, screen brightness. |
| **Slides** | A presentation clicker: Next, Previous, Start (F5), From here (Shift+F5), Black, End. Turn on **Motion pointer** and tilt the phone to move the computer pointer; tap again to stop. Choose Low, Medium, or High sensitivity; Medium is faster than before. The active pointer button lights up. The phone's volume buttons change slides too. |
| **Power** | Screen off / on in one button (only the display; music keeps playing, and the next touch or key from the phone also wakes it), lock, sleep, restart, shut down, sign out, and your own commands. |

**Laptop touchpad gestures.** When the Laptop Gestures GNOME extension is running, the phone's touchpad has the same edge slides, edge swipes and holds, corner taps, and three- to five-finger gestures, and they do whatever you set in that extension's settings. Thin lines on the touchpad mark the edges. For the corner gestures with Ctrl, Shift or Alt, tap that key in the key row first. Holding the **Left** button is the long press of the laptop's touchpad button. Two-finger rotate isn't available: GNOME's remote input has no such event. While the PC is locked, or without the extension, the touchpad works the plain way.

**Phone as webcam and microphone in Zoom, Meet and other apps.** On the PC, open **PhoneLink → Camera & Mic** and press **Turn on** under *Virtual camera* once (it asks for your password; kept after restarts). Then start the webcam and pick **PhoneLink Camera** as the camera in the other app. For the sound, pick **PhoneLink Microphone** as the microphone (no setup on the PC; the phone asks once for its microphone permission, and **Mic on / Mic off** on the same page or in the preview window mutes it). To use only one of them, choose **Camera only** or **Microphone only** under *Use*, on the same page or in the preview window's settings: the phone then leaves the other one off, and you can change it while it's running. Start the webcam first: apps list the camera and microphone only while it's running. The preview window can be minimised, but closing it stops the camera.

**Your own commands** live in `~/.config/phone-notify/commands.json` (made with two examples the first time):

```json
[
  {"name": "Open home folder", "command": "xdg-open ~"},
  {"name": "Mute microphone", "command": "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle"}
]
```

Only commands written in that file can run. While the phone is in control, GNOME shows its screen-sharing indicator in the top bar; it closes when you leave Remote PC on the phone, or three minutes after the last touch if the phone went out of range. Control uses GNOME's own remote-desktop interface (Mutter), so it needs GNOME on Wayland or X11. The screen view shows the main monitor.

## How it works

1. The PC receiver registers a Bluetooth service (RFCOMM) with BlueZ, so the phone can find it by its ID.
2. The phone app listens for notifications and sends each one to the PC over that connection.
3. The PC shows it with `notify-send`, so it looks like any other desktop notification.
4. If the PC is off or out of range, the phone keeps up to 200 notifications and retries every 30 seconds.
5. The phone keeps the Bluetooth link open (reconnecting with a growing pause while the PC is away) so the PC can reach it too.
6. For files, the PC starts a private Wi-Fi Direct group through the helper (`desktop/p2p_helper.py`, run as root by `notifybridge-p2p.service`) and sends its name, password and a one-time token to the phone over Bluetooth. The phone joins without a prompt (Android 10+) and connects to `192.168.49.1`. The PC closes the group after two idle minutes.

Every notification is also saved on the PC in `~/.local/share/phone-notify/notifications.jsonl`.

## Options

- Ongoing notifications (music, downloads) are skipped by default. A switch in the app turns them on.
- Run the receiver by hand, without the background service:

  ```sh
  python3 desktop/phone_notify_receiver.py
  ```

  `--no-popup` only prints and logs notifications. `--channel N` listens on a different Bluetooth channel (default 22).

## If it isn't working

**The test message doesn't arrive.**
- Check the receiver is running: `systemctl --user status phone-notify.service`. Start it with `systemctl --user start phone-notify.service`, or open **PhoneLink** and turn it on.
- Check that Bluetooth is on on both and that they're paired.
- In the app, choose the PC again from the list of paired devices.

**"PhoneLink" isn't in the app menu.** The receiver isn't installed. Run `desktop/install.sh` from the cloned folder.

**See what the receiver is doing:**

```sh
journalctl --user -u phone-notify.service -f
```

**The phone app rests when no computer is near, like headphones.** About 90 seconds after the computer is gone it closes completely, and the computer wakes it over Bluetooth when it is back. Any computer you linked before can wake it, not only the chosen one; it then switches to that computer. After **Disconnect** it stays away. Opening the app, sharing to it or a file you send wakes it too. This needs PhoneLink 1.4 on the computer; with an older one the app keeps waiting in the background as before.

**Files or notifications don't arrive while the phone app is closed (vivo, Xiaomi, Oppo, Samsung…).** The phone is closing the app to save battery. In PhoneLink's **Setup**, allow **Work with the app closed**. On these phones also allow **Autostart** and background activity for PhoneLink in the phone's own settings. While it waits for the computer, PhoneLink keeps a "Waiting for …" notice: that is what lets it stay ready.

**Notifications while connected over the internet.** They stay off the internet and arrive once Bluetooth or the same Wi-Fi is back (the newest 200).

**The phone talks to one computer at a time.** Notifications and files go to the computer chosen in the app; use **Switch** to change it.

**Notifications from one app are missing.** Ongoing ones (music, downloads, navigation) are skipped unless you turn them on in the app.

## Uninstall

Unlocking the computer from the phone was removed in 1.3.1. If you had set it up at the login screen, take it away with `sudo bash desktop/login/uninstall.sh` (.deb: `sudo bash /usr/share/phonelink/desktop/login/uninstall.sh`).

On the PC:

```sh
desktop/uninstall.sh
```

Your saved notifications in `~/.local/share/phone-notify` are kept; delete that folder to remove them. On the phone, uninstall **PhoneLink** like any app.

To remove the Wi-Fi Direct helper:

```sh
sudo systemctl disable --now notifybridge-p2p.service
sudo rm -r /etc/systemd/system/notifybridge-p2p.service /usr/local/lib/notifybridge
```

## Privacy

Notifications, files, the clipboard and remote control go straight between your phone and your PC, over Bluetooth, your own Wi-Fi or a private Wi-Fi Direct link. Nothing goes over the internet unless you set up internet access, and then it is encrypted between the two. Pointer, keys and commands only come over the paired Bluetooth link or a link encrypted with the key given over it. The screen is only sent to a request carrying a one-time token the phone sent over that link first. Two things on the phone use Google's own services: **Speak** is the phone's voice typing, which may send your voice to its maker, and **Text from a picture** is read on the phone by Google's ML Kit, which may report to Google how it runs, not the picture. "Wake from sleep" is a plain signal on the local network with the computer's network address in it. The Wi-Fi Direct link uses WPA2 with a fresh password each time, and the PC only accepts connections carrying the one-time token it sent over Bluetooth.

## Rebuild the phone app

Needs the Android SDK and JDK 17 or newer.

```sh
cd android
./gradlew assembleDebug
```

## License

GPL-2.0-or-later. See [LICENSE](LICENSE).
