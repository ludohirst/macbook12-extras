#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
engine=${CONTAINER_ENGINE:-docker}
case ${1:-} in
    copr)
        "$engine" build --tag macbook12-copr -f - scripts/ci <<'DOCKER'
FROM macbook12-fedora45
RUN dnf -y --setopt=install_weak_deps=False install copr-cli python3-rpm python3-requests
COPY copr.py /copr.py
ENTRYPOINT ["python3", "/copr.py"]
DOCKER
        exit 0
        ;;
    source-check)
        "$engine" build --tag macbook12-source-check -f - containers/fedora45 <<'DOCKER'
FROM macbook12-fedora45
RUN dnf -y --setopt=install_weak_deps=False install cpio xz tar diffutils grep git-core gawk
DOCKER
        exit 0
        ;;
    integration) ;;
    *) echo "Usage: $0 {source-check|integration|copr}" >&2; exit 2 ;;
esac

context=$(mktemp -d)
trap 'rm -rf -- "$context"' EXIT
python3 scripts/ci/packages.py --integration > "$context/plan"
# The disposable online stage only sees the inventory and Fedora dependencies.
while read -r id kind _; do
    if [[ $kind == akmod ]]; then
        printf '%s\n' akmods kmod kmodtool gcc make elfutils-libelf-devel patch
    fi
    if [[ -f tests/$id/dependencies.txt ]]; then
        awk 'NF { print }' "tests/$id/dependencies.txt"
    fi
done < "$context/plan" | sort -u > "$context/dependencies.txt"

"$engine" build --tag macbook12-integration -f - "$context" <<'DOCKER'
FROM macbook12-fedora45
COPY dependencies.txt /tmp/dependencies.txt
RUN dnf -y --setopt=install_weak_deps=False install createrepo_c diffutils $(cat /tmp/dependencies.txt)
COPY plan /integration.plan
DOCKER
