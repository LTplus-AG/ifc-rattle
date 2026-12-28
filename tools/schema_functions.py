"""EXPRESS schema functions for entity WHERE rules across pinned IFC revisions.

Implements IfcShapeRepresentationTypes (including IfcCurveDim, IfcPointDim,
IfcSegmentDim, IfcPointListDim, and IfcSurface.Dim) and IfcCorrectDimensions
(including IfcSIUnit derived dimensions via IfcDimensionsForSIUnit) for both
pinned EXPRESS revisions:
- IFC4_ADD2_TC1
- IFC4X3_DEV_923b0514

This is tested Python built on typed_graph.Graph._project (no Rattle proof).
The evaluator preserves indeterminate results as None. Unsupported revisions, missing or
malformed graph nodes/attributes, abstract unit entities, and cyclic dimension
chains raise NotImplementedError so callers can report them explicitly.
"""

from __future__ import annotations

import re

SUPPORTED_SCHEMAS = frozenset({"IFC4_ADD2_TC1", "IFC4X3_DEV_923b0514"})

_INTEGER_RE = re.compile(r"^[+-]?[0-9]+$")

_DIMENSIONAL_EXPONENT_FIELDS = (
    "LengthExponent",
    "MassExponent",
    "TimeExponent",
    "ElectricCurrentExponent",
    "ThermodynamicTemperatureExponent",
    "AmountOfSubstanceExponent",
    "LuminousIntensityExponent",
)

# Identical across IFC4_ADD2_TC1.exp and IFC4X3.exp (29 physical unit types;
# the 30th IfcUnitEnum member, USERDEFINED, falls into OTHERWISE -> UNKNOWN).
UNIT_TYPE_DIMENSIONS: dict[str, tuple[int, int, int, int, int, int, int]] = {
    "LENGTHUNIT": (1, 0, 0, 0, 0, 0, 0),
    "MASSUNIT": (0, 1, 0, 0, 0, 0, 0),
    "TIMEUNIT": (0, 0, 1, 0, 0, 0, 0),
    "ELECTRICCURRENTUNIT": (0, 0, 0, 1, 0, 0, 0),
    "THERMODYNAMICTEMPERATUREUNIT": (0, 0, 0, 0, 1, 0, 0),
    "AMOUNTOFSUBSTANCEUNIT": (0, 0, 0, 0, 0, 1, 0),
    "LUMINOUSINTENSITYUNIT": (0, 0, 0, 0, 0, 0, 1),
    "PLANEANGLEUNIT": (0, 0, 0, 0, 0, 0, 0),
    "SOLIDANGLEUNIT": (0, 0, 0, 0, 0, 0, 0),
    "AREAUNIT": (2, 0, 0, 0, 0, 0, 0),
    "VOLUMEUNIT": (3, 0, 0, 0, 0, 0, 0),
    "ABSORBEDDOSEUNIT": (2, 0, -2, 0, 0, 0, 0),
    "RADIOACTIVITYUNIT": (0, 0, -1, 0, 0, 0, 0),
    "ELECTRICCAPACITANCEUNIT": (-2, -1, 4, 2, 0, 0, 0),
    "DOSEEQUIVALENTUNIT": (2, 0, -2, 0, 0, 0, 0),
    "ELECTRICCHARGEUNIT": (0, 0, 1, 1, 0, 0, 0),
    "ELECTRICCONDUCTANCEUNIT": (-2, -1, 3, 2, 0, 0, 0),
    "ELECTRICVOLTAGEUNIT": (2, 1, -3, -1, 0, 0, 0),
    "ELECTRICRESISTANCEUNIT": (2, 1, -3, -2, 0, 0, 0),
    "ENERGYUNIT": (2, 1, -2, 0, 0, 0, 0),
    "FORCEUNIT": (1, 1, -2, 0, 0, 0, 0),
    "FREQUENCYUNIT": (0, 0, -1, 0, 0, 0, 0),
    "INDUCTANCEUNIT": (2, 1, -2, -2, 0, 0, 0),
    "ILLUMINANCEUNIT": (-2, 0, 0, 0, 0, 0, 1),
    "LUMINOUSFLUXUNIT": (0, 0, 0, 0, 0, 0, 1),
    "MAGNETICFLUXUNIT": (2, 1, -2, -1, 0, 0, 0),
    "MAGNETICFLUXDENSITYUNIT": (0, 1, -2, -1, 0, 0, 0),
    "POWERUNIT": (2, 1, -3, 0, 0, 0, 0),
    "PRESSUREUNIT": (-1, 1, -2, 0, 0, 0, 0),
}

# Identical across IFC4_ADD2_TC1.exp (IfcDimensionsForSiUnit) and IFC4X3.exp
# (IfcDimensionsForSIUnit), covering all 30 IfcSIUnitName enumerators.
SI_UNIT_DIMENSIONS: dict[str, tuple[int, int, int, int, int, int, int]] = {
    "METRE": (1, 0, 0, 0, 0, 0, 0),
    "SQUARE_METRE": (2, 0, 0, 0, 0, 0, 0),
    "CUBIC_METRE": (3, 0, 0, 0, 0, 0, 0),
    "GRAM": (0, 1, 0, 0, 0, 0, 0),
    "SECOND": (0, 0, 1, 0, 0, 0, 0),
    "AMPERE": (0, 0, 0, 1, 0, 0, 0),
    "KELVIN": (0, 0, 0, 0, 1, 0, 0),
    "MOLE": (0, 0, 0, 0, 0, 1, 0),
    "CANDELA": (0, 0, 0, 0, 0, 0, 1),
    "RADIAN": (0, 0, 0, 0, 0, 0, 0),
    "STERADIAN": (0, 0, 0, 0, 0, 0, 0),
    "HERTZ": (0, 0, -1, 0, 0, 0, 0),
    "NEWTON": (1, 1, -2, 0, 0, 0, 0),
    "PASCAL": (-1, 1, -2, 0, 0, 0, 0),
    "JOULE": (2, 1, -2, 0, 0, 0, 0),
    "WATT": (2, 1, -3, 0, 0, 0, 0),
    "COULOMB": (0, 0, 1, 1, 0, 0, 0),
    "VOLT": (2, 1, -3, -1, 0, 0, 0),
    "FARAD": (-2, -1, 4, 2, 0, 0, 0),
    "OHM": (2, 1, -3, -2, 0, 0, 0),
    "SIEMENS": (-2, -1, 3, 2, 0, 0, 0),
    "WEBER": (2, 1, -2, -1, 0, 0, 0),
    "TESLA": (0, 1, -2, -1, 0, 0, 0),
    "HENRY": (2, 1, -2, -2, 0, 0, 0),
    "DEGREE_CELSIUS": (0, 0, 0, 0, 1, 0, 0),
    "LUMEN": (0, 0, 0, 0, 0, 0, 1),
    "LUX": (-2, 0, 0, 0, 0, 0, 1),
    "BECQUEREL": (0, 0, -1, 0, 0, 0, 0),
    "GRAY": (2, 0, -2, 0, 0, 0, 0),
    "SIEVERT": (2, 0, -2, 0, 0, 0, 0),
}

_SIMPLE_REP_TYPES_COMMON: dict[str, tuple[str, ...]] = {
    "PointCloud": ("IFCCARTESIANPOINTLIST3D",),
    "Curve": ("IFCCURVE",),
    "Surface": ("IFCSURFACE",),
    "FillArea": ("IFCANNOTATIONFILLAREA",),
    "Text": ("IFCTEXTLITERAL",),
    "AdvancedSurface": ("IFCBSPLINESURFACE",),
    "GeometricSet": ("IFCGEOMETRICSET", "IFCPOINT", "IFCCURVE", "IFCSURFACE"),
    "Tessellation": ("IFCTESSELLATEDITEM",),
    "SurfaceOrSolidModel": (
        "IFCTESSELLATEDITEM",
        "IFCSHELLBASEDSURFACEMODEL",
        "IFCFACEBASEDSURFACEMODEL",
        "IFCSOLIDMODEL",
    ),
    "SurfaceModel": (
        "IFCTESSELLATEDITEM",
        "IFCSHELLBASEDSURFACEMODEL",
        "IFCFACEBASEDSURFACEMODEL",
    ),
    "SolidModel": ("IFCSOLIDMODEL",),
    "CSG": ("IFCBOOLEANRESULT", "IFCCSGPRIMITIVE3D", "IFCCSGSOLID"),
    "Clipping": ("IFCCSGSOLID", "IFCBOOLEANCLIPPINGRESULT"),
    "Brep": ("IFCFACETEDBREP",),
    "AdvancedBrep": ("IFCMANIFOLDSOLIDBREP",),
    "SectionedSpine": ("IFCSECTIONEDSPINE",),
    "LightSource": ("IFCLIGHTSOURCE",),
    "MappedRepresentation": ("IFCMAPPEDITEM",),
}

_SIMPLE_REP_TYPES_BY_SCHEMA: dict[str, dict[str, tuple[str, ...]]] = {
    "IFC4_ADD2_TC1": {
        **_SIMPLE_REP_TYPES_COMMON,
        "Point": ("IFCPOINT",),
        "AdvancedSweptSolid": ("IFCSWEPTAREASOLID", "IFCSWEPTDISKSOLID"),
    },
    "IFC4X3_DEV_923b0514": {
        **_SIMPLE_REP_TYPES_COMMON,
        "Point": ("IFCPOINT", "IFCCARTESIANPOINTLIST"),
        "Segment": ("IFCSEGMENT",),
        "SectionedSurface": ("IFCSECTIONEDSURFACE",),
        "AdvancedSweptSolid": (
            "IFCSWEPTAREASOLID",
            "IFCSWEPTDISKSOLID",
            "IFCSECTIONEDSOLIDHORIZONTAL",
        ),
    },
}

_ANNOTATION2D_TYPES = (
    "IFCPOINT",
    "IFCCURVE",
    "IFCGEOMETRICCURVESET",
    "IFCANNOTATIONFILLAREA",
    "IFCTEXTLITERAL",
)

_SWEPT_SOLID_INCLUDED = ("IFCEXTRUDEDAREASOLID", "IFCREVOLVEDAREASOLID")
_SWEPT_SOLID_EXCLUDED = ("IFCEXTRUDEDAREASOLIDTAPERED", "IFCREVOLVEDAREASOLIDTAPERED")


def _require_schema(graph) -> str:
    schema = getattr(graph, "schema", None)
    if schema not in SUPPORTED_SCHEMAS:
        raise NotImplementedError(f"unsupported schema {schema!r}")
    return schema


def _require_node(graph, ident: int, *, allow_abstract: bool = True):
    if not isinstance(ident, int) or isinstance(ident, bool):
        raise NotImplementedError(f"invalid entity id {ident!r}")
    node = graph.nodes.get(ident)
    if node is None:
        raise NotImplementedError(f"missing entity #{ident}")
    spec = graph.entities.get(node.name)
    if spec is None:
        raise NotImplementedError(f"unknown entity {node.name} at #{ident}")
    if not allow_abstract and spec["abstract"]:
        raise NotImplementedError(f"abstract entity {node.name} at #{ident}")
    return node


def _require_ref(node, field: str) -> int:
    val = node.attributes.get(field)
    if val is None or val.kind != "ref":
        raise NotImplementedError(f"expected reference in {node.name}.{field} at #{node.id}")
    return val.data


def _require_first_ref(node, field: str) -> int:
    val = node.attributes.get(field)
    if val is None or val.kind != "list" or not val.data:
        raise NotImplementedError(f"expected non-empty list in {node.name}.{field} at #{node.id}")
    first = val.data[0]
    if first.kind != "ref":
        raise NotImplementedError(f"expected reference element in {node.name}.{field} at #{node.id}")
    return first.data


def _require_enum(node, field: str) -> str:
    val = node.attributes.get(field)
    if (
        val is None
        or val.kind != "enum"
        or not isinstance(val.data, str)
        or len(val.data) < 3
        or not (val.data.startswith(".") and val.data.endswith("."))
    ):
        raise NotImplementedError(f"expected enum in {node.name}.{field} at #{node.id}")
    return val.data[1:-1].upper()


def _point_list_dim(graph, ident: int) -> int | None:
    node = _require_node(graph, ident, allow_abstract=False)
    if not graph.subtype(node.name, "IFCCARTESIANPOINTLIST"):
        raise NotImplementedError(f"expected IfcCartesianPointList at #{ident}, got {node.name}")
    if graph.subtype(node.name, "IFCCARTESIANPOINTLIST2D"):
        return 2
    if graph.subtype(node.name, "IFCCARTESIANPOINTLIST3D"):
        return 3
    return None


def _point_dim(graph, ident: int, visiting: set[int]) -> int | None:
    if ident in visiting:
        raise NotImplementedError(f"cyclic dimension dependency at #{ident}")
    node = _require_node(graph, ident, allow_abstract=False)
    if not graph.subtype(node.name, "IFCPOINT"):
        raise NotImplementedError(f"expected IfcPoint at #{ident}, got {node.name}")
    visiting.add(ident)
    try:
        if graph.subtype(node.name, "IFCCARTESIANPOINT"):
            coords = node.attributes.get("Coordinates")
            if coords is None or coords.kind != "list" or not coords.data:
                raise NotImplementedError(f"invalid Coordinates on {node.name} at #{ident}")
            return len(coords.data)
        if graph.schema == "IFC4X3_DEV_923b0514" and graph.subtype(
            node.name, "IFCPOINTBYDISTANCEEXPRESSION"
        ):
            return _curve_dim(graph, _require_ref(node, "BasisCurve"), visiting)
        if graph.subtype(node.name, "IFCPOINTONCURVE"):
            return _curve_dim(graph, _require_ref(node, "BasisCurve"), visiting)
        if graph.subtype(node.name, "IFCPOINTONSURFACE"):
            surf_id = _require_ref(node, "BasisSurface")
            surf = _require_node(graph, surf_id, allow_abstract=False)
            if not graph.subtype(surf.name, "IFCSURFACE"):
                raise NotImplementedError(f"expected IfcSurface at #{surf_id}, got {surf.name}")
            return 3
        return None
    finally:
        visiting.remove(ident)


def _placement_dim(graph, ident: int, visiting: set[int]) -> int | None:
    if ident in visiting:
        raise NotImplementedError(f"cyclic dimension dependency at #{ident}")
    node = _require_node(graph, ident, allow_abstract=False)
    if not graph.subtype(node.name, "IFCPLACEMENT"):
        raise NotImplementedError(f"expected IfcPlacement at #{ident}, got {node.name}")
    visiting.add(ident)
    try:
        return _point_dim(graph, _require_ref(node, "Location"), visiting)
    finally:
        visiting.remove(ident)


def _segment_dim(graph, ident: int, visiting: set[int]) -> int | None:
    if ident in visiting:
        raise NotImplementedError(f"cyclic dimension dependency at #{ident}")
    node = _require_node(graph, ident, allow_abstract=False)
    visiting.add(ident)
    try:
        if graph.schema == "IFC4X3_DEV_923b0514":
            if not graph.subtype(node.name, "IFCSEGMENT"):
                raise NotImplementedError(f"expected IfcSegment at #{ident}, got {node.name}")
            if graph.subtype(node.name, "IFCCURVESEGMENT") or graph.subtype(
                node.name, "IFCCOMPOSITECURVESEGMENT"
            ):
                return _curve_dim(graph, _require_ref(node, "ParentCurve"), visiting)
            return None
        if not graph.subtype(node.name, "IFCCOMPOSITECURVESEGMENT"):
            raise NotImplementedError(
                f"expected IfcCompositeCurveSegment at #{ident}, got {node.name}"
            )
        return _curve_dim(graph, _require_ref(node, "ParentCurve"), visiting)
    finally:
        visiting.remove(ident)


def _curve_dim(graph, ident: int, visiting: set[int]) -> int | None:
    """Evaluate EXPRESS IfcCurveDim(Curve) for the graph's pinned revision."""
    if ident in visiting:
        raise NotImplementedError(f"cyclic dimension dependency at #{ident}")
    node = _require_node(graph, ident, allow_abstract=False)
    if not graph.subtype(node.name, "IFCCURVE"):
        raise NotImplementedError(f"expected IfcCurve at #{ident}, got {node.name}")
    name = node.name
    is_4x3 = graph.schema == "IFC4X3_DEV_923b0514"
    visiting.add(ident)
    try:
        if graph.subtype(name, "IFCLINE"):
            return _point_dim(graph, _require_ref(node, "Pnt"), visiting)
        if graph.subtype(name, "IFCCONIC"):
            return _placement_dim(graph, _require_ref(node, "Position"), visiting)
        if graph.subtype(name, "IFCPOLYLINE"):
            return _point_dim(graph, _require_first_ref(node, "Points"), visiting)
        if graph.subtype(name, "IFCTRIMMEDCURVE"):
            return _curve_dim(graph, _require_ref(node, "BasisCurve"), visiting)
        if is_4x3 and graph.subtype(name, "IFCGRADIENTCURVE"):
            return 3
        if is_4x3 and graph.subtype(name, "IFCSEGMENTEDREFERENCECURVE"):
            return 3
        if graph.subtype(name, "IFCCOMPOSITECURVE"):
            return _segment_dim(graph, _require_first_ref(node, "Segments"), visiting)
        if graph.subtype(name, "IFCBSPLINECURVE"):
            return _point_dim(graph, _require_first_ref(node, "ControlPointsList"), visiting)
        if graph.subtype(name, "IFCOFFSETCURVE2D"):
            return 2
        if graph.subtype(name, "IFCOFFSETCURVE3D"):
            return 3
        if is_4x3 and graph.subtype(name, "IFCOFFSETCURVEBYDISTANCES"):
            return 3
        if is_4x3 and graph.subtype(name, "IFCPOLYNOMIALCURVE"):
            coeffs_z = node.attributes.get("CoefficientsZ")
            if coeffs_z is None or (coeffs_z.kind == "marker" and coeffs_z.data != "$"):
                raise NotImplementedError(f"invalid CoefficientsZ on {name} at #{ident}")
            has_z = coeffs_z.kind != "marker"
            if not has_z and _placement_dim(graph, _require_ref(node, "Position"), visiting) == 2:
                return 2
            return 3
        if graph.subtype(name, "IFCPCURVE"):
            return 3
        if graph.subtype(name, "IFCINDEXEDPOLYCURVE"):
            return _point_list_dim(graph, _require_ref(node, "Points"))
        if is_4x3 and graph.subtype(name, "IFCSPIRAL"):
            return _placement_dim(graph, _require_ref(node, "Position"), visiting)
        # Matches EXPRESS `RETURN (?);` (e.g. IfcSurfaceCurve and subtypes).
        return None
    finally:
        visiting.remove(ident)


def _has_surface_element(graph, geo_set_node) -> bool:
    elements = geo_set_node.attributes.get("Elements")
    if elements is None or elements.kind != "list":
        raise NotImplementedError(
            f"invalid Elements on {geo_set_node.name} at #{geo_set_node.id}"
        )
    for elem in elements.data:
        if elem.kind != "ref":
            raise NotImplementedError(
                f"non-reference element in {geo_set_node.name}.Elements at #{geo_set_node.id}"
            )
        elem_node = _require_node(graph, elem.data)
        if graph.subtype(elem_node.name, "IFCSURFACE"):
            return True
    return False


def shape_types(graph, type_name: str, item_ids: list[int]) -> bool | None:
    """Evaluate EXPRESS IfcShapeRepresentationTypes(type_name, item_ids).

    type_name is the unquoted IfcLabel string (e.g. 'SweptSolid').
    Returns None for an indeterminate result.
    Raises NotImplementedError on unsupported schemas or malformed inputs.
    """
    schema = _require_schema(graph)
    if not isinstance(type_name, str):
        raise NotImplementedError(f"expected string RepresentationType, got {type_name!r}")
    items = [_require_node(graph, ident) for ident in item_ids]

    simple = _SIMPLE_REP_TYPES_BY_SCHEMA[schema].get(type_name)
    if simple is not None:
        return all(any(graph.subtype(n.name, target) for target in simple) for n in items)

    if type_name in ("Curve2D", "Curve3D"):
        wanted = 2 if type_name == "Curve2D" else 3
        for node in items:
            if not graph.subtype(node.name, "IFCCURVE"):
                return False
            if _curve_dim(graph, node.id, set()) != wanted:
                return False
        return True

    if type_name == "Surface2D":
        # In both pinned schemas, IfcSurface derives Dim := 3 with no overrides,
        # so no surface item satisfies Dim = 2 (Count = 0; True iff Items is empty).
        return len(items) == 0

    if type_name == "Surface3D":
        # IfcSurface derives Dim := 3 in both pinned schemas.
        return all(graph.subtype(n.name, "IFCSURFACE") for n in items)

    if type_name == "Annotation2D":
        return all(
            sum(1 for target in _ANNOTATION2D_TYPES if graph.subtype(n.name, target)) == 1
            for n in items
        )

    if type_name == "GeometricCurveSet":
        count = 0
        for node in items:
            if any(
                graph.subtype(node.name, target)
                for target in ("IFCGEOMETRICCURVESET", "IFCGEOMETRICSET", "IFCPOINT", "IFCCURVE")
            ):
                count += 1
            if graph.subtype(node.name, "IFCGEOMETRICSET") and _has_surface_element(graph, node):
                count -= 1
        return count == len(items)

    if type_name == "SweptSolid":
        return all(
            any(graph.subtype(n.name, t) for t in _SWEPT_SOLID_INCLUDED)
            and not any(graph.subtype(n.name, t) for t in _SWEPT_SOLID_EXCLUDED)
            for n in items
        )

    if type_name == "BoundingBox":
        if len(items) > 1:
            return False
        return all(graph.subtype(n.name, "IFCBOUNDINGBOX") for n in items)

    # EXPRESS `OTHERWISE : RETURN(?);` -> preserve UNKNOWN.
    return None


def _dimensional_exponents(graph, unit_node) -> tuple[int, int, int, int, int, int, int]:
    if graph.subtype(unit_node.name, "IFCSIUNIT"):
        dim_val = unit_node.attributes.get("Dimensions")
        if dim_val is None or dim_val.kind != "marker" or dim_val.data != "*":
            raise NotImplementedError(
                f"expected derived * in {unit_node.name}.Dimensions at #{unit_node.id}"
            )
        si_name = _require_enum(unit_node, "Name")
        dims = SI_UNIT_DIMENSIONS.get(si_name)
        if dims is None:
            raise NotImplementedError(f"unknown IfcSIUnitName .{si_name}. at #{unit_node.id}")
        return dims

    dim_id = _require_ref(unit_node, "Dimensions")
    dim_node = _require_node(graph, dim_id, allow_abstract=False)
    if not graph.subtype(dim_node.name, "IFCDIMENSIONALEXPONENTS"):
        raise NotImplementedError(
            f"expected IfcDimensionalExponents at #{dim_id}, got {dim_node.name}"
        )
    exponents = []
    for field in _DIMENSIONAL_EXPONENT_FIELDS:
        val = dim_node.attributes.get(field)
        if val is None or val.kind != "number" or not _INTEGER_RE.fullmatch(val.data):
            raise NotImplementedError(
                f"expected integer in {dim_node.name}.{field} at #{dim_id}"
            )
        exponents.append(int(val.data))
    return tuple(exponents)


def correct_dimensions(graph, unit_id: int) -> bool | None:
    """Evaluate EXPRESS IfcNamedUnit.WR1 -> IfcCorrectDimensions(UnitType, Dimensions).

    Supports IfcSIUnit (via derived IfcDimensionsForSIUnit(Name)) as well as
    IfcConversionBasedUnit, IfcConversionBasedUnitWithOffset, and
    IfcContextDependentUnit (via explicit IfcDimensionalExponents).
    Returns None for an indeterminate result.
    Raises NotImplementedError on unsupported schemas, non-IfcNamedUnit or
    abstract units, or malformed attributes.
    """
    _require_schema(graph)
    node = _require_node(graph, unit_id, allow_abstract=False)
    if not graph.subtype(node.name, "IFCNAMEDUNIT"):
        raise NotImplementedError(f"expected IfcNamedUnit at #{unit_id}, got {node.name}")

    unit_type = _require_enum(node, "UnitType")
    if unit_type != "USERDEFINED" and unit_type not in UNIT_TYPE_DIMENSIONS:
        raise NotImplementedError(f"unknown IfcUnitEnum .{unit_type}. at #{unit_id}")

    actual = _dimensional_exponents(graph, node)
    if unit_type == "USERDEFINED":
        # EXPRESS `OTHERWISE : RETURN (UNKNOWN);` -> preserve UNKNOWN.
        return None
    return actual == UNIT_TYPE_DIMENSIONS[unit_type]
