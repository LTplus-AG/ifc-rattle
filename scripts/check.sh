#!/usr/bin/env bash
# Run the executable produced by the verdict, including all three generated seeds.
set -euo pipefail
cd "$(dirname "$0")/.."
scanner=${1:-bazel-bin/cli/cli}
python3 tests/not_supported_list.py
python3 tests/not_supported_list.py --self-test
python3 tests/conformance.py --check-fixtures
python3 tests/conformance.py -- "$scanner"
python3 tests/oracle.py -- "$scanner"
python3 tests/shielding.py "$scanner"
python3 tests/trace.py --scanner "$scanner"
for seed in 0 42 20261227; do
    python3 tests/generated.py --seed "$seed" -- "$scanner"
done
if [[ -n ${IFC_MODEL:-} ]]; then
    python3 tests/real_model.py "$IFC_MODEL" -- "$scanner"
else
    echo 'Optional AC20-FZK-Haus check skipped. Set IFC_MODEL to the pinned IFC file.'
fi

# A standalone scanner supplied as the sole argument still exercises just that protocol.
if (( $# != 1 )); then
    parser=${2:-bazel-bin/parse/parse}
    model=()
    if [[ -n ${IFC_MODEL:-} ]]; then
        model=(--model "$IFC_MODEL")
    fi
    python3 tests/parser.py "$parser" "${model[@]}"
    python3 tests/whole_oracle.py "$parser"
    if (( $# == 0 || $# >= 3 )); then
        python3 tests/integrity.py "${3:-bazel-bin/audit/audit}" "${model[@]}"
    fi
fi

if (( $# == 0 || $# >= 4 )); then
    objects=${4:-bazel-bin/objects/objects}
    python3 tests/typed.py "$objects" "${model[@]}"
fi

if (( $# == 0 || $# >= 5 )); then
    if [[ -n ${IFC_SCHEMAS:-} ]]; then
        python3 tests/schema.py "$IFC_SCHEMAS" --columns "${5:-bazel-bin/columns/columns}" --objects "$objects" "${model[@]}"
    else
        echo 'Optional EXPRESS adapter tests skipped. Set IFC_SCHEMAS to the pinned schema directory.'
    fi
fi

if (( $# == 0 || $# >= 6 )); then
    segments=${6:-bazel-bin/segments/segments}
    python3 tests/segments.py "$segments" "${model[@]}"
    python3 tests/limits.py "$segments"
    python3 tests/replay.py "$parser" "$segments"
    if [[ -n ${IFC_MODEL:-} ]]; then
        python3 tests/batch.py "$segments" "$IFC_MODEL"
    fi
fi

if (( $# == 0 )); then
    ./scripts/check-advanced.sh
fi
