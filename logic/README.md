# Three-valued prefix evaluator

[logic::evaluate](src/lib.rt) takes a byte slice containing exactly one
expression. Its [inductive semantics](specs/Lib.antt) relates the original
bytes, a depth budget, a half-open byte interval and one truth value.
Every successful answer derives the whole input and every such derivation
forces that answer. An unknown logical value is a successful answer.
Malformed syntax and excessive depth produce no answer.

| Prefix byte | Meaning | Operands |
| --- | --- | --- |
| `T`, `F`, `U` | True, false, unknown | 0 |
| `!` | NOT | 1 |
| `&` | AND | 2 |
| `\|` | OR | 2 |
| `^` | XOR | 2 |

The budget permits 128 operators along each root-to-leaf path. There is
no whitespace inside an expression. Both operands must be present even
when the first fixes the result. Explicit truth-table lemmas cover all
30 unary and binary input combinations.

```sh
bazel build //logiccli
printf '&FU\n|TU\n^TU\n|&FT!U\n' | bazel-bin/logiccli/logiccli
python3 tests/logic.py bazel-bin/logiccli/logiccli
```

The four answers are F, T, U and U. The command accepts zero or more
LF-terminated expressions and writes one LF-terminated truth value per
expression. A malformed batch produces status 1 and no output. Status 4
indicates an I/O error. The theorem covers a single expression. Schema
selection, lowering EXPRESS source to this grammar, the interpretation
of atomic predicates and batch I/O remain outside that theorem.
