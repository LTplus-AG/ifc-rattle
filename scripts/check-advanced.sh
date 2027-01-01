#!/usr/bin/env bash
# Use Bazel outputs by default, or pass a directory containing the standalone tools.
set -euo pipefail
cd "$(dirname "$0")/.."
if (( $# == 0 )); then
    binary() { printf 'bazel-bin/%s/%s' "$1" "$1"; }
else
    directory=$1
    binary() { printf '%s/ifc-%s' "$directory" "$2"; }
fi
python3 tests/not_supported_list.py
if (( $# )); then
    python3 tests/not_supported.py "$directory"
else
    echo 'Not run: tests/not_supported.py. Pass a directory with the standalone tools.'
fi
model=()
if [[ -n ${IFC_MODEL:-} ]]; then model=(--model "$IFC_MODEL"); fi
columns=$(binary columns columns)
objects=$(binary objects objects)
layout=$(binary layoutcli layout)
conform=$(binary conformcli conform)
aggregate=$(binary aggcli aggregate)
big=$(binary bigcli big)
frame=$(binary framecli frame)
python3 tests/exact.py "$(binary exactcli exact)" "$(binary parse parse)" "$(binary segments segments)" "${model[@]}"
python3 bigcli/test.py "$big"
scale=$(binary scalecli scale)
compose=$(binary composecli compose)
logic=$(binary logiccli logic)
project=$(binary projectcli project)
python3 tests/scale.py "$scale"
python3 tests/exchange_width.py
python3 tests/raw_decimal.py "$scale"
python3 tests/ledger_adversarial.py "$(binary bindingcli bind)"
python3 tests/arithmetic.py "$big" "$scale"
python3 tests/compose.py "$compose"
python3 tests/chain.py "$compose"
if [[ -n ${IFC_LITE:-} ]]; then
    node tools/ifclite_schema.mjs
    node --test tests/ifclite_schema.mjs
    node tests/ifclite_binary.mjs "$(binary bindingcli bind)"
    if [[ -n ${IFC_SCHEMAS:-} ]]; then
        python3 relcli/generate.py "$IFC_SCHEMAS" --check
    fi
    python3 tests/expschema.py "$(binary expcli exp)" --ifc-lite "$IFC_LITE" --dist "${directory:-dist}"
    python3 tests/inverses_verified.py "$(binary relcli rel)" --ifc-lite "$IFC_LITE" --columns "$columns" --objects "$objects" --aggregate "$aggregate" "${model[@]}"
    python3 tests/reftypes.py --typecli "$(binary typecli type)" --ifclite "$IFC_LITE" --columns "$columns" --objects "$objects" "${model[@]}"
    if [[ -n ${IFC_MODEL:-} ]]; then
        python3 tests/wherevm.py --wherecli "$(binary wherecli where)" --ifc-lite "$IFC_LITE" --ac20 "$IFC_MODEL" --dist "${directory:-dist}"
    fi
fi
if [[ -n ${IFC_SCHEMAS:-} && -n ${IFC_MODEL:-} ]]; then
    python3 tests/placement_verified.py --bin "$(binary placecli place)" --model "$IFC_MODEL" --schema "$IFC_SCHEMAS/IFC4_ADD2_TC1.exp"
fi
python3 tests/logic.py "$logic"
python3 tests/project.py "$project" "${model[@]}"
python3 tests/decimal_segments.py "$columns" "$objects" "$(binary decimalcli decimal)" "${model[@]}"
python3 tests/layout_protocol.py "$layout"
python3 tests/aggregate_protocol.py "$aggregate"
if [[ -n ${IFC_SCHEMAS:-} ]]; then
    schema=$IFC_SCHEMAS/IFC4_ADD2_TC1.exp
    python3 tests/wr11_adversarial.py "$(binary bindingcli bind)"
    python3 sources/check_schema.py "$IFC_SCHEMAS"
    python3 tests/wr11_replay.py "$schema" "$columns" "$objects" "$(binary bindingcli bind)"
    python3 tools/generate_policies.py "$IFC_SCHEMAS" --check
    python3 tests/ledger_replay.py "$schema" "$columns" "$objects" "$(binary bindingcli bind)"
    graph=(--columns "$columns" --objects "$objects")
    if (( $# )); then
        python3 tests/express_adversarial.py "$IFC_SCHEMAS" "$directory"
        python3 tests/express_helpers.py "$IFC_SCHEMAS" "$directory"
        python3 tests/audit_ifc.py "$schema" "$directory"
    fi
    python3 tests/domains.py "$IFC_SCHEMAS" "$big"
    python3 tests/layouts.py "$IFC_SCHEMAS" "${graph[@]}" --layout "$layout" "${model[@]}"
    python3 tests/structural.py "$IFC_SCHEMAS" "$columns" "$objects" "$layout" "$conform" "$aggregate" "$big" "${model[@]}"
    python3 tests/global_rules_check.py "$IFC_SCHEMAS" "$columns" "$objects" "$aggregate" "$big" "$project" "${model[@]}"
    python3 tests/witnesses.py "$schema" "$columns" "$objects" "$(binary requiredcli required)" "$(binary positivecli positive)" "$(binary negativecli negative)" "${model[@]}"
    python3 tests/relations.py "$IFC_SCHEMAS" "$columns" "$objects" "$aggregate" "${model[@]}"
    python3 tests/schema_functions.py "$IFC_SCHEMAS" "$columns" "$objects"
    python3 tests/express_execution.py "$IFC_SCHEMAS" "$columns" "$objects" "$aggregate" "$logic" "$big" "$compose" "${model[@]}"
    python3 tests/placements.py --schema "$IFC_SCHEMAS" "${graph[@]}" "${model[@]}"
    python3 tests/frames.py "$frame" "$schema" "$columns" "$objects" "${model[@]}"
    python3 tests/radical.py --schema "$schema" "${graph[@]}" --frame "$frame" "${model[@]}"
else
    echo 'Optional schema and placement tests skipped. Set IFC_SCHEMAS to the pinned schema directory.'
fi
