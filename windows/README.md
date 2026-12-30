# PhoneLink for Windows

Phone notifications, calls, clipboard, files, photos, calendar, both screens, the phone as a webcam or second screen, and one mouse and keyboard for both. It looks and works like the Linux version, with the same phone app.

**Download `PhoneLink-Setup.exe` from the [releases page](https://github.com/Htnameh50959/PhoneLink/releases)** and open it. It installs PhoneLink for your Windows account and puts it in the Start menu. Windows asks once for an administrator, to let the phone through the firewall; untick that choice if you can't agree to it. Remove PhoneLink under **Settings → Apps**. Windows 10 (2004) or 11, 64-bit.

This is a test version: its pairing and file transfer are tested with a simulated phone, the app itself not yet on a Windows PC.

## First start

* Windows warns about programs without a paid signature: **More info → Run anyway**.
* The firewall asks once. Allow **private networks**, or files and screens can't get through (port 53318).
* Install `NotifyBridge.apk` on the phone.
* Choose **Pair a device** on the PC and scan it with PhoneLink on the phone (**Add a computer → Scan a computer QR code**). For the first pairing, keep Windows' Bluetooth settings open.
* Settings and a log are in `%LOCALAPPDATA%\PhoneLink`.

## What needs something extra

Windows lets no ordinary program add these, so they need a one-time step:

* **Phone as webcam**: turn on the virtual camera on the Camera & Mic page. Windows asks for approval, because PhoneLink puts a small camera DLL ([source](camera/camera.cpp)) into `Program Files\PhoneLink`. 64-bit desktop apps and browsers see it; the Windows Camera app doesn't.
* **Phone as microphone**: a virtual audio cable, such as [VB-CABLE](https://vb-audio.com/Cable/).
* **Phone as second screen**: a virtual display driver, such as [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver/releases). The Screen Extension page then finds it.
* **The phone app rests** while this PC isn't there, and starts when the PC calls it over Bluetooth. That begins once a call has reached the phone.
* **Connecting over the internet**: a free Cloudflare account and Node.js; Settings → Internet access → Set up.

## Not in the Windows version

Unlocking the PC from the phone. That needs a credential provider, a part that runs inside Windows' sign-in screen.

## Building

Needs the .NET 10 SDK and [NSIS](https://nsis.sourceforge.io) 3, on Linux or Windows: `./build.sh`. The installer is `installer/PhoneLink.nsi`; the `windows` workflow installs, updates and removes it on a Windows machine.

    dotnet run -c Release --project tests/PhoneLink.Tests -- unit

`tests/PhoneLink.Tests/phone_test.py` plays the phone with the Linux version's own code. `PHONELINK_TEST_PORT=54401` makes `PhoneLink.exe` listen on that port of the PC itself instead of Bluetooth, for testing.

The virtual camera is built separately, with [Zig](https://ziglang.org) as the C++ compiler: `camera/build.sh`. The result is in `src/PhoneLink/native`. `tools/icons.py` makes `icons.txt` from the GNOME icons.

## Icons

From the [Adwaita icon theme](https://gitlab.gnome.org/GNOME/adwaita-icon-theme) by the GNOME Project ([licence](third_party/adwaita-icons-LICENSE.txt)).

## FFmpeg

`PhoneLink.exe` contains the unmodified FFmpeg 9.1 "essentials" build from [gyan.dev](https://github.com/GyanD/codexffmpeg/releases/tag/9.1) as a separate program, under the GPL v3 ([licence](third_party/ffmpeg-LICENSE.txt)). Its source: <https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz>, and the libraries in it are listed on the build's page. If you pass the program on, include the licence and these links.

Notifications from the phone appear on the [island](https://github.com/Htnameh50959/CustomIsland-for-laptop) when it is running (1.1.1 or newer). Without it they are normal Windows notifications, with a reply box and buttons, and stay in the notification centre. To silence them, use *Settings > System > Notifications > PhoneLink*.
