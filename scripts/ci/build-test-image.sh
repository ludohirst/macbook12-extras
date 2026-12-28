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
WORKDIR /
COPY copr.py copr_repo.py /scripts/ci/
ENTRYPOINT ["python3", "-m", "scripts.ci.copr"]
DOCKER
        exit 0
        ;;
    source-check) exec scripts/ci/driver-sources.sh image ;;
    integration) ;;
    *) echo "Usage: $0 {source-check|integration|copr}" >&2; exit 2 ;;
esac

context=$(mktemp -d)
trap 'rm -rf -- "$context"' EXIT
python3 scripts/ci/packages.py --integration-dependencies > "$context/dependencies.txt"

"$engine" build --tag macbook12-integration -f - "$context" <<'DOCKER'
FROM macbook12-fedora45
COPY dependencies.txt /tmp/dependencies.txt
RUN dnf -y --setopt=install_weak_deps=False install createrepo_c diffutils $(cat /tmp/dependencies.txt)
DOCKER
