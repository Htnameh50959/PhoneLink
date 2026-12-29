#!/usr/bin/env bash
# Installs an update of the phonelink package. PhoneLink runs it (updates.py), as root:
#   install-update.sh FILE.deb SHA256
set -euo pipefail

# All in a function: bash has then read the whole file before the update replaces it.
main() {
    [[ $EUID -eq 0 && $# -eq 2 ]] || { echo "PhoneLink runs this itself" >&2; exit 1; }
    local dir new old
    dir="$(mktemp -d)"
    trap "rm -rf '$dir'" EXIT
    chmod 755 "$dir"                        # apt reads it as its own user
    # A copy nobody else can change between checking and installing
    install -m 644 "$1" "$dir/phonelink.deb"
    sha256sum --status -c <<<"$2  $dir/phonelink.deb" || { echo "The download is damaged" >&2; exit 1; }
    [[ "$(dpkg-deb -f "$dir/phonelink.deb" Package)" == phonelink ]] || { echo "This isn't PhoneLink" >&2; exit 1; }
    new="$(dpkg-deb -f "$dir/phonelink.deb" Version)"
    old="$(dpkg-query -W -f='${Version}' phonelink)"
    dpkg --compare-versions "$new" gt "$old" || { echo "$old is installed already" >&2; exit 1; }
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=120 install -y "$dir/phonelink.deb"
}
main "$@"; exit
