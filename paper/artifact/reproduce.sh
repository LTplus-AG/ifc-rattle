#!/usr/bin/env bash
# Check the artifact. Without options this needs no proof tools, no network and about a minute.
#
#   reproduce.sh               checksums, release binaries on sample files, numbers of the paper
#   reproduce.sh --proofs      also rebuild and check every proof (needs .rattle and Bazel 9.3.1; slow)
#   reproduce.sh --controls    also run every negative control (needs the build of --proofs)
#
# Optional inputs:
#   AC20=/path/AC20-FZK-Haus.ifc   the industrial model, see README.md
#   IFC_SCHEMAS=/path/to/exp-files  measure the coverage of ifc-expwhere again
#   IFC_LITE=/path/to/ifc-lite      schemas and derived corpus, for --controls
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
dist=$root/dist
witness=$root/standards/witness
tmp=$(mktemp -d); trap 'rm -rf -- "$tmp"' EXIT
proofs=0 controls=0 passed=0 skipped=0
for arg in "$@"; do
    case $arg in
        --proofs) proofs=1 ;;
        --controls) controls=1 ;;
        *) sed -n '2,12s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 2 ;;
    esac
done

ok() { printf 'ok    %s\n' "$1"; passed=$((passed + 1)); }
skip() { printf 'skip  %s\n' "$1"; skipped=$((skipped + 1)); }
die() { printf 'FAIL  %s\n' "$1" >&2; exit 1; }
# expect STATUS COMMAND...: run with stdin, keep stdout in $tmp/out
expect() {
    local want=$1 got=0; shift
    "$@" > "$tmp/out" 2> "$tmp/err" || got=$?
    [[ $got == "$want" ]] || die "$1 exited $got, expected $want"
}

[[ $(uname -sm) == 'Linux x86_64' ]] && grep -qw avx2 /proc/cpuinfo || die 'the binaries need x86-64 Linux with AVX2'

# 1. The binaries are the released ones.
(cd "$dist" && sha256sum --check --quiet SHA256SUMS) || die 'dist/ does not match SHA256SUMS'
ok "$(wc -l < "$dist/SHA256SUMS") release files match dist/SHA256SUMS"
if [[ -e $root/.git ]] && git -C "$root" diff --quiet HEAD -- 2>/dev/null; then
    "$root/scripts/verify-release.sh" > "$tmp/out" || die 'verify-release.sh'
    ok "$(cat "$tmp/out")"
else
    skip 'verify-release.sh (needs a clean git checkout of the release commit)'
fi

# 2. The binaries give the recorded verdicts.
expect 0 "$dist/ifc-parse" < "$witness/ifctransformer-typed.ifc"
[[ $(grep -c '^R ' "$tmp/out") == 9 ]] || die 'ifc-parse: expected 9 records'
ok 'ifc-parse finds the 9 records of the witness'
# The parser reports a syntax error as an E line. It exits 0, because the report itself is complete.
expect 0 "$dist/ifc-parse" < <(head -c 700 "$witness/ifctransformer-typed.ifc")
grep -q '^E' "$tmp/out" || die 'ifc-parse accepted a truncated file'
expect 1 "$dist/ifc-check" < <(head -c 700 "$witness/ifctransformer-typed.ifc")
ok 'ifc-parse and ifc-check reject a truncated file'
for case in 4:typed 4:wrong-type 3:typed-4x3; do
    expect 0 "$dist/ifc-schema-check" < <(printf 'C%s\n' "${case%%:*}"; cat "$witness/ifctransformer-${case#*:}.ifc")
    [[ $(sed -n 1p "$tmp/out") == 'CERTIFY 1' ]] || die 'ifc-schema-check: no report'
done
ok 'ifc-schema-check reports no structural finding on the three witnesses'
expect 2 "$dist/ifc-schema-check" < <(printf 'C3\n'; cat "$witness/ifctransformer-typed.ifc")
ok 'ifc-schema-check refuses an IFC4 file in IFC4X3 mode'

# The published IFC4 rule cannot be compiled, so it gets no verdict. Under IFC4X3 it is decided.
number=$(python3 -c 'import json,sys; print(next(r["id"] for r in json.load(open(sys.argv[1]))["rules"] if r["name"] == "IFCTRANSFORMER.CorrectTypeAssigned"))' "$dist/ifc4x3.where.json")
expect 0 "$dist/ifc-where" < <(cat "$dist/ifc4x3.wherebin" "$witness/ifctransformer-typed-4x3.ifc")
grep -qx "V $number 7 1" "$tmp/out" || die 'IfcTransformer.CorrectTypeAssigned should hold in IFC4X3'
if grep -q 'IFCTRANSFORMER.CorrectTypeAssigned' "$dist/ifc4.where.json"; then die 'the IFC4 bundle should not contain the misspelt rule'; fi
ok 'IfcTransformer.CorrectTypeAssigned: true in IFC4X3, absent from the IFC4 bundle'

if [[ -n ${AC20:-} ]]; then
    echo "ea6f04eaf92fac4d7ad0038bc3d2dfea4c094dd3f516ecc33c50bf1835ca108d  $AC20" | sha256sum --check --quiet || die 'AC20 is a different file'
    expect 1 "$dist/ifc-schema-check" < <(printf 'C4\n'; cat "$AC20")
    [[ $(grep '^S ' "$tmp/out") == 'S 44249 22 0 0 119769 0 1306 0 253 140 0 126 1 0' ]] || die 'ifc-schema-check: other totals on AC20'
    expect 0 "$dist/ifc-where" < <(cat "$dist/ifc4.wherebin" "$AC20")
    [[ $(grep -c '^V .* 1$' "$tmp/out") == 39642 && $(grep -c '^V .* 0$' "$tmp/out") == 157 ]] || die 'ifc-where: other totals on AC20'
    ok 'AC20-FZK-Haus: 39,799 WHERE applications, 157 violations, 126 rational placements and 1 irrational one'
else
    skip 'AC20-FZK-Haus (set AC20, see README.md)'
fi

# 3. The numbers in the paper follow from the sources and the recorded data.
python3 "$root/paper/scripts/collect_metrics.py" --check > "$tmp/out" || { cat "$tmp/out"; die 'collect_metrics.py'; }
sed 's/^/      /' "$tmp/out"
ok 'tables and macros of the paper are up to date'
python3 "$root/paper/scripts/render_scoreboard_table.py" --check > "$tmp/out" || die 'render_scoreboard_table.py'
ok "$(cat "$tmp/out")"

# 4. Proofs.
bazel=$(command -v bazel || command -v bazelisk || true)
cd "$root"
if ((proofs)); then
    [[ -n $bazel ]] || die 'Bazel 9.3.1 or Bazelisk is not installed'
    [[ -e .rattle ]] || die 'no .rattle: run ./scripts/setup.sh or bootstrap Rattle, see README.md'
    # //... skips the .dev programs, which are tagged manual. The controls need them.
    { echo //...; "$bazel" query 'filter("\.dev$", //...)'; } > "$tmp/targets"
    "$bazel" build --target_pattern_file="$tmp/targets" || die 'a proof failed'
    ok 'every proof obligation was checked'
else
    skip 'proof check (--proofs)'
fi

# 5. Negative controls. Each suite first requires that the unchanged crate verifies.
if ((controls)); then
    lite=${IFC_LITE:?set IFC_LITE to an ifc-lite checkout}
    model=${AC20:?set AC20 to the model}
    [[ -x bazel-bin/scanner/scanner.dev ]] || die 'run --proofs first'
    b=$root/bazel-bin
    python3 -B tests/mutations.py --crate all --bazel-bin "$b"
    python3 -B tests/step_extensions.py --bazel-bin "$b" --fixture "$model"
    python3 -B tests/wherevm.py --wherecli "$b/wherecli/wherecli" --wherevm-dev "$b/wherevm/wherevm.dev" --ifc-lite "$lite" --ac20 "$model" --dist dist
    python3 -B tests/exptype.py --part proofs --bazel-bin "$b" --ifclite "$lite"
    python3 -B tests/reftypes.py --part proofs --bazel-bin "$b" --ifclite "$lite"
    python3 -B tests/expwhere.py --bazel-bin "$b" --ifc-lite "$lite"
    python3 -B tests/certify.py --bazel-bin "$b" --ifc-lite "$lite"
    python3 -B tests/stepstr.py --strcli "$b/strcli/strcli" --stepstr-dev "$b/stepstr/stepstr.dev" --ac20 "$model"
    python3 -B tests/uniqueness_stepstr.py --bazel-bin "$b"
    python3 -B paper/artifact/review_mutants.py --bazel-bin "$b"
    ok 'every negative control was rejected'
else
    skip 'negative controls (--controls)'
fi
printf '\n%d checks passed, %d skipped\n' "$passed" "$skipped"
