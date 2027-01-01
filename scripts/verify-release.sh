#!/usr/bin/env bash
# Verify the standalone package against the recorded build and its source bundle.
set -euo pipefail
cd "$(dirname "$0")/.."
commit=$(awk '/^Final commit / {print $3}' dist/verification.txt)
[[ $commit =~ ^[a-f0-9]{40}$ ]]
[[ $(git bundle list-heads dist/rattle-ifc.bundle HEAD | cut -d' ' -f1) == "$commit" ]]
if [[ -e .git ]]; then
    [[ $(git rev-parse HEAD) == "$commit" ]]
    git diff --exit-code HEAD -- >/dev/null
fi
(cd dist && sha256sum --check --quiet SHA256SUMS)
while read -r target name; do
    file=ifc-$name
    test -x "dist/$file"
    checksum=$(awk -v path="bazel-bin/$target/$target" '$2==path {print $1}' dist/verification.txt)
    grep -Fxq "$checksum  $file" dist/SHA256SUMS
done <<'BINARIES'
cli scan
parse parse
audit check
objects objects
columns columns
segments segments
exactcli exact
bigcli big
decimalcli decimal
framecli frame
layoutcli layout
conformcli conform
aggcli aggregate
requiredcli required
positivecli positive
negativecli negative
projectcli project
scalecli scale
logiccli logic
composecli compose
bindingcli bind
expcli exp
relcli rel
typecli type
wherecli where
placecli place
certifycli schema-check
strcli str
exptypecli exptype
expwherecli expwhere
mvdcli mvd
BINARIES
printf 'Standalone release matches %s\n' "$commit"
