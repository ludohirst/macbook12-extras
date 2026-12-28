#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail

# Packit expects the sources beside the spec and Source0 on the last line.
cp src/* .
if grep -Eq '^Source[0-9]+:[[:space:]]+first-install-dracut\.sh$' ./*.spec; then
    cp ../../scripts/build/first-install-dracut.sh .
fi
if [[ $PACKIT_CONFIG_PACKAGE_NAME == audio && ! -f src/driver.tar.gz && ! -f src/linux-hda.tar.xz ]]; then
    ../../scripts/upstream/audio-sources.sh prepare .
elif [[ $PACKIT_CONFIG_PACKAGE_NAME == wifi && ! -f src/brcmfmac.tar.xz ]]; then
    ../../scripts/upstream/wifi.sh prepare .
fi
if [[ -f src/sources.lock ]]; then
    sha256sum --check --strict src/sources.lock >&2
fi
awk '$1 == "Source0:" {print $2}' ./*.spec
