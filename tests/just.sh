#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work"/{scripts/{build,ci,upstream},containers/fedora45,dist/targets,packages/audio/src,tests/audio}
cp Justfile "$work/"
cp scripts/build/{fedora45.sh,kernel-cache.sh,target.sh} "$work/scripts/build/"
cp scripts/ci/{audit.sh,packages.py,run-integration.sh,build-test-image.sh,integration.sh} "$work/scripts/ci/"
cp containers/fedora45/Dockerfile "$work/containers/fedora45/"
cd "$work"
export XDG_RUNTIME_DIR="$work"

printf '%s\n' 7.2.11-300.fc45.x86_64 7.3.11-300.fc45.x86_64 > dist/targets/kernels.txt
original=$(scripts/build/fedora45.sh key)
[[ $original =~ ^kernel-rpms-fc45-x86_64-[0-9a-f]{64}$ ]]
pair=$(paste -sd ' ' dist/targets/kernels.txt)
tr ' ' '\n' <<< "$pair" > dist/targets/kernels.txt
test "$(scripts/build/fedora45.sh key)" = "$original"
sed -i 's/7.3.11/7.3.12/' dist/targets/kernels.txt
test "$(scripts/build/fedora45.sh key)" != "$original"

cat > .packit.yaml <<'YAML'
packages:
  audio: {paths: [packages/audio], downstream_package_name: example-kmod, env: {MODULE_NAME: sample}}
YAML
touch packages/audio/example-kmod.spec tests/audio/build-target.sh
echo original > packages/audio/src/sources.lock
echo 'echo updated > "$1/src/sources.lock"' > scripts/upstream/audio.sh
just check-audio > preview
grep -qx '+updated' preview
grep -qx original packages/audio/src/sources.lock
cat > scripts/ci/driver-sources.sh <<'SH'
#!/usr/bin/env bash
[[ $1 == audio ]] || exit 1
printf '%s\n' "$PWD/driver.tar.gz" "$PWD/linux-hda.tar.xz"
SH
chmod +x scripts/ci/driver-sources.sh
touch driver.tar.gz linux-hda.tar.xz

# Ordinary RPMs need no kernel cache.
mkdir -p packages/profiles/src tests/profiles
echo '  profiles: {paths: [packages/profiles], downstream_package_name: profiles}' >> .packit.yaml
printf 'BuildArch: noarch\n%%files\n' > packages/profiles/profiles.spec
touch tests/profiles/{dependencies.txt,build-target.sh,install.sh}
cat > engine <<'SH'
#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> calls
for mount; do
    if [[ $mount == *:/project/packages/audio:ro,z ]]; then
        src="${mount%:/project/packages/audio:ro,z}/src"
        [[ -f $src/driver.tar.gz && -f $src/linux-hda.tar.xz ]]
    elif [[ $mount == *:/sources:ro,z ]]; then
        src=${mount%:/sources:ro,z}
        [[ -f $src/driver.tar.gz && -f $src/linux-hda.tar.xz ]]
    elif [[ $mount == *:/integration.plan:ro,z ]]; then
        plan=${mount%:/integration.plan:ro,z}
        [[ -s $plan && ! -L $plan ]]
        cp "$plan" plan
        dirname "$plan" > plan-dir
    fi
done
if [[ $* == *select-test-kernels.sh* ]]; then
    printf '%s\n' 7.2.11-300.fc45.x86_64 7.3.11-300.fc45.x86_64
fi
if [[ $1 == build && $3 == macbook12-integration ]]; then
    context=${!#}
    [[ $(ls -A "$context") == dependencies.txt && $(cat) != *plan* ]]
    cp "$context/dependencies.txt" .
    echo "$context" > context-dir
fi
SH
chmod +x engine
export CONTAINER_ENGINE="$work/engine" GITHUB_SHA=test
unset GITHUB_ACTIONS RPM_BUILDERS
just test profiles
test "$(wc -l < calls)" -eq 4
grep -qx 'build --pull --tag macbook12-mock containers/mock' calls
grep -qx 'build --pull --tag macbook12-packit containers/packit' calls
grep -q '^run --rm --network none .*--cap-drop ALL .*macbook12-packit /project/scripts/build/packit.sh' calls
grep -q 'macbook12-mock /project/scripts/build/run-build.sh test' calls
if grep -Eq 'kernel-cache|/targets|select-test-kernels' calls; then exit 1; fi

: > calls
packit=ghcr.io/ludohirst/macbook12-extras/packit@sha256:$(printf 'a%.0s' {1..64})
mock=ghcr.io/ludohirst/macbook12-extras/mock@sha256:$(printf 'b%.0s' {1..64})
RPM_BUILDERS="$packit $mock" just test profiles
grep -Fq "$packit /project/scripts/build/packit.sh" calls
grep -Fq "$mock /project/scripts/build/run-build.sh test" calls
if grep -Eq '^build .*containers/(packit|mock)' calls; then exit 1; fi
: > calls
if RPM_BUILDERS="$packit mock:latest" just test profiles 2>/dev/null; then exit 1; fi
test ! -s calls

# New packages should join the integration test automatically.
cat >> .packit.yaml <<'YAML'
  next: {paths: [packages/next], downstream_package_name: new-driver-kmod, env: {MODULE_NAME: sample2}}
  extras: {paths: [packages/extras], downstream_package_name: extras}
YAML
mkdir -p packages/{next,extras}/src tests/{next,extras}
touch packages/next/{new-driver-kmod.spec,src/sources.lock} tests/next/build-target.sh
printf '%%files -n first-fix\n%%files -n second-fix\n' > packages/extras/extras.spec
touch tests/extras/{build-target,install}.sh
echo profile-dependency > tests/profiles/dependencies.txt
echo extras-dependency > tests/extras/dependencies.txt
echo driver-dependency > tests/next/dependencies.txt
: > calls
GITHUB_EVENT_NAME=pull_request just test-all testing
if grep -q 'AKMOD_CHECK=pr' calls; then exit 1; fi
test ! -e packages/audio/src/driver.tar.gz
test ! -e packages/audio/src/linux-hda.tar.xz
test "$(grep -c 'select-test-kernels.sh --testing' calls)" -eq 1
test "$(grep -c 'kernel-cache.sh fetch' calls)" -eq 1
test "$(grep -c 'run-build.sh test' calls)" -eq 4
test "$(grep -c '/packit.sh' calls)" -eq 4
grep -q '^run --rm --network none --read-only .*:/sources:ro,z .*gitleaks dir .*--max-archive-depth=2 /sources' calls
test "$(grep -c '/kernel-cache:ro .*run-build.sh test' calls)" -eq 2
diff -u - plan <<'PLAN'
audio akmod x86_64 akmod-example example kmod-example
profiles rpm noarch profiles
next akmod x86_64 akmod-new-driver new-driver kmod-new-driver
extras rpm x86_64 first-fix second-fix
PLAN
diff -u <(printf '%s\n' akmods driver-dependency elfutils-libelf-devel extras-dependency gcc kmod kmodtool \
    make patch profile-dependency) dependencies.txt
grep -q '^run --rm --network none .*:/artifacts:ro,z .*:/integration.plan:ro,z .*macbook12-integration' calls
test ! -e "$(<plan-dir)"
test ! -e "$(<context-dir)"

for event in pull_request push schedule workflow_dispatch; do
    : > calls
    mkdir "$work/$event"
    GITHUB_ACTIONS=true GITHUB_EVENT_NAME="$event" BATCH_OUTPUT="$work/$event" \
        scripts/build/fedora45.sh test next
    if [[ $event == pull_request ]]; then
        grep -q '^run --rm --privileged .*--env AKMOD_CHECK=pr .*run-build.sh test' calls
    elif grep -q 'AKMOD_CHECK=pr' calls; then
        exit 1
    fi
done

# Building the image only needs the registered package kinds and dependencies.
sed -i -E '/^  (audio|next|extras):/d' .packit.yaml
mv packages/{audio,next,extras} .
mv packages/profiles/profiles.spec .
scripts/ci/build-test-image.sh integration
diff -u tests/profiles/dependencies.txt dependencies.txt
printf '%%files -n changed-profile\n' > packages/profiles/profiles.spec
scripts/ci/run-integration.sh dist
grep -Fxq 'profiles rpm x86_64 changed-profile' plan
diff -u tests/profiles/dependencies.txt dependencies.txt
mv tests/profiles/dependencies.txt original-deps
ln -s "$work/original-deps" tests/profiles/dependencies.txt
if scripts/ci/build-test-image.sh integration 2>/dev/null; then exit 1; fi
printf 'Just recipe checks passed.\n'
