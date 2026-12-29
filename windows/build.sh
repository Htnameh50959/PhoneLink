#!/usr/bin/env bash
# Builds dist/PhoneLink.exe and its installer, dist/PhoneLink-Setup.exe. Works on Linux and on Windows (Git Bash).
# Needs the .NET 10 SDK, and NSIS 3 for the installer.
set -euo pipefail
cd "$(dirname "$0")"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
DOTNET=$(command -v dotnet || echo "$HOME/.dotnet/dotnet")
if [ ! -f third_party/ffmpeg.exe.gz ]; then      # 39 MB, so it is on the release page and not in git
  curl -fL --retry 3 -o third_party/ffmpeg.tmp https://github.com/Htnameh50959/tv-cast/releases/download/windows-v1.0.0/ffmpeg.exe.gz
  echo "98daee51ed19249c10beec8757527afc2673e6cf68de46e832d13a689b21b4ba  third_party/ffmpeg.tmp" | sha256sum -c -
  mv third_party/ffmpeg.tmp third_party/ffmpeg.exe.gz
fi
mkdir -p dist
"$DOTNET" publish src/PhoneLink/PhoneLink.csproj -c Release -v q -o src/PhoneLink/bin/publish
cp src/PhoneLink/bin/publish/PhoneLink.exe dist/
MAKENSIS=$(command -v makensis || echo "/c/Program Files (x86)/NSIS/makensis.exe")
if [ -x "$MAKENSIS" ]; then
  version=$(sed -n 's:.*<Version>\(.*\)</Version>.*:\1:p' Directory.Build.props)
  (cd installer && "$MAKENSIS" -V2 -WX "-DVERSION=$version" "-DSIZE_KB=$(($(wc -c < ../dist/PhoneLink.exe) / 1024))" PhoneLink.nsi)
else
  echo "NSIS isn't installed, so there is no PhoneLink-Setup.exe (Ubuntu: sudo apt install nsis)"
fi
ls -lh dist
