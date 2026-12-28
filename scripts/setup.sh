#!/usr/bin/env bash
# Opt-in prebuilt path. For a local bootstrap, see README.md instead.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(uname -sm) != 'Linux x86_64' ]] || ! grep -qw avx2 /proc/cpuinfo; then
    echo 'The pinned Rattle tools require x86-64 Linux with AVX2.' >&2
    exit 1
fi
if [[ -e .rattle || -L .rattle ]]; then
    echo 'An existing .rattle checkout or link is present. Leaving it untouched.' >&2
    exit 1
fi
revision=3237c1496bb7566637d2bacf51c67d8c984d4e56
cache=${XDG_CACHE_HOME:-$HOME/.cache}/rattle-ifc
mkdir -p "$cache"
stage=$(mktemp -d "$cache/setup.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
fetch() {
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 "$1" -o "$stage/$2"
    (cd "$stage" && printf '%s  %s\n' "$3" "$2" | sha256sum --check)
}
fetch "https://codeload.github.com/anthropics/rattle/tar.gz/$revision" source.tgz \
    4e5d430bc3da0ac290af65d97899923e08cb2941e95258d198666c8b752446f0
fetch "https://github.com/brianegge/rattle-json/releases/download/rattle-3237c14/rattle-3237c14-x86_64-linux.tar.gz" tools.tgz \
    9820ecd9fd18d1b2e93678d6bb705b837dd26d20fbeb85273419d46e80581a28
mkdir "$stage/upstream"
tar -xf "$stage/source.tgz" -C "$stage/upstream" --strip-components=1
tar -xf "$stage/tools.tgz" -C "$stage/upstream/rattle" build/rattle build/notices
(cd "$stage/upstream/rattle" && echo 'f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0  build/rattle' | sha256sum --check)
destination=$(mktemp -d "$cache/3237c14.XXXXXXXX")
mv "$stage/upstream" "$destination/"
ln -sT "$(realpath "$destination/upstream")" .rattle
echo 'Rattle is ready. Build with Bazel 9.3.1.'
