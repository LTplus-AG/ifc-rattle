"""Exact rational IFC local placement chain evaluation from typed_graph.Graph.

This optional Python tool builds on typed_graph.Graph (whose input tables,
graph integrity, and core geometry projection come from the verified Rattle
executables). Neither the EXPRESS declaration reader nor this Python placement
evaluator or rational arithmetic has a Rattle proof; do not treat these results
as full schema or formal verification.

Evaluated scope:
- Exact Fraction evaluation of IfcLocalPlacement chains (IfcAxis2Placement2D
  and IfcAxis2Placement3D) in model length units, including 2D/3D defaults,
  exact Pythagorean / rational-norm axes, Gram-Schmidt projection of
  RefDirection orthogonal to Axis, 2D-in-3D embedding, composition, and
  transformed Cartesian points with half-open absolute byte source spans.
- Explicit refusal (never float approximation) when unit normalization is
  irrational, a placement chain cycles, an EXPRESS WHERE rule is violated
  (WR21 / IfcCorrectLocalPlacement, AxisAndRefDirProvision,
  AxisToRefDirPosition, dimension checks, LocationIsCP), or an unsupported
  placement rule (IfcGridPlacement, IfcLinearPlacement) is encountered.
- Out of scope: project unit conversion (IfcUnitAssignment), map conversion
  (IfcMapConversion), geometric representation contexts, and unrelated EXPRESS
  rules.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from typed_graph import DIST, Graph

MAX_TOKEN_LEN = 512
MAX_EXPONENT = 512
DECIMAL_TOKEN = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")


class PlacementRefusal(ValueError):
    """Explicit refusal when an IFC placement cannot be evaluated exactly."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        node_id: int | None = None,
        entity: str | None = None,
        field: str | None = None,
        span: tuple[int, int] | None = None,
        cycle: tuple[int, ...] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.node_id = node_id
        self.entity = entity
        self.field = field
        self.span = span
        self.cycle = cycle

    def to_dict(self) -> dict:
        out = {
            "code": self.code,
            "message": self.message,
            "node_id": self.node_id,
            "entity": self.entity,
            "field": self.field,
            "span": list(self.span) if self.span is not None else None,
        }
        if self.cycle is not None:
            out["cycle"] = list(self.cycle)
        return out


@dataclass(frozen=True)
class PointProvenance:
    point: int
    reference: tuple[int, int]
    span: tuple[int, int]
    coordinates: tuple[tuple[int, int], ...]

    def to_dict(self) -> dict:
        return {
            "point": self.point,
            "reference": list(self.reference),
            "span": list(self.span),
            "coordinates": [list(s) for s in self.coordinates],
        }


@dataclass(frozen=True)
class DirectionProvenance:
    default: bool
    span: tuple[int, int]
    direction: int | None = None
    reference: tuple[int, int] | None = None
    ratios: tuple[tuple[int, int], ...] | None = None

    def to_dict(self) -> dict:
        if self.default:
            return {"default": True, "span": list(self.span)}
        return {
            "default": False,
            "direction": self.direction,
            "reference": list(self.reference),
            "span": list(self.span),
            "ratios": [list(s) for s in self.ratios],
        }


@dataclass(frozen=True)
class AxisPlacementFrame:
    id: int
    entity: str
    span: tuple[int, int]
    dimension: int
    origin: tuple[Fraction, ...]
    axes: tuple[tuple[Fraction, ...], ...]
    location: PointProvenance
    ref_direction: DirectionProvenance
    axis: DirectionProvenance | None = None

    def to_dict(self) -> dict:
        out = {
            "id": self.id,
            "entity": self.entity,
            "span": list(self.span),
            "dimension": self.dimension,
            "origin": [str(x) for x in self.origin],
            "axes": [[str(x) for x in col] for col in self.axes],
            "location": self.location.to_dict(),
            "ref_direction": self.ref_direction.to_dict(),
        }
        if self.axis is not None:
            out["axis"] = self.axis.to_dict()
        return out


@dataclass(frozen=True)
class PlacementStep:
    id: int
    entity: str
    span: tuple[int, int]
    placement_rel_to: int | None
    placement_rel_to_span: tuple[int, int]
    relative_placement_ref_span: tuple[int, int]
    relative_placement: AxisPlacementFrame

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "entity": self.entity,
            "span": list(self.span),
            "placement_rel_to": self.placement_rel_to,
            "placement_rel_to_span": list(self.placement_rel_to_span),
            "relative_placement_ref_span": list(self.relative_placement_ref_span),
            "relative_placement": self.relative_placement.to_dict(),
        }


@dataclass(frozen=True)
class PlacementResult:
    placement: int
    local_dimension: int
    dimension: int
    origin: tuple[Fraction, ...]
    axes: tuple[tuple[Fraction, ...], ...]
    matrix: tuple[tuple[Fraction, ...], ...]
    chain: tuple[PlacementStep, ...]

    @property
    def depth(self) -> int:
        return len(self.chain)

    def to_dict(self) -> dict:
        return {
            "placement": self.placement,
            "local_dimension": self.local_dimension,
            "dimension": self.dimension,
            "depth": self.depth,
            "arithmetic": "exact_fraction",
            "origin": [str(x) for x in self.origin],
            "axes": [[str(x) for x in col] for col in self.axes],
            "matrix": [[str(x) for x in row] for row in self.matrix],
            "chain": [step.to_dict() for step in self.chain],
        }


@dataclass(frozen=True)
class TransformedPoint:
    placement: int
    local_dimension: int
    dimension: int
    local_coordinates: tuple[Fraction, ...]
    world_coordinates: tuple[Fraction, ...]
    placement_result: PlacementResult
    point: int | None = None
    point_span: tuple[int, int] | None = None
    coordinate_spans: tuple[tuple[int, int], ...] | None = None

    def to_dict(self) -> dict:
        out = {
            "placement": self.placement,
            "local_dimension": self.local_dimension,
            "dimension": self.dimension,
            "arithmetic": "exact_fraction",
            "local_coordinates": [str(x) for x in self.local_coordinates],
            "world_coordinates": [str(x) for x in self.world_coordinates],
            "point": self.point,
            "point_span": list(self.point_span) if self.point_span is not None else None,
            "coordinate_spans": (
                [list(s) for s in self.coordinate_spans]
                if self.coordinate_spans is not None
                else None
            ),
            "chain": [step.to_dict() for step in self.placement_result.chain],
        }
        return out


def exact_sqrt(value: Fraction) -> Fraction | None:
    """Return the exact rational square root of a reduced Fraction, or None."""
    if value < 0:
        return None
    num = math.isqrt(value.numerator)
    if num * num != value.numerator:
        return None
    den = math.isqrt(value.denominator)
    if den * den != value.denominator:
        return None
    return Fraction(num, den)


def exact_number(
    token: str,
    *,
    node_id: int | None = None,
    entity: str | None = None,
    field: str | None = None,
    span: tuple[int, int] | None = None,
) -> Fraction:
    """Parse an IFC decimal token into an exact bounded Fraction."""
    if len(token) > MAX_TOKEN_LEN:
        raise PlacementRefusal(
            "precision_budget",
            f"numeric token exceeds {MAX_TOKEN_LEN}-byte budget",
            node_id=node_id,
            entity=entity,
            field=field,
            span=span,
        )
    try:
        dec = Decimal(token)
    except InvalidOperation as exc:
        code = "precision_budget" if DECIMAL_TOKEN.fullmatch(token) else "invalid_number"
        raise PlacementRefusal(
            code,
            f"numeric token {token!r} cannot be parsed within exact budget",
            node_id=node_id,
            entity=entity,
            field=field,
            span=span,
        ) from exc
    if not dec.is_finite():
        raise PlacementRefusal(
            "invalid_number",
            f"non-finite numeric token {token!r}",
            node_id=node_id,
            entity=entity,
            field=field,
            span=span,
        )
    exp = dec.as_tuple().exponent
    if not isinstance(exp, int) or abs(exp) > MAX_EXPONENT:
        raise PlacementRefusal(
            "precision_budget",
            f"numeric exponent exceeds +/-{MAX_EXPONENT} budget",
            node_id=node_id,
            entity=entity,
            field=field,
            span=span,
        )
    return Fraction(dec)


def vec_dot(a: tuple[Fraction, ...], b: tuple[Fraction, ...]) -> Fraction:
    return sum((x * y for x, y in zip(a, b)), Fraction(0))


def vec_add(a: tuple[Fraction, ...], b: tuple[Fraction, ...]) -> tuple[Fraction, ...]:
    return tuple(x + y for x, y in zip(a, b))


def vec_sub(a: tuple[Fraction, ...], b: tuple[Fraction, ...]) -> tuple[Fraction, ...]:
    return tuple(x - y for x, y in zip(a, b))


def vec_scale(scalar: Fraction, vec: tuple[Fraction, ...]) -> tuple[Fraction, ...]:
    return tuple(scalar * x for x in vec)


def vec_cross(
    a: tuple[Fraction, Fraction, Fraction],
    b: tuple[Fraction, Fraction, Fraction],
) -> tuple[Fraction, Fraction, Fraction]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def is_identity_rotation(axes: tuple[tuple[Fraction, ...], ...]) -> bool:
    dim = len(axes)
    return all(
        axes[col][row] == (Fraction(1) if row == col else Fraction(0))
        for col in range(dim)
        for row in range(dim)
    )


def is_right_handed_orthonormal(axes: tuple[tuple[Fraction, ...], ...]) -> bool:
    dim = len(axes)
    if dim not in (2, 3) or any(len(col) != dim for col in axes):
        return False
    for i in range(dim):
        for j in range(dim):
            want = Fraction(1) if i == j else Fraction(0)
            if vec_dot(axes[i], axes[j]) != want:
                return False
    if dim == 2:
        return axes[0][0] * axes[1][1] - axes[0][1] * axes[1][0] == Fraction(1)
    return vec_dot(vec_cross(axes[0], axes[1]), axes[2]) == Fraction(1)


def homogeneous_matrix(
    origin: tuple[Fraction, ...],
    axes: tuple[tuple[Fraction, ...], ...],
) -> tuple[tuple[Fraction, ...], ...]:
    dim = len(origin)
    rows = [
        tuple(axes[col][row] for col in range(dim)) + (origin[row],)
        for row in range(dim)
    ]
    rows.append((Fraction(0),) * dim + (Fraction(1),))
    return tuple(rows)


def _apply_linear(
    axes: tuple[tuple[Fraction, ...], ...],
    vec: tuple[Fraction, ...],
) -> tuple[Fraction, ...]:
    dim = len(axes[0])
    out = [Fraction(0)] * dim
    for coord, col in zip(vec, axes):
        for i in range(dim):
            out[i] += coord * col[i]
    return tuple(out)


def _apply_affine(
    origin: tuple[Fraction, ...],
    axes: tuple[tuple[Fraction, ...], ...],
    point: tuple[Fraction, ...],
) -> tuple[Fraction, ...]:
    return vec_add(origin, _apply_linear(axes, point))


def _normalize_exact(
    vec: tuple[Fraction, ...],
    *,
    node_id: int,
    entity: str,
    field: str,
    span: tuple[int, int],
    label: str,
) -> tuple[Fraction, ...]:
    norm_sq = vec_dot(vec, vec)
    if norm_sq == 0:
        raise PlacementRefusal(
            "zero_direction",
            f"#{node_id} {entity}.{field} has zero magnitude",
            node_id=node_id,
            entity=entity,
            field=field,
            span=span,
        )
    norm = exact_sqrt(norm_sq)
    if norm is None:
        raise PlacementRefusal(
            "irrational_normalization",
            f"#{node_id} {label} has irrational Euclidean norm sqrt({norm_sq}); "
            "exact rational normalization is impossible",
            node_id=node_id,
            entity=entity,
            field=field,
            span=span,
        )
    return tuple(c / norm for c in vec)


def _require_schema_node(graph: Graph, node_id: int):
    if node_id not in graph.nodes:
        raise PlacementRefusal(
            "unknown_instance",
            f"no instance #{node_id}",
            node_id=node_id,
        )
    node = graph.nodes[node_id]
    spec = graph.entities.get(node.name)
    if spec is None:
        raise PlacementRefusal(
            "invalid_entity",
            f"#{node.id} unknown entity {node.name}",
            node_id=node.id,
            entity=node.name,
            span=(node.start, node.end),
        )
    if spec["abstract"]:
        raise PlacementRefusal(
            "invalid_entity",
            f"#{node.id} abstract entity {node.name}",
            node_id=node.id,
            entity=node.name,
            span=(node.start, node.end),
        )
    expected_fields = spec["fields"]
    if len(node.attributes) != len(expected_fields):
        raise PlacementRefusal(
            "invalid_schema",
            f"#{node.id} {node.name} expects {len(expected_fields)} fields, "
            f"got {len(node.attributes)}",
            node_id=node.id,
            entity=node.name,
            span=(node.start, node.end),
        )
    return node


def _read_ref_field(graph: Graph, node, field: str, *, optional: bool):
    val = node.attributes.get(field)
    if val is None:
        raise PlacementRefusal(
            "invalid_schema",
            f"#{node.id} {node.name} missing field {field}",
            node_id=node.id,
            entity=node.name,
            field=field,
            span=(node.start, node.end),
        )
    if val.kind == "marker":
        if optional and val.data == "$":
            return val, None
        raise PlacementRefusal(
            "invalid_field",
            f"#{node.id} {node.name}.{field} unexpected marker {val.data}",
            node_id=node.id,
            entity=node.name,
            field=field,
            span=(val.start, val.end),
        )
    if val.kind != "ref":
        raise PlacementRefusal(
            "invalid_field",
            f"#{node.id} {node.name}.{field} expected entity reference, got {val.kind}",
            node_id=node.id,
            entity=node.name,
            field=field,
            span=(val.start, val.end),
        )
    if val.data not in graph.nodes:
        raise PlacementRefusal(
            "unknown_instance",
            f"#{node.id} {node.name}.{field} references unknown #{val.data}",
            node_id=node.id,
            entity=node.name,
            field=field,
            span=(val.start, val.end),
        )
    return val, val.data


def _read_point(
    graph: Graph,
    point_id: int,
    *,
    expected_dim: int | None = None,
    referrer=None,
    referrer_field: str | None = None,
    ref_span: tuple[int, int] | None = None,
) -> tuple[tuple[Fraction, ...], tuple[int, int], tuple[tuple[int, int], ...]]:
    node = _require_schema_node(graph, point_id)
    if node.name != "IFCCARTESIANPOINT":
        raise PlacementRefusal(
            "invalid_entity",
            f"#{node.id} expected IFCCARTESIANPOINT, got {node.name}",
            node_id=referrer.id if referrer is not None else node.id,
            entity=referrer.name if referrer is not None else node.name,
            field=referrer_field,
            span=ref_span if ref_span is not None else (node.start, node.end),
        )
    val = node.attributes["Coordinates"]
    if val.kind != "list":
        raise PlacementRefusal(
            "invalid_field",
            f"#{node.id} IFCCARTESIANPOINT.Coordinates expected list, got {val.kind}",
            node_id=node.id,
            entity=node.name,
            field="Coordinates",
            span=(val.start, val.end),
        )
    items = val.data
    if len(items) not in (2, 3):
        raise PlacementRefusal(
            "location_dimension",
            f"#{node.id} IFCCARTESIANPOINT must have 2 or 3 coordinates, got {len(items)}",
            node_id=node.id,
            entity=node.name,
            field="Coordinates",
            span=(val.start, val.end),
        )
    if expected_dim is not None and len(items) != expected_dim:
        raise PlacementRefusal(
            "location_dimension",
            f"#{node.id} IFCCARTESIANPOINT has dimension {len(items)}, expected {expected_dim}",
            node_id=node.id,
            entity=node.name,
            field="Coordinates",
            span=(val.start, val.end),
        )
    coords = []
    spans = []
    for item in items:
        if item.kind != "number":
            raise PlacementRefusal(
                "invalid_field",
                f"#{node.id} IFCCARTESIANPOINT.Coordinates expected number, got {item.kind}",
                node_id=node.id,
                entity=node.name,
                field="Coordinates",
                span=(item.start, item.end),
            )
        coords.append(
            exact_number(
                item.data,
                node_id=node.id,
                entity=node.name,
                field="Coordinates",
                span=(item.start, item.end),
            )
        )
        spans.append((item.start, item.end))
    return tuple(coords), (node.start, node.end), tuple(spans)


def _read_direction(
    graph: Graph,
    dir_id: int,
    *,
    expected_dim: int,
    referrer,
    referrer_field: str,
    ref_span: tuple[int, int],
) -> tuple[tuple[Fraction, ...], tuple[int, int], tuple[int, int], tuple[tuple[int, int], ...]]:
    node = _require_schema_node(graph, dir_id)
    if node.name != "IFCDIRECTION":
        raise PlacementRefusal(
            "invalid_entity",
            f"#{referrer.id} {referrer.name}.{referrer_field} expected IFCDIRECTION, got #{node.id} {node.name}",
            node_id=referrer.id,
            entity=referrer.name,
            field=referrer_field,
            span=ref_span,
        )
    val = node.attributes["DirectionRatios"]
    if val.kind != "list":
        raise PlacementRefusal(
            "invalid_field",
            f"#{node.id} IFCDIRECTION.DirectionRatios expected list, got {val.kind}",
            node_id=node.id,
            entity=node.name,
            field="DirectionRatios",
            span=(val.start, val.end),
        )
    items = val.data
    if len(items) != expected_dim:
        raise PlacementRefusal(
            "direction_dimension",
            f"#{node.id} IFCDIRECTION has dimension {len(items)}, expected {expected_dim}",
            node_id=node.id,
            entity=node.name,
            field="DirectionRatios",
            span=(val.start, val.end),
        )
    ratios = []
    spans = []
    for item in items:
        if item.kind != "number":
            raise PlacementRefusal(
                "invalid_field",
                f"#{node.id} IFCDIRECTION.DirectionRatios expected number, got {item.kind}",
                node_id=node.id,
                entity=node.name,
                field="DirectionRatios",
                span=(item.start, item.end),
            )
        ratios.append(
            exact_number(
                item.data,
                node_id=node.id,
                entity=node.name,
                field="DirectionRatios",
                span=(item.start, item.end),
            )
        )
        spans.append((item.start, item.end))
    vec = tuple(ratios)
    if vec_dot(vec, vec) == 0:
        raise PlacementRefusal(
            "zero_direction",
            f"#{node.id} IFCDIRECTION.DirectionRatios has zero magnitude",
            node_id=node.id,
            entity=node.name,
            field="DirectionRatios",
            span=(val.start, val.end),
        )
    return vec, (node.start, node.end), (val.start, val.end), tuple(spans)


def evaluate_axis_placement(graph: Graph, axis_id: int) -> AxisPlacementFrame:
    """Evaluate one IfcAxis2Placement2D or IfcAxis2Placement3D exactly."""
    node = _require_schema_node(graph, axis_id)
    if node.name == "IFCAXIS2PLACEMENT2D":
        loc_val, loc_id = _read_ref_field(graph, node, "Location", optional=False)
        origin, loc_span, coord_spans = _read_point(
            graph,
            loc_id,
            expected_dim=2,
            referrer=node,
            referrer_field="Location",
            ref_span=(loc_val.start, loc_val.end),
        )
        loc_prov = PointProvenance(
            point=loc_id,
            reference=(loc_val.start, loc_val.end),
            span=loc_span,
            coordinates=coord_spans,
        )
        ref_val, ref_id = _read_ref_field(graph, node, "RefDirection", optional=True)
        if ref_id is None:
            x_axis = (Fraction(1), Fraction(0))
            y_axis = (Fraction(0), Fraction(1))
            ref_prov = DirectionProvenance(default=True, span=(ref_val.start, ref_val.end))
        else:
            raw_ref, dir_span, ratios_span, ratio_spans = _read_direction(
                graph,
                ref_id,
                expected_dim=2,
                referrer=node,
                referrer_field="RefDirection",
                ref_span=(ref_val.start, ref_val.end),
            )
            x_axis = _normalize_exact(
                raw_ref,
                node_id=ref_id,
                entity="IFCDIRECTION",
                field="DirectionRatios",
                span=ratios_span,
                label="IFCAXIS2PLACEMENT2D.RefDirection",
            )
            y_axis = (-x_axis[1], x_axis[0])
            ref_prov = DirectionProvenance(
                default=False,
                span=dir_span,
                direction=ref_id,
                reference=(ref_val.start, ref_val.end),
                ratios=ratio_spans,
            )
        axes = (x_axis, y_axis)
        assert is_right_handed_orthonormal(axes)
        return AxisPlacementFrame(
            id=node.id,
            entity=node.name,
            span=(node.start, node.end),
            dimension=2,
            origin=origin,
            axes=axes,
            location=loc_prov,
            ref_direction=ref_prov,
        )

    if node.name == "IFCAXIS2PLACEMENT3D":
        loc_val, loc_id = _read_ref_field(graph, node, "Location", optional=False)
        origin, loc_span, coord_spans = _read_point(
            graph,
            loc_id,
            expected_dim=3,
            referrer=node,
            referrer_field="Location",
            ref_span=(loc_val.start, loc_val.end),
        )
        loc_prov = PointProvenance(
            point=loc_id,
            reference=(loc_val.start, loc_val.end),
            span=loc_span,
            coordinates=coord_spans,
        )
        axis_val, axis_dir_id = _read_ref_field(graph, node, "Axis", optional=True)
        ref_val, ref_dir_id = _read_ref_field(graph, node, "RefDirection", optional=True)

        axis_data = None
        if axis_dir_id is not None:
            axis_data = _read_direction(
                graph,
                axis_dir_id,
                expected_dim=3,
                referrer=node,
                referrer_field="Axis",
                ref_span=(axis_val.start, axis_val.end),
            )
        ref_data = None
        if ref_dir_id is not None:
            ref_data = _read_direction(
                graph,
                ref_dir_id,
                expected_dim=3,
                referrer=node,
                referrer_field="RefDirection",
                ref_span=(ref_val.start, ref_val.end),
            )

        # Enforce IFC4 / IFC4X3 WHERE AxisAndRefDirProvision:
        # NOT ((EXISTS(Axis)) XOR (EXISTS(RefDirection))).
        if (axis_dir_id is None) != (ref_dir_id is None):
            missing_field, missing_val = (
                ("RefDirection", ref_val) if ref_dir_id is None else ("Axis", axis_val)
            )
            raise PlacementRefusal(
                "axis_ref_direction_provision",
                f"#{node.id} IFCAXIS2PLACEMENT3D violates AxisAndRefDirProvision: "
                f"{missing_field} is omitted while the companion direction is provided",
                node_id=node.id,
                entity=node.name,
                field=missing_field,
                span=(missing_val.start, missing_val.end),
            )

        if axis_dir_id is None:
            x_axis = (Fraction(1), Fraction(0), Fraction(0))
            y_axis = (Fraction(0), Fraction(1), Fraction(0))
            z_axis = (Fraction(0), Fraction(0), Fraction(1))
            axis_prov = DirectionProvenance(default=True, span=(axis_val.start, axis_val.end))
            ref_prov = DirectionProvenance(default=True, span=(ref_val.start, ref_val.end))
        else:
            raw_axis, axis_span, axis_ratios_span, axis_ratio_spans = axis_data
            raw_ref, ref_span, ref_ratios_span, ref_ratio_spans = ref_data
            if vec_cross(raw_axis, raw_ref) == (Fraction(0), Fraction(0), Fraction(0)):
                raise PlacementRefusal(
                    "collinear_axes",
                    f"#{node.id} IFCAXIS2PLACEMENT3D violates AxisToRefDirPosition: "
                    "Axis and RefDirection are collinear",
                    node_id=node.id,
                    entity=node.name,
                    field="RefDirection",
                    span=(ref_val.start, ref_val.end),
                )
            z_axis = _normalize_exact(
                raw_axis,
                node_id=axis_dir_id,
                entity="IFCDIRECTION",
                field="DirectionRatios",
                span=axis_ratios_span,
                label="IFCAXIS2PLACEMENT3D.Axis",
            )
            # In IfcFirstProjAxis, V = r/||r|| and X = normalise(V - (V.Z)Z)
            # = normalise(r - (r.Z)Z) identically over R since ||r|| > 0 cancels.
            proj = vec_sub(raw_ref, vec_scale(vec_dot(raw_ref, z_axis), z_axis))
            x_axis = _normalize_exact(
                proj,
                node_id=ref_dir_id,
                entity="IFCDIRECTION",
                field="DirectionRatios",
                span=ref_ratios_span,
                label="IFCAXIS2PLACEMENT3D projected RefDirection",
            )
            y_axis = vec_cross(z_axis, x_axis)
            axis_prov = DirectionProvenance(
                default=False,
                span=axis_span,
                direction=axis_dir_id,
                reference=(axis_val.start, axis_val.end),
                ratios=axis_ratio_spans,
            )
            ref_prov = DirectionProvenance(
                default=False,
                span=ref_span,
                direction=ref_dir_id,
                reference=(ref_val.start, ref_val.end),
                ratios=ref_ratio_spans,
            )

        axes = (x_axis, y_axis, z_axis)
        assert is_right_handed_orthonormal(axes)
        return AxisPlacementFrame(
            id=node.id,
            entity=node.name,
            span=(node.start, node.end),
            dimension=3,
            origin=origin,
            axes=axes,
            location=loc_prov,
            ref_direction=ref_prov,
            axis=axis_prov,
        )

    raise PlacementRefusal(
        "invalid_entity",
        f"#{node.id} expected IFCAXIS2PLACEMENT2D or IFCAXIS2PLACEMENT3D, got {node.name}",
        node_id=node.id,
        entity=node.name,
        span=(node.start, node.end),
    )


def _compose_step(parent: PlacementResult | None, step: PlacementStep) -> PlacementResult:
    frame = step.relative_placement
    if parent is None:
        return PlacementResult(
            placement=step.id,
            local_dimension=frame.dimension,
            dimension=frame.dimension,
            origin=frame.origin,
            axes=frame.axes,
            matrix=homogeneous_matrix(frame.origin, frame.axes),
            chain=(step,),
        )

    # Enforce WR21 (IfcCorrectLocalPlacement): a 3D IfcLocalPlacement may only
    # be placed relative to a 3D IfcLocalPlacement.
    if frame.dimension == 3 and parent.local_dimension != 3:
        raise PlacementRefusal(
            "placement_dimension_mismatch",
            f"#{step.id} IFCLOCALPLACEMENT violates WR21 (IfcCorrectLocalPlacement): "
            f"3D RelativePlacement cannot be relative to 2D placement #{parent.placement}",
            node_id=step.id,
            entity=step.entity,
            field="RelativePlacement",
            span=step.relative_placement_ref_span,
        )

    if parent.dimension == 2 and frame.dimension == 2:
        new_origin = _apply_affine(parent.origin, parent.axes, frame.origin)
        new_axes = tuple(_apply_linear(parent.axes, col) for col in frame.axes)
        new_dim = 2
    elif parent.dimension == 3 and frame.dimension == 3:
        new_origin = _apply_affine(parent.origin, parent.axes, frame.origin)
        new_axes = tuple(_apply_linear(parent.axes, col) for col in frame.axes)
        new_dim = 3
    else:
        # 2D child embedded in 3D parent's local XY plane (z = 0, Z = (0,0,1)).
        child_origin_3d = (frame.origin[0], frame.origin[1], Fraction(0))
        child_axes_3d = (
            (frame.axes[0][0], frame.axes[0][1], Fraction(0)),
            (frame.axes[1][0], frame.axes[1][1], Fraction(0)),
            (Fraction(0), Fraction(0), Fraction(1)),
        )
        new_origin = _apply_affine(parent.origin, parent.axes, child_origin_3d)
        new_axes = tuple(_apply_linear(parent.axes, col) for col in child_axes_3d)
        new_dim = 3

    assert is_right_handed_orthonormal(new_axes)
    return PlacementResult(
        placement=step.id,
        local_dimension=frame.dimension,
        dimension=new_dim,
        origin=new_origin,
        axes=new_axes,
        matrix=homogeneous_matrix(new_origin, new_axes),
        chain=parent.chain + (step,),
    )


def evaluate_placement(
    graph: Graph,
    placement_id: int,
    *,
    max_depth: int | None = None,
    _cache: dict[int, PlacementResult] | None = None,
    _axis_cache: dict[int, AxisPlacementFrame | PlacementRefusal] | None = None,
) -> PlacementResult:
    """Evaluate an IfcLocalPlacement chain into an exact Fraction transform."""
    if _cache is not None and placement_id in _cache:
        cached = _cache[placement_id]
        if max_depth is not None and cached.depth > max_depth:
            raise PlacementRefusal(
                "depth_limit",
                f"#{placement_id} placement chain depth {cached.depth} exceeds max_depth={max_depth}",
                node_id=placement_id,
                entity="IFCLOCALPLACEMENT",
                field="PlacementRelTo",
                span=cached.chain[-1].placement_rel_to_span,
            )
        return cached

    # Phase 1: walk PlacementRelTo links from target up to root (or cached
    # acyclic ancestor), detecting cycles and unsupported placement types first.
    path = []
    seen: dict[int, int] = {}
    base: PlacementResult | None = None
    cur: int | None = placement_id

    while cur is not None:
        if _cache is not None and cur in _cache:
            base = _cache[cur]
            break
        node = _require_schema_node(graph, cur)
        if node.name != "IFCLOCALPLACEMENT":
            if graph.subtype(node.name, "IFCOBJECTPLACEMENT"):
                raise PlacementRefusal(
                    "unsupported_placement",
                    f"#{node.id} {node.name} is not supported; only IFCLOCALPLACEMENT chains are evaluated",
                    node_id=node.id,
                    entity=node.name,
                    span=(node.start, node.end),
                )
            raise PlacementRefusal(
                "invalid_entity",
                f"#{node.id} expected IFCLOCALPLACEMENT, got {node.name}",
                node_id=node.id,
                entity=node.name,
                span=(node.start, node.end),
            )

        rel_to_val, parent_id = _read_ref_field(graph, node, "PlacementRelTo", optional=True)
        rel_val, axis_id = _read_ref_field(graph, node, "RelativePlacement", optional=False)
        seen[cur] = len(path)
        path.append((node, rel_to_val, parent_id, rel_val, axis_id))

        if max_depth is not None and len(path) > max_depth:
            raise PlacementRefusal(
                "depth_limit",
                f"#{placement_id} placement chain exceeds max_depth={max_depth}",
                node_id=node.id,
                entity=node.name,
                field="PlacementRelTo",
                span=(rel_to_val.start, rel_to_val.end),
            )

        if parent_id is not None:
            if parent_id in seen:
                cycle = tuple(entry[0].id for entry in path[seen[parent_id]:]) + (parent_id,)
                raise PlacementRefusal(
                    "placement_cycle",
                    f"placement cycle detected: {' -> '.join(f'#{cid}' for cid in cycle)}",
                    node_id=node.id,
                    entity=node.name,
                    field="PlacementRelTo",
                    span=(rel_to_val.start, rel_to_val.end),
                    cycle=cycle,
                )
            parent_node = graph.nodes[parent_id]
            if parent_node.name != "IFCLOCALPLACEMENT":
                parent_spec = graph.entities.get(parent_node.name)
                if (
                    parent_spec is not None
                    and not parent_spec["abstract"]
                    and graph.subtype(parent_node.name, "IFCOBJECTPLACEMENT")
                ):
                    raise PlacementRefusal(
                        "unsupported_placement",
                        f"#{parent_node.id} {parent_node.name} (referenced by #{node.id}) "
                        "is not supported; only IFCLOCALPLACEMENT chains are evaluated",
                        node_id=parent_node.id,
                        entity=parent_node.name,
                        span=(parent_node.start, parent_node.end),
                    )
                raise PlacementRefusal(
                    "invalid_entity",
                    f"#{node.id} IFCLOCALPLACEMENT.PlacementRelTo expected concrete IFCOBJECTPLACEMENT, "
                    f"got #{parent_node.id} {parent_node.name}",
                    node_id=node.id,
                    entity=node.name,
                    field="PlacementRelTo",
                    span=(rel_to_val.start, rel_to_val.end),
                )
        cur = parent_id

    total_depth = len(path) + (base.depth if base is not None else 0)
    if max_depth is not None and total_depth > max_depth:
        leaf = path[0]
        raise PlacementRefusal(
            "depth_limit",
            f"#{placement_id} placement chain depth {total_depth} exceeds max_depth={max_depth}",
            node_id=leaf[0].id,
            entity=leaf[0].name,
            field="PlacementRelTo",
            span=(leaf[1].start, leaf[1].end),
        )

    # Phase 2: evaluate and compose from outermost ancestor down to target.
    result = base
    for node, rel_to_val, parent_id, rel_val, axis_id in reversed(path):
        if _axis_cache is not None and axis_id in _axis_cache:
            cached_frame = _axis_cache[axis_id]
            if isinstance(cached_frame, PlacementRefusal):
                raise cached_frame
            frame = cached_frame
        else:
            axis_node = graph.nodes[axis_id]
            if axis_node.name not in ("IFCAXIS2PLACEMENT2D", "IFCAXIS2PLACEMENT3D"):
                raise PlacementRefusal(
                    "invalid_entity",
                    f"#{node.id} IFCLOCALPLACEMENT.RelativePlacement expected "
                    f"IFCAXIS2PLACEMENT2D or IFCAXIS2PLACEMENT3D, got #{axis_node.id} {axis_node.name}",
                    node_id=node.id,
                    entity=node.name,
                    field="RelativePlacement",
                    span=(rel_val.start, rel_val.end),
                )
            try:
                frame = evaluate_axis_placement(graph, axis_id)
            except PlacementRefusal as err:
                if _axis_cache is not None:
                    _axis_cache[axis_id] = err
                raise
            if _axis_cache is not None:
                _axis_cache[axis_id] = frame
        step = PlacementStep(
            id=node.id,
            entity=node.name,
            span=(node.start, node.end),
            placement_rel_to=parent_id,
            placement_rel_to_span=(rel_to_val.start, rel_to_val.end),
            relative_placement_ref_span=(rel_val.start, rel_val.end),
            relative_placement=frame,
        )
        result = _compose_step(result, step)
        if _cache is not None:
            _cache[node.id] = result

    assert result is not None
    return result


def transform_coordinates(
    placement: PlacementResult,
    coords: tuple[Fraction, ...],
) -> tuple[Fraction, ...]:
    """Transform exact Fraction local coordinates through an evaluated placement."""
    if any(isinstance(c, float) for c in coords):
        raise TypeError("transform_coordinates requires exact Fraction coordinates, not float")
    exact_coords = tuple(c if isinstance(c, Fraction) else Fraction(c) for c in coords)
    if len(exact_coords) != placement.local_dimension:
        raise PlacementRefusal(
            "point_dimension_mismatch",
            f"point dimension {len(exact_coords)} does not match placement #{placement.placement} "
            f"local dimension {placement.local_dimension}",
            node_id=placement.placement,
            entity="IFCLOCALPLACEMENT",
        )
    if placement.dimension == 3 and placement.local_dimension == 2:
        local = (exact_coords[0], exact_coords[1], Fraction(0))
    else:
        local = exact_coords
    return _apply_affine(placement.origin, placement.axes, local)


def transform_point(
    graph: Graph,
    placement_id: int,
    point_id: int,
    *,
    max_depth: int | None = None,
) -> TransformedPoint:
    """Transform an IFCCARTESIANPOINT instance through an IfcLocalPlacement chain."""
    result = evaluate_placement(graph, placement_id, max_depth=max_depth)
    coords, point_span, coord_spans = _read_point(graph, point_id)
    if len(coords) != result.local_dimension:
        pt_node = graph.nodes[point_id]
        val = pt_node.attributes["Coordinates"]
        raise PlacementRefusal(
            "point_dimension_mismatch",
            f"#{point_id} IFCCARTESIANPOINT has dimension {len(coords)}, "
            f"but placement #{placement_id} has local dimension {result.local_dimension}",
            node_id=point_id,
            entity="IFCCARTESIANPOINT",
            field="Coordinates",
            span=(val.start, val.end),
        )
    world = transform_coordinates(result, coords)
    return TransformedPoint(
        placement=placement_id,
        local_dimension=result.local_dimension,
        dimension=result.dimension,
        local_coordinates=coords,
        world_coordinates=world,
        placement_result=result,
        point=point_id,
        point_span=point_span,
        coordinate_spans=coord_spans,
    )


def audit_placements(graph: Graph, *, max_depth: int | None = None) -> dict:
    """Audit all IfcObjectPlacement instances in a Graph without approximations."""
    resolved: dict[int, PlacementResult] = {}
    axis_cache: dict[int, AxisPlacementFrame | PlacementRefusal] = {}
    refusals: list[dict] = []
    refusal_counts: Counter[str] = Counter()
    by_dimension = {"2d": 0, "3d": 0, "2d_in_3d": 0}
    local_placements = 0
    other_object_placements = 0
    non_identity_rotation = 0
    max_chain_depth = 0

    for node in graph.nodes.values():
        if not graph.subtype(node.name, "IFCOBJECTPLACEMENT"):
            continue
        if node.name == "IFCLOCALPLACEMENT":
            local_placements += 1
        else:
            other_object_placements += 1
        try:
            res = evaluate_placement(
                graph,
                node.id,
                max_depth=max_depth,
                _cache=resolved,
                _axis_cache=axis_cache,
            )
        except PlacementRefusal as err:
            refusal_counts[err.code] += 1
            refusals.append({"placement": node.id, **err.to_dict()})
            continue
        if res.dimension == 2:
            by_dimension["2d"] += 1
        elif res.local_dimension == 2:
            by_dimension["2d_in_3d"] += 1
        else:
            by_dimension["3d"] += 1
        if not is_identity_rotation(res.axes):
            non_identity_rotation += 1
        if res.depth > max_chain_depth:
            max_chain_depth = res.depth

    total = local_placements + other_object_placements
    return {
        "schema": graph.schema,
        "arithmetic": "exact_fraction",
        "total_object_placements": total,
        "local_placements": local_placements,
        "other_object_placements": other_object_placements,
        "resolved": len(resolved),
        "refused": len(refusals),
        "by_dimension": by_dimension,
        "non_identity_rotation": non_identity_rotation,
        "max_chain_depth": max_chain_depth,
        "refusal_counts": dict(sorted(refusal_counts.items())),
        "refusals": refusals,
        "results": resolved,
    }


def load_graph(
    source: bytes,
    schema: Path,
    columns: Path = DIST / "ifc-columns",
    objects: Path = DIST / "ifc-objects",
    *,
    strict: bool = False,
) -> Graph:
    """Load a Graph via Graph.read (strict=True) or Graph._project (strict=False)."""
    if strict:
        return Graph.read(source, schema, columns, objects)
    return Graph._project(source, schema, columns, objects)


def _parse_coords_arg(raw: str) -> tuple[Fraction, ...]:
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) not in (2, 3) or any(not p for p in parts):
        raise ValueError(f"--coords expects 2 or 3 comma-separated decimals, got {raw!r}")
    return tuple(exact_number(p, field="coords") for p in parts)


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True, help="pinned EXPRESS file to apply explicitly")
    cli.add_argument("--columns", type=Path, default=DIST / "ifc-columns")
    cli.add_argument("--objects", type=Path, default=DIST / "ifc-objects")
    cli.add_argument("--id", type=int, help="evaluate one IfcLocalPlacement chain")
    cli.add_argument("--point", type=int, help="transform an IFCCARTESIANPOINT ID through --id")
    cli.add_argument("--coords", type=str, help="transform comma-separated decimal coords through --id")
    cli.add_argument("--summary", action="store_true", help="emit JSON counts of resolvable and refused placements")
    cli.add_argument("--report", action="store_true", help="emit JSON counts and refusal details, exit 1 if any refused")
    cli.add_argument("--strict", action="store_true", help="require whole-file Graph.read schema validation before placement evaluation")
    cli.add_argument("--max-depth", type=int, default=None, help="optional maximum placement chain depth")
    args = cli.parse_args(argv)

    if args.point is not None and args.coords is not None:
        cli.error("--point and --coords cannot be combined")
    if (args.point is not None or args.coords is not None) and args.id is None:
        cli.error("--point and --coords require --id")
    if args.summary and args.report:
        cli.error("--summary and --report cannot be combined")
    if (args.summary or args.report) and args.id is not None:
        cli.error("--summary and --report cannot be combined with --id")

    graph_mode = "validated" if args.strict else "projected"
    try:
        graph = load_graph(
            args.model.read_bytes(),
            args.schema,
            args.columns,
            args.objects,
            strict=args.strict,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error), "graph_mode": graph_mode}))
        return 1

    if args.id is not None:
        try:
            if args.point is not None:
                transformed = transform_point(graph, args.id, args.point, max_depth=args.max_depth)
                payload = {"status": "resolved", "graph_mode": graph_mode, **transformed.to_dict()}
            elif args.coords is not None:
                local = _parse_coords_arg(args.coords)
                res = evaluate_placement(graph, args.id, max_depth=args.max_depth)
                world = transform_coordinates(res, local)
                transformed = TransformedPoint(
                    placement=args.id,
                    local_dimension=res.local_dimension,
                    dimension=res.dimension,
                    local_coordinates=local,
                    world_coordinates=world,
                    placement_result=res,
                )
                payload = {"status": "resolved", "graph_mode": graph_mode, **transformed.to_dict()}
            else:
                res = evaluate_placement(graph, args.id, max_depth=args.max_depth)
                payload = {"status": "resolved", "graph_mode": graph_mode, **res.to_dict()}
        except PlacementRefusal as refusal:
            print(
                json.dumps(
                    {
                        "status": "refused",
                        "graph_mode": graph_mode,
                        "placement": args.id,
                        "refusal": refusal.to_dict(),
                    }
                )
            )
            return 1
        except ValueError as error:
            print(json.dumps({"error": str(error), "graph_mode": graph_mode}))
            return 1
        print(json.dumps(payload))
        return 0

    audit = audit_placements(graph, max_depth=args.max_depth)
    results = audit.pop("results")
    refusals = audit.pop("refusals")
    summary_payload = {"graph_mode": graph_mode, **audit}

    if args.summary:
        print(json.dumps(summary_payload))
        return 0

    if args.report:
        print(json.dumps({**summary_payload, "refusals": refusals}))
        return int(bool(refusals))

    refusal_by_id = {entry["placement"]: entry for entry in refusals}
    for node in graph.nodes.values():
        if not graph.subtype(node.name, "IFCOBJECTPLACEMENT"):
            continue
        if node.id in results:
            row = {"status": "resolved", "graph_mode": graph_mode, **results[node.id].to_dict()}
        else:
            row = {"status": "refused", "graph_mode": graph_mode, "refusal": refusal_by_id[node.id]}
        print(json.dumps(row, separators=(",", ":")))
    return int(bool(refusals))


if __name__ == "__main__":
    sys.exit(main())
