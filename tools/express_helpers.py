"""EXPRESS dimension and name-uniqueness helpers for entity_rules.Evaluator.

Duck-types the Evaluator interface (vm.g, vm.node, vm.isa, vm.field) and
imports only express_ast.Unsupported and schema_functions so there is no
circular dependency with entity_rules.
"""

from __future__ import annotations

from express_ast import Unsupported
import schema_functions

DIMENSION_OPS = frozenset({
    "IFCCURVEDIM",
    "IFCPOINTDIM",
    "IFCPOINTLISTDIM",
    "IFCSEGMENTDIM",
})

UNIQUE_OPS = frozenset({
    "IFCUNIQUEPROPERTYNAME",
    "IFCUNIQUEQUANTITYNAMES",
    "IFCUNIQUEDEFINITIONNAMES",
    "IFCUNIQUEPROPERTYSETNAMES",
})


def _is_typed(value) -> bool:
    return (
        hasattr(value, "name")
        and hasattr(value, "value")
        and not hasattr(value, "code")
        and not hasattr(value, "id")
    )


def _is_truth(value) -> bool:
    return (
        hasattr(value, "value")
        and hasattr(value, "code")
        and not hasattr(value, "name")
        and not hasattr(value, "id")
    )


def _unwrap(value):
    seen = set()
    while _is_typed(value):
        ident = id(value)
        if ident in seen:
            raise Unsupported("cyclic typed wrapper")
        seen.add(ident)
        value = value.value
    if _is_truth(value):
        return value.value
    return value


def _node(vm, ref):
    try:
        node = vm.node(ref)
    except KeyError as exc:
        raise Unsupported(f"missing entity #{getattr(ref, 'id', ref)}") from exc
    if node is None:
        raise Unsupported("expected instance")
    return node


def _isa(vm, ref, entity_name: str) -> bool:
    if ref is None:
        return False
    _node(vm, ref)
    return bool(vm.isa(ref, entity_name))


def _is_typed_as(vm, value, type_name: str) -> bool:
    if not _is_typed(value):
        return False
    types = getattr(getattr(vm, "g", None), "types", None)
    if not isinstance(types, dict):
        raise Unsupported("missing schema type table")
    cur = value.name.upper()
    seen = set()
    while cur in types and cur not in seen:
        if cur == type_name:
            return True
        seen.add(cur)
        nxt = types[cur]
        if not isinstance(nxt, str):
            break
        cur = nxt.upper()
    return False


def _field(vm, ref, attr_name: str):
    if ref is None:
        return None
    _node(vm, ref)
    return vm.field(ref, attr_name)


def _as_aggregate(values):
    if _is_typed(values) or _is_truth(values):
        values = _unwrap(values)
    if values is None:
        return None
    if not isinstance(values, (tuple, list, set, frozenset)):
        raise Unsupported("expected aggregate")
    return tuple(values)


def _add_hashable(target: set, value) -> None:
    try:
        target.add(value)
    except TypeError as exc:
        raise Unsupported(f"unhashable value {type(value).__name__}") from exc


def dimension(vm, op, ref):
    """Evaluate IfcCurveDim, IfcPointDim, IfcPointListDim, or IfcSegmentDim.

    Reuses schema_functions.py for both pinned IFC revisions (IFC4_ADD2_TC1
    and IFC4X3_DEV_923b0514). Returns None when ref is absent (None) or when
    the EXPRESS function returns indeterminate (e.g. IfcSurfaceCurve).
    Raises Unsupported or NotImplementedError on invalid, abstract, malformed,
    or cyclic inputs.
    """
    if not isinstance(op, str):
        raise Unsupported(f"function {op!r}")
    key = op.upper()
    if key not in DIMENSION_OPS:
        raise Unsupported("function " + op)
    schema_functions._require_schema(vm.g)
    if ref is None:
        return None
    ident = _node(vm, ref).id
    if key == "IFCCURVEDIM":
        return schema_functions._curve_dim(vm.g, ident, set())
    if key == "IFCPOINTDIM":
        return schema_functions._point_dim(vm.g, ident, set())
    if key == "IFCPOINTLISTDIM":
        return schema_functions._point_list_dim(vm.g, ident)
    return schema_functions._segment_dim(vm.g, ident, set())


def _unique_named(vm, items, expected_entity: str) -> bool:
    """Evaluate IfcUniquePropertyName or IfcUniqueQuantityNames.

    Matches both pinned EXPRESS schemas:
        REPEAT i:=1 TO HIINDEX(Properties);
          Names := Names + Properties[i].Name;
        END_REPEAT;
        RETURN (SIZEOF(Names) = SIZEOF(Properties));

    Per ISO 10303-11 §12.6.3, adding an indeterminate (?) element to a SET
    leaves the SET unchanged, so missing Name reduces SIZEOF(Names) below
    SIZEOF(Properties) and returns False without masking duplicate violations.
    """
    names = set()
    for item in items:
        if item is None:
            continue
        if not _isa(vm, item, expected_entity):
            raise Unsupported(f"expected {expected_entity}, got {_node(vm, item).name}")
        name = _unwrap(_field(vm, item, "NAME"))
        if name is not None:
            _add_hashable(names, name)
    return len(names) == len(items)


def _unique_property_set_names(vm, items) -> bool:
    """Evaluate IfcUniquePropertySetNames.

    Matches both pinned EXPRESS schemas:
        REPEAT i:=1 TO HIINDEX(Properties);
          IF '<schema>.IFCPROPERTYSET' IN TYPEOF(Properties[i]) THEN
            Names := Names + Properties[i]\IfcRoot.Name;
          ELSE
            Unnamed := Unnamed + 1;
          END_IF;
        END_REPEAT;
        RETURN (SIZEOF(Names) + Unnamed = SIZEOF(Properties));

    Only IfcPropertySet instances contribute to Names (missing Name is not
    added to Names, yielding False). Non-IfcPropertySet definitions (e.g.
    IfcElementQuantity, IfcPreDefinedPropertySet) increment Unnamed regardless
    of Name.
    """
    names = set()
    unnamed = 0
    for item in items:
        if item is None:
            unnamed += 1
            continue
        if not _isa(vm, item, "IFCPROPERTYSETDEFINITION"):
            raise Unsupported(
                f"expected IFCPROPERTYSETDEFINITION, got {_node(vm, item).name}"
            )
        if _isa(vm, item, "IFCPROPERTYSET"):
            name = _unwrap(_field(vm, item, "NAME"))
            if name is not None:
                _add_hashable(names, name)
        else:
            unnamed += 1
    return len(names) + unnamed == len(items)


def _unique_definition_names(vm, relations) -> bool:
    """Evaluate IfcUniqueDefinitionNames.

    Matches both pinned EXPRESS schemas:
        IF SIZEOF(Relations) = 0 THEN RETURN(TRUE); END_IF;
        REPEAT i:=1 TO HIINDEX(Relations);
          Definition := Relations[i].RelatingPropertyDefinition;
          IF '<schema>.IFCPROPERTYSETDEFINITION' IN TYPEOF(Definition) THEN
            Properties := Properties + Definition;
          ELSE
            IF '<schema>.IFCPROPERTYSETDEFINITIONSET' IN TYPEOF(Definition) THEN
              DefinitionSet := Definition;
              REPEAT j:= 1 TO HIINDEX(DefinitionSet);
                Properties := Properties + DefinitionSet[j];
              END_REPEAT;
            END_IF;
          END_IF;
        END_REPEAT;
        RETURN (IfcUniquePropertySetNames(Properties));
    """
    if not relations:
        return True
    properties = []
    seen = set()

    def add_definition(defn) -> None:
        if defn is None:
            return
        node = _node(vm, defn)
        if node.id not in seen:
            seen.add(node.id)
            properties.append(defn)

    for rel in relations:
        if rel is None:
            continue
        if not _isa(vm, rel, "IFCRELDEFINESBYPROPERTIES"):
            raise Unsupported(
                f"expected IFCRELDEFINESBYPROPERTIES, got {_node(vm, rel).name}"
            )
        defn = _field(vm, rel, "RELATINGPROPERTYDEFINITION")
        if defn is None:
            continue
        if _is_typed(defn):
            if _is_typed_as(vm, defn, "IFCPROPERTYSETDEFINITIONSET"):
                inner = defn.value
                if inner is None:
                    continue
                if not isinstance(inner, (tuple, list, set, frozenset)):
                    raise Unsupported("expected aggregate in IfcPropertySetDefinitionSet")
                for member in inner:
                    add_definition(member)
            continue
        if _isa(vm, defn, "IFCPROPERTYSETDEFINITION"):
            add_definition(defn)
    return _unique_property_set_names(vm, tuple(properties))


def unique(vm, op, values):
    """Evaluate EXPRESS property/quantity/definition/property-set uniqueness helpers.

    Supports IFCUNIQUEPROPERTYNAME, IFCUNIQUEQUANTITYNAMES,
    IFCUNIQUEDEFINITIONNAMES, and IFCUNIQUEPROPERTYSETNAMES across both pinned
    EXPRESS schemas (IFC4_ADD2_TC1 and IFC4X3_DEV_923b0514).
    """
    if not isinstance(op, str):
        raise Unsupported(f"function {op!r}")
    key = op.upper()
    if key not in UNIQUE_OPS:
        raise Unsupported("function " + op)
    schema_functions._require_schema(vm.g)
    items = _as_aggregate(values)
    if items is None:
        return None
    if key == "IFCUNIQUEPROPERTYNAME":
        return _unique_named(vm, items, "IFCPROPERTY")
    if key == "IFCUNIQUEQUANTITYNAMES":
        return _unique_named(vm, items, "IFCPHYSICALQUANTITY")
    if key == "IFCUNIQUEPROPERTYSETNAMES":
        return _unique_property_set_names(vm, items)
    return _unique_definition_names(vm, items)
