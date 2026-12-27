#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
engine=${CONTAINER_ENGINE:-docker}
"$engine" build --pull --tag macbook12-audit containers/audit
audit=("$engine" run --rm --network none --read-only --cap-drop ALL
       --user "$(id -u):$(id -g)" --security-opt=no-new-privileges
       --tmpfs /tmp:rw,noexec,nosuid,size=128m -e HOME=/tmp)
flags=(--config=/audit/.gitleaks.toml --redact=100 --ignore-gitleaks-allow --no-banner)
if (( $# )); then
    exec "${audit[@]}" -v "$1:/sources:ro,z" -v "$PWD/.gitleaks.toml:/audit/.gitleaks.toml:ro,z" \
        macbook12-audit gitleaks dir "${flags[@]}" --max-archive-depth=2 /sources
fi
audit+=(-v "$PWD:/audit:ro" -w /audit macbook12-audit)
"${audit[@]}" zizmor --offline --collect=all --format github /audit/.github
"${audit[@]}" gitleaks git "${flags[@]}" --log-opts="-m HEAD" .
"${audit[@]}" gitleaks dir "${flags[@]}" --max-archive-depth=2 packages
