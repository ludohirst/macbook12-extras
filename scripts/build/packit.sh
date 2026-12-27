#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail

# Packit needs a writable Git working tree, without any checkout credentials.
cd "$(mktemp -d)"
git init -q -b main
cp -r /project/{.packit.yaml,scripts,packages} .
packit config validate --offline
packit srpm --preserve-spec --package "$PACKAGE_ID"
mv -- *.src.rpm /srpm/
