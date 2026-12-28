#!/usr/bin/env bash
# Builds the virtual camera (camera.cpp) for 64-bit Windows into src/PhoneLink/native, from which the app installs it.
# Needs Zig (ziglang.org, or: pip install ziglang): ZIG=/path/to/zig camera/build.sh
set -euo pipefail
cd "$(dirname "$0")"
${ZIG:-zig} c++ -target x86_64-windows-gnu -shared -O2 -s -fno-exceptions -fno-rtti -fno-sanitize=all -Wno-unused-value \
  -o ../src/PhoneLink/native/PhoneLinkCamera.dll camera.cpp camera.def -lole32 -loleaut32 -ladvapi32 -luser32 -lstrmiids -luuid
rm -f ../src/PhoneLink/native/*.lib ../src/PhoneLink/native/*.pdb
ls -l ../src/PhoneLink/native/PhoneLinkCamera.dll
