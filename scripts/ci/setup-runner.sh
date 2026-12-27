#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Use Ubuntu's Python so it can import the distro RPM and YAML bindings.
set -euo pipefail
echo /usr/bin >> "$GITHUB_PATH"
deps=()
/usr/bin/python3 -c 'import yaml' 2>/dev/null || deps+=(python3-yaml)
if [[ ${1:-} != minimal ]]; then
    /usr/bin/python3 -c 'import rpm' 2>/dev/null || deps+=(python3-rpm)
    command -v just >/dev/null || deps+=(just)
    command -v openssl >/dev/null || deps+=(openssl)
fi
if (( ${#deps[@]} )); then
    sudo apt-get -q update
    sudo apt-get -qy install --no-install-recommends "${deps[@]}"
fi
