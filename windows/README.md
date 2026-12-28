# PhoneLink for Windows

Phone notifications, calls, clipboard, files, touchpad and keyboard, and both screens. It works with the same phone app as the Linux version.

**Download `PhoneLink.exe` from the [releases page](https://github.com/Htnameh50959/PhoneLink/releases)** and start it. Nothing to install. Windows 10 (2004) or 11, 64-bit.

This is a first version: it has been tested with Wine on Linux, not yet on a Windows PC.

## First start

* Windows warns about programs without a paid signature: **More info → Run anyway**.
* The firewall asks once. Allow **private networks**, or files and screens can't get through (port 53318).
* Install `NotifyBridge.apk` on the phone.
* Open **Pairing → Show pairing code** on the PC and scan it with PhoneLink on the phone (**Add a computer → Scan a computer QR code**). For the first pairing, keep Windows' Bluetooth settings open.
* Settings and a log are in `%LOCALAPPDATA%\PhoneLink`.

## Not in the Windows version

Phone as webcam or microphone, extra screen, shared mouse, connecting over the internet, Wi-Fi Direct, touchpad gestures, photo backup, calendar and unlocking the PC. Files and screens need the phone and the PC on the same network; the phone's hotspot works.

## Building

Needs the .NET 10 SDK, on Linux or Windows: `./build.sh`

    dotnet run -c Release --project tests/PhoneLink.Tests -- unit

`tests/PhoneLink.Tests/phone_test.py` plays the phone with the Linux version's own code. `PHONELINK_TEST_PORT=54401` makes `PhoneLink.exe` listen on that port of the PC itself instead of Bluetooth, for testing.

## FFmpeg

`PhoneLink.exe` contains the unmodified FFmpeg 9.1 "essentials" build from [gyan.dev](https://github.com/GyanD/codexffmpeg/releases/tag/9.1) as a separate program, under the GPL v3 ([licence](third_party/ffmpeg-LICENSE.txt)). Its source: <https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz>, and the libraries in it are listed on the build's page. If you pass the program on, include the licence and these links.
