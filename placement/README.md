# `placement` — Machine-Checked End-to-End IFC Placement Extractor & Chain Composer

`placement` (`#![total]`, `#![targets("x86_64-linux")]`) parses, validates, extracts, normalizes, and composes IFC `IfcLocalPlacement` chains directly from raw IFC-SPF bytes without floating point or external Python extraction.

## Verified Scope & Contracts (`specs/Lib.antt`, `proofs/Lib.antt`, `proofs/Invariants.antt`)

Top-level `evaluate(bytes, target_id)` establishes `OutcomeSpec bytes target_id result`, binding the output directly to the raw STEP `bytes`, the exact parsed `rows` (`CheckedWith bytes rows`), `target_id`, every parsed decimal token (`DecimalVal`), coordinate point (`PointAt`), direction vector (`DirAt`), axis placement (`Axis3DInputs`/`Basis3D`, `Axis2DInputs`/`Basis2D`, `Irrational3D`/`Irrational2D`), and `PlacementRelTo` ancestor chain (`Chain` + `WR21Chain`), plus a non-triviality/completeness clause (`UnitChain`) ruling out degenerate always-error implementations.

1. **Whole-File Validation (`load`)**:
   - Validates raw STEP bytes via `parser::parse`, `ids::index`, `ids::unique`, and `graph::links`, establishing `CheckedWith bytes rows` (including `UniqueRows` and `SortedRows` check).
2. **Direct STEP Extraction (`parse_decimal`, `read_point`, `read_direction`, `eval_axis_placement`, `walk_chain`)**:
   - Resolves `IfcLocalPlacement(PlacementRelTo, RelativePlacement)` up to bounded depth `64`, refusing cycles (code `3`) and depth overflow (code `4`).
   - Enforces entity kinds (`IfcLocalPlacement`, `IfcAxis2Placement3D`, `IfcAxis2Placement2D`, `IfcCartesianPoint`, `IfcDirection`), IFC4 `AxisAndRefDirProvision` on `IfcAxis2Placement3D` (both `Axis` and `RefDirection` must be present or both `$`, refusing partial specs with code `6`), and IFC WR21 (`IfcCorrectLocalPlacement`: forbids 3D placement relative to 2D parent).
   - Parses exact signed decimals with scientific notation (`[eE][+-]?[0-9]+`) directly from raw STEP bytes without binary floats, preserving exact sign and zero-stripped mantissa/exponent (`DecimalVal`).
   - Validates **every** ancestor step and WR21 across the entire chain even after encountering an irrational step; an irrational witness is returned only if the whole chain is structurally valid.
3. **Verified Orthogonal Basis & Exact Rational Normalization (`build_basis_3d`, `build_basis_2d`, `isqrt`)**:
   - Implements `IfcBuildAxes` (`z = Axis`, `ref = RefDirection`, `y = z × ref`, `x = y × z` for 3D; `x = (dx, dy, 0)`, `y = (-dy, dx, 0)`, `z = (0, 0, 1)` for 2D) in exact checked `i128` arithmetic.
   - Uses verified binary-search `isqrt` (`r^2 <= n < (r + 1)^2` for all `u128`):
     - When `x·x`, `y·y`, `z·z` are exact squares: constructs `(M, D)` with machine-checked `ValidFrame`:
       - `Orthogonal`: $R^T R = D^2 I$
       - `RightHandedCross`: cyclic cross products $c_i \times c_{i+1} = D c_{i+2}$
       - `RightHanded`: $D > 0$ and $\det(R) = D^3$
       - `AlignedTranslation`: exact rational translation $m_t / D = t / s$
     - When any squared norm is not a perfect square: returns an explicit `IrrationalBasis` witness for that **local placement step** (`step_lp_id`, `axis_row_id`) — not a composed world matrix — proving `NotSquare norm_sq root` ($r^2 < n < (r+1)^2$, linked to `irrational_no_square : ∀ k, k*k ≠ n`), identifying which orthogonal axis failed (`axis_tag`: `0 = z`, `1 = y`, `2 = x`, with `norm_sq == dot(axis, axis)`), together with the exact unnormalized `OrthogonalBasis` `(x_vec, y_vec, z_vec)` and exact local origin `(ox, oy, oz) / origin_scale`.
4. **Verified Chain Composition (`compose_steps`, `multiply_frames`)**:
   - Composes child-to-parent local frames using `compose::chain` (when entries fit in `i32`/`i64`) and checked `i128` `product_i128` otherwise, with verified `gcd` + `div_exact` reduction at each step.
   - Proves both `ValidFrame` preservation (`compose_valid`, `unscale_valid`) and `ScaledActs`: applying the composed `(M, D)` to any homogeneous point `p` equals sequential application of every local frame extracted from the IFC file up to a positive common factor $g > 0$.

## CLI (`placecli`)

Reads `<id>\n<ifc_bytes>` or `ALL\n<ifc_bytes>` on stdin and emits:
- `P <id> <depth> <denom> <r00> <r01> <r02> <tx> <r10> <r11> <r12> <ty> <r20> <r21> <r22> <tz>\n` (exact composed world frame)
- `I <id> <depth> <norm_sq> <root> <axis_tag> <step_lp_id> <axis_row_id> <xx> <xy> <xz> <yx> <yy> <yz> <zx> <zy> <zz> <ox> <oy> <oz> <origin_scale>\n` (verified local-step irrational norm witness; `axis_tag`: `0=z`, `1=y`, `2=x`; origin and unnormalized orthogonal basis are for `step_lp_id` / `axis_row_id`)
- `E <id> <code>\n`

Error codes: `1` invalid IFC file, `2` unknown/non-placement target, `3` cycle, `4` depth > 64, `5` wrong entity kind, `6` malformed fields / dimension / `AxisAndRefDirProvision` / WR21, `7` zero direction, `8` collinear axes, `9` arithmetic/precision budget.
