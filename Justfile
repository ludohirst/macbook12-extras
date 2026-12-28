set positional-arguments
set shell := ["bash", "-euo", "pipefail", "-c"]

[private]
default:
    @just --list

# List packages and RPMs
packages:
    @python3 scripts/ci/packages.py

# Run offline checks
check:
    python3 -m unittest discover -s tests
    bash tests/kernel-selection.sh
    bash tests/kernel-cache.sh
    bash tests/just.sh
    bash tests/diagnostics.sh
    bash tests/first-install-dracut.sh
    @ids=$(python3 scripts/ci/packages.py --ids); for id in $ids; do bash "tests/$id/build-target.sh"; done

# Check workflows, Git history and package files
audit:
    @scripts/ci/audit.sh

# Scan CI images for vulnerabilities
scan-images:
    @scripts/ci/scan-images.sh

# Build source and binary RPMs
build package mode="stable":
    @scripts/build/fedora45.sh build "$1" "$2"

# Test a package and its rollback
test package mode="stable":
    @scripts/build/fedora45.sh test "$1" "$2"

# Test all packages separately and together
test-all mode="stable":
    @scripts/build/fedora45.sh test-all "$1"

# Test against the latest kernel in updates-testing
test-testing-kernel:
    @just test-all testing

# Preview upstream audio changes
check-audio:
    #!/usr/bin/env bash
    set -euo pipefail
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    cp -a packages/audio "$work/"
    bash scripts/upstream/audio.sh "$work/audio"
    diff -ru packages/audio "$work/audio" || test "$?" = 1

# Compare Wi-Fi and audio headers with Fedora's latest stable kernel
check-wifi:
    @scripts/ci/driver-sources.sh preview-wifi
