# Composing a chain of affine frames

[compose_all](src/lib.rt) consumes a slice of frames in **child-to-parent
order**. A frame is three signed 32-bit rows of length four. The implicit
fourth row is always `(0, 0, 0, 1)`. The empty slice returns the identity.
For a child C followed by parents B and A the result is A × B × C.

The [contract](specs/Lib.antt) gives two ways to check the result.

* `Fold` starts with the identity matrix and left-multiplies each frame
  at its position in the input. Every successful result satisfies this
  relation, and any complete derivation forces the exact returned matrix.
* `Action` starts with the three coordinates of an arbitrary homogeneous
  integer vector. Each frame acts on the preceding coordinates, preserving
  the original fourth component. The returned matrix has this action for
  **every** input vector. Points use fourth component 1 and directions use
  0, so translation has no effect on directions.

Each [matrix product](../compose/README.md) produces signed 128-bit
coefficients. The next step needs signed 64-bit coefficients as its inner
operand. The checker returns `None` if a proper prefix product exceeds this
range. A refusal proves that a proper prefix overflows, with every earlier
prefix representable. No narrowing is required for the final answer. For example, let D
scale the three axes by 2³⁰. The chain `[D, D, D]` succeeds and returns
a scale of 2⁹⁰. Appending the identity requires narrowing 2⁹⁰ and therefore
fails, despite leaving the mathematical product unchanged.

The proof assumes that the caller already supplied the ordered integer
frames. Extracting the placement graph, checking for cycles, constructing
orthonormal bases and encoding rational or radical values are separate
obligations.

## Translation reconstruction

The [reconstruction theorem](proofs/Translation.antt) covers two digit
planes that share the same 3×3 linear part at each step. For any integer
weight k, join corresponding translations as t₀ + k t₁ and initial positions
as p₀ + k p₁. If the two input actions use the same homogeneous component
w and yield q₀ and q₁, then the joined chain acts on the joined position
to yield q₀ + k q₁. Repeated joins implement integer reconstruction in
any radix. This proof concerns the arithmetic of joining planes. Producing
the planes from the original decimal values and checking their correspondence
to source placements still depend on the caller.
