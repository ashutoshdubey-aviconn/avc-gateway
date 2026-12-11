#!/bin/sh
# Build the gateway release tarballs from a git commit or tag. Run on the
# build machine (laptop), not on a gateway.
#
#   sh deploy/gateway/build-release.sh            # HEAD
#   sh deploy/gateway/build-release.sh v1.0.0     # a tag or commit
#
# Makes, in dist/:
#   gateway-<version>-aarch64.tar.gz   ODROID-N2+  (Ubuntu 22.04)
#   gateway-<version>-armv7.tar.gz     ODROID-XU4 / C1+ (Ubuntu 16.04-20.04)
#   and a .sha256 file next to each.
#
# Each tarball holds the code and venv/: a portable CPython (needs only
# glibc >= 2.17) with every package already installed, so the gateway's
# own Ubuntu Python is never used and nothing is downloaded on the gateway.
# Only committed code goes in; uncommitted changes are left out.
set -eu

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$ROOT/deploy/gateway/runtime.lock"
REF=${1:-HEAD}
OUT=${OUT:-$ROOT/dist}
CACHE=${CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/gateway-build}
# Any Python with pip >= 23; it only fetches wheels for the target.
HOSTPY=${HOSTPY:-$ROOT/venv/bin/python}
[ -x "$HOSTPY" ] || HOSTPY=python3

cd "$ROOT"
COMMIT=$(git rev-parse --verify "$REF^{commit}")
VERSION=$(git describe --tags --match "v[0-9]*" "$COMMIT" 2>/dev/null || echo "0.0.0-g$(git rev-parse --short "$COMMIT")")
VERSION=$(echo "$VERSION" | tr "/" "-")
# Previous release: the last v* tag before this one (before COMMIT^ if COMMIT is a tag).
if git describe --exact-match --tags --match "v[0-9]*" "$COMMIT" >/dev/null 2>&1; then
    PREV=$(git describe --tags --abbrev=0 --match "v[0-9]*" "$COMMIT^" 2>/dev/null || true)
else
    PREV=$(git describe --tags --abbrev=0 --match "v[0-9]*" "$COMMIT" 2>/dev/null || true)
fi
if [ "$REF" = HEAD ] && [ -n "$(git status --porcelain -- manage.py warehouse wareApp deploy/gateway requirements-gateway.txt)" ]; then
    echo "note: uncommitted changes are NOT in this build (built from $COMMIT)" >&2
fi

# Files that go to a gateway: the app and its deploy scripts. No tests,
# docs, Docker files or dev settings.
FILES=$(git ls-tree -r --name-only "$COMMIT" \
    | grep -E '^(manage\.py|CHANGELOG\.md|requirements-gateway(-[a-z0-9]+)?\.txt|ProvisioningScriptSaving\.py|ProvisioningScriptWHTM\.py|warehouse/|wareApp/|deploy/gateway/)' \
    | grep -vE '^wareApp/(tests|testcases)/|^wareApp/tests\.py$|^warehouse/settings/(test|integration)\.py$|^warehouse/settings_(test|integration)\.py$|__pycache__')

# Known vulnerabilities in the gateway packages stop the build
# (pip-audit, from requirements.txt; ALLOW_VULN=1 to build anyway).
AUDIT=$(dirname "$HOSTPY")/pip-audit
if [ -x "$AUDIT" ]; then
    reqs=$(mktemp -d)
    for r in requirements-gateway.txt requirements-gateway-aarch64.txt; do
        git show "$COMMIT:$r" > "$reqs/$r" 2>/dev/null || true
    done
    if ! "$AUDIT" -r "$reqs/requirements-gateway.txt" $( [ -s "$reqs/requirements-gateway-aarch64.txt" ] && echo -r "$reqs/requirements-gateway-aarch64.txt" ); then
        rm -rf "$reqs"
        [ "${ALLOW_VULN:-0}" = 1 ] || { echo "vulnerable packages: update requirements-gateway*.txt (ALLOW_VULN=1 to build anyway)" >&2; exit 1; }
    fi
    rm -rf "$reqs"
else
    echo "note: pip-audit not installed ($AUDIT); packages not audited" >&2
fi

fetch_runtime() {  # $1 = pbs triple, $2 = expected sha256
    f="cpython-$PY_VERSION+$PBS_RELEASE-$1-install_only_stripped.tar.gz"
    mkdir -p "$CACHE"
    if [ ! -f "$CACHE/$f" ]; then
        curl -fsSL --retry 3 -o "$CACHE/$f.part" \
            "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_RELEASE/$f"
        mv "$CACHE/$f.part" "$CACHE/$f"
    fi
    echo "$2  $CACHE/$f" | sha256sum -c --quiet - \
        || { echo "checksum mismatch for $f (see runtime.lock)" >&2; rm -f "$CACHE/$f"; exit 1; }
    RUNTIME="$CACHE/$f"
}

build() {  # $1 = arch name, $2 = pbs triple, $3 = sha256, $4.. = pip platform tags
    arch=$1 triple=$2 sum=$3; shift 3
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    app="$work/app"
    mkdir -p "$app"

    echo "== $arch: code from $VERSION"
    # shellcheck disable=SC2086
    git archive --format=tar "$COMMIT" $FILES | tar -x -C "$app"

    echo "== $arch: Python $PY_VERSION"
    fetch_runtime "$triple" "$sum"
    tar -xzf "$RUNTIME" -C "$work"           # unpacks to python/
    mv "$work/python" "$app/venv"
    ln -sf python3 "$app/venv/bin/python"   # services run venv/bin/python
    pyver=$(echo "$PY_VERSION" | cut -d. -f1,2)
    site="$app/venv/lib/python$pyver/site-packages"
    # Unused on a gateway; saves ~15 MB.
    for d in test idlelib tkinter turtledemo ensurepip lib2to3 pydoc_data; do
        rm -rf "$app/venv/lib/python$pyver/$d"
    done

    echo "== $arch: packages"
    plat=""
    for p in "$@"; do plat="$plat --platform $p"; done
    # shellcheck disable=SC2086
    "$HOSTPY" -m pip install --quiet --disable-pip-version-check --no-compile \
        --only-binary=:all: --implementation cp --python-version "$pyver" $plat \
        --target "$site" --upgrade -r "$app/requirements-gateway.txt"
    if [ -f "$app/requirements-gateway-$arch.txt" ]; then
        # shellcheck disable=SC2086
        "$HOSTPY" -m pip install --quiet --disable-pip-version-check --no-compile \
            --only-binary=:all: --implementation cp --python-version "$pyver" $plat \
            --target "$site" --upgrade -r "$app/requirements-gateway-$arch.txt"
    fi
    rm -rf "$site/bin"                       # console scripts point at the build machine

    find "$app" -name __pycache__ -type d -prune -exec rm -rf {} +
    cat > "$app/VERSION" <<EOF
version=$VERSION
commit=$COMMIT
previous=${PREV:-none}
arch=$arch
python=$PY_VERSION
built=$(date -u +%Y-%m-%dT%H:%M:%SZ)
EOF
    # What changed since the previous release, one commit per line.
    { echo "Changes in $VERSION since ${PREV:-the first commit}:"
      git log --no-merges --format='%h %ad %s' --date=short ${PREV:+"$PREV.."}"$COMMIT"
    } > "$app/CHANGES"

    mkdir -p "$OUT"
    tgz="$OUT/gateway-$VERSION-$arch.tar.gz"
    tar -czf "$tgz" --owner=0 --group=0 -C "$app" .
    (cd "$OUT" && sha256sum "$(basename "$tgz")" > "$(basename "$tgz").sha256")
    echo "== $arch: $tgz ($(du -h "$tgz" | cut -f1))"
    rm -rf "$work"
    trap - EXIT
}

build aarch64 aarch64-unknown-linux-gnu "$SHA256_AARCH64" \
    manylinux2014_aarch64 manylinux_2_17_aarch64 manylinux_2_27_aarch64 manylinux_2_28_aarch64 linux_aarch64
build armv7 armv7-unknown-linux-gnueabihf "$SHA256_ARMV7" \
    manylinux2014_armv7l manylinux_2_17_armv7l linux_armv7l
