#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
archive=packages/audio/src/driver.tar.gz
directory=/usr/share/wireplumber/wireplumber.conf.d
mapfile -t configs < <(tar -tzf "$archive" --wildcards --no-wildcards-match-slash \
    'macbook12-audio-driver-*/contrib/wireplumber/wireplumber.conf.d/*.conf')
(( ${#configs[@]} > 0 ))
for entry in "${configs[@]}"; do
    file=$directory/${entry##*/}
    case "$1" in
        installed)
            [[ $(rpm -qf --qf '%{NAME}' "$file") == macbook12-audio ]]
            tar -xOzf "$archive" -- "$entry" | cmp - "$file"
            spa-json-dump "$file" >/dev/null
            ;;
        removed) [[ ! -e $file && ! -L $file ]] ;;
        *) exit 2 ;;
    esac
done
