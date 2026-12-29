"""Compile Model View Definitions to the `.mvdbin` profiles that mvdcli reads.

    python3 mvdcli/profiles.py SCHEMA_DIRECTORY OUTPUT_DIRECTORY [PROFILE ...]

The same schema files always give the same bytes. The verified checker decodes and
validates every profile again, so a defect here can make a profile wrong but can't
make mvdvm misjudge the profile that it was given. mvdvm/README.md names the source
of every rule: some come from buildingSMART's text, others are this project's reading.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import express  # noqa: E402

MAGIC = b"MVD1"
UNBOUNDED = 0xFFFFFFFF
MANDATORY, EXCLUDED, OPTIONAL, NOT_APPLICABLE = range(4)
EQ, GE, LE, GT, LT, NE = range(6)

SCHEMAS = {
    "IFC2X3_TC1": "d4754a640a48ca2b452667b8da15996806ed4bc503113e2aa8a4119cbfbc2c32",
    "IFC4_ADD2_TC1": "e0c50ac913c8617090dda3f7e24203ff0e13b30ec5fe2575941839a6edf3ac1c",
    "IFC4X3": "f0e4d923af6e7a8be5490742c11662e48e1fd5dc1bf761f967cb5a62aa458555",
}

# The published Reference View 1.2 documents 412 of the 776 entities of IFC4 ADD2 TC1.
# These classes and their subtypes are the other 364, without the prefix Ifc. Source:
# standards.buildingsmart.org/MVD/RELEASE/IFC4/ADD2_TC1/RV1_2/HTML/toc.htm, 2026-12-28.
RV_1_2_UNDOCUMENTED = """
    Actor Annotation AnnotationFillArea AppliedValue Approval ArbitraryOpenProfileDef Asset Axis2Placement2D
    BSplineCurve BeamStandardCase BooleanResult BoundaryCondition CartesianTransformationOperator2D
    ColumnStandardCase CompositeCurve CompositeCurveSegment CompositeProfileDef ConnectionGeometry
    Constraint ContextDependentUnit Control CsgPrimitive3D CsgSolid CurveStyle CurveStyleFont
    CurveStyleFontAndScaling CurveStyleFontPattern DerivedProfileDef DocumentInformation DocumentReference
    DoorStandardCase DoorStyle Ellipse ExternalSpatialStructureElement ExternallyDefinedHatchStyle
    ExternallyDefinedSurfaceStyle ExternallyDefinedTextFont ExtrudedAreaSolidTapered FaceBasedSurfaceModel
    FeatureElementAddition FillAreaStyle FillAreaStyleHatching FillAreaStyleTiles
    FixedReferenceSweptAreaSolid GridPlacement HalfSpaceSolid Inventory IrregularTimeSeriesValue
    LibraryInformation LibraryReference LightDistributionData LightIntensityDistribution LightSource
    ManifoldSolidBrep MaterialClassificationRelationship MaterialDefinitionRepresentation MaterialLayer
    MaterialLayerSet MaterialList MaterialProfile MaterialProfileSet MaterialUsageDefinition
    MemberStandardCase OffsetCurve2D OffsetCurve3D OpeningStandardCase ParameterizedProfileDef Pcurve
    PermeableCoveringProperties PlanarExtent PlateStandardCase PointOnCurve PointOnSurface Polyline
    PreDefinedItem PreDefinedProperties PresentationLayerWithStyle PresentationStyleAssignment Process
    ProfileProperties ProjectLibrary PropertyReferenceValue PropertyTemplateDefinition Proxy
    RecurrencePattern Reference ReinforcementDefinitionProperties RelAssignsToActor RelAssignsToControl
    RelAssignsToGroupByFactor RelAssignsToProcess RelAssignsToProduct RelAssignsToResource
    RelAssociatesApproval RelAssociatesConstraint RelAssociatesDocument RelAssociatesLibrary
    RelConnectsElements RelConnectsPortToElement RelConnectsStructuralActivity RelConnectsStructuralMember
    RelCoversBldgElements RelCoversSpaces RelDefinesByObject RelDefinesByTemplate RelFlowControlElements
    RelInterferesElements RelProjectsElement RelReferencedInSpatialStructure RelSequence RelSpaceBoundary
    Resource ResourceLevelRelationship RevolvedAreaSolidTapered SchedulingTime SectionedSpine
    ShellBasedSurfaceModel SlabElementedCase SlabStandardCase StructuralActivity StructuralAnalysisModel
    StructuralConnectionCondition StructuralItem StructuralLoad StructuralLoadGroup StructuralResultGroup
    StyleModel Surface SurfaceCurve SurfaceCurveSweptAreaSolid SurfaceFeature SurfaceStyleLighting
    SurfaceStyleRefraction SurfaceStyleWithTextures SurfaceTexture SweptDiskSolidPolygonal Table TableColumn
    TableRow TextLiteral TextStyle TextStyleForDefinedFont TextStyleTextModel TextureCoordinate
    TextureVertex TextureVertexList TimePeriod TimeSeries TimeSeriesValue TopologicalRepresentationItem
    TopologyRepresentation TrimmedCurve TypeProcess TypeResource VirtualElement VirtualGridIntersection
    WallElementedCase WallStandardCase WindowStandardCase WindowStyle
""".split()

# Shapes that the Reference View leaves out: "All other geometric models are out of scope of the
# IFC4 Reference View, in particular Boolean operations". Each is also undocumented above.
RV_SHAPES = """
    BooleanResult CsgSolid CsgPrimitive3D HalfSpaceSolid ManifoldSolidBrep ExtrudedAreaSolidTapered
    RevolvedAreaSolidTapered FixedReferenceSweptAreaSolid SurfaceCurveSweptAreaSolid SweptDiskSolidPolygonal
    FaceBasedSurfaceModel ShellBasedSurfaceModel SectionedSpine
""".split()

# "standard-case and elemented-case subtypes are excluded"
RV_CASES = """
    BeamStandardCase ColumnStandardCase DoorStandardCase MemberStandardCase OpeningStandardCase PlateStandardCase
    SlabElementedCase SlabStandardCase WallElementedCase WallStandardCase WindowStandardCase
""".split()


class Schema:
    """Entity table, parents and attribute positions of one EXPRESS schema."""

    def __init__(self, directory: Path, name: str):
        raw = (Path(directory) / f"{name}.exp").read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != SCHEMAS[name]:
            raise ValueError(f"{name}.exp: unexpected digest {digest}")
        self.entities, self.types = express.parse(raw, Path(f"{name}.exp"))
        self.names = sorted(self.entities)
        self.ids = {n: i + 1 for i, n in enumerate(self.names)}

    def has(self, cls: str) -> bool:
        return ("IFC" + cls).upper() in self.ids

    def cls(self, name: str) -> int:
        return self.ids[("IFC" + name).upper()]

    def slot(self, cls: str, field: str) -> int:
        fields = [f[0] for f in self.entities[("IFC" + cls).upper()]["fields"]]
        return fields.index(field)

    def items(self, cls: str, field: str) -> list[str]:
        """The items of the enumeration that the attribute takes."""
        kind = self.types[next(f[1] for f in self.entities[("IFC" + cls).upper()]["fields"] if f[0] == field)]
        assert kind.startswith("ENUMERATION"), (cls, field, kind)
        return kind[kind.index("(") + 1:kind.rindex(")")].split(", ")

    def common_slot(self, root: str, field: str) -> int:
        """The position of an attribute that some subtypes of root declare, each in the same position."""
        found = set()
        for name, entity in self.entities.items():
            up = name
            while up and up != ("IFC" + root).upper(): up = self.entities[up]["parent"]
            names = [f[0] for f in entity["fields"]]
            if up and field in names: found.add(names.index(field))
        assert len(found) == 1, (root, field, found)
        return found.pop()

    def table(self) -> list[tuple[bytes, bytes, bool]]:
        # mvdvm reads the number of attributes, not the codes: "0" asks for no check of a field.
        return [(n.encode("ascii"), b"0" * len(self.entities[n]["fields"]), self.entities[n]["abstract"]) for n in self.names]

    def parents(self) -> list[int]:
        return [0] + [self.ids[p] if (p := self.entities[n]["parent"]) else 0 for n in self.names]


class Program:
    """Patterns as instructions. An operand is the index of an earlier instruction."""

    def __init__(self, schema: Schema):
        self.schema, self.code, self.seen = schema, [], {}

    def add(self, op: int, a: int = 0, b: int = 0, c: int = 0, text: str = "") -> int:
        key = (op, a, b, c, tuple(map(ord, text)))
        if key not in self.seen:
            self.seen[key] = len(self.code)
            self.code.append(key)
        return self.seen[key]

    def always(self) -> int: return self.add(0, 1)
    def negate(self, a: int) -> int: return self.add(1, a)

    def every(self, first: int, *rest: int) -> int:
        for x in rest: first = self.add(2, first, x)
        return first

    def some(self, first: int, *rest: int) -> int:
        for x in rest: first = self.add(3, first, x)
        return first

    def implies(self, a: int, b: int) -> int: return self.add(4, a, b)

    def follow(self, cls: str, field: str, body: int | None = None) -> int:
        """The rows that the attribute refers to and that match."""
        body = self.always() if body is None else body
        return self.add(5, self.schema.slot(cls, field), body)

    def back(self, rel: str, field: str, body: int | None = None) -> int:
        """The matching rows of class rel whose attribute refers to this row."""
        body = self.always() if body is None else body
        return self.add(6, self.schema.cls(rel), self.schema.slot(rel, field), body)

    def isa(self, cls: str, body: int | None = None) -> int:
        body = self.always() if body is None else body
        return self.add(7, self.schema.cls(cls), body)

    def where(self, guard: int, body: int) -> int: return self.add(8, guard, body)
    def count(self, op: int, k: int, body: int) -> int: return self.add(9, op, k, body)
    def given(self, cls: str, field: str) -> int: return self.add(10, self.schema.slot(cls, field))
    def text(self, cls: str, field: str, text: str) -> int: return self.add(11, self.schema.slot(cls, field), text=text)
    def named(self, cls: str, field: str) -> int: return self.add(12, self.schema.slot(cls, field))
    def refers(self, cls: str, field: str, to: str) -> int: return self.add(13, self.schema.slot(cls, field), self.schema.cls(to))
    def token(self, cls: str, field: str, text: str) -> int: return self.add(14, self.schema.slot(cls, field), text=text)


class Profile:
    def __init__(self, name: str, schema: Schema, accepted: list[str], claims: list[str], excluded=(), allowed=()):
        self.name, self.schema, self.accepted, self.claims = name, schema, accepted, claims
        self.excluded, self.allowed = [schema.cls(c) for c in excluded], [schema.cls(c) for c in allowed]
        self.program, self.concepts, self.titles = Program(schema), [], {}

    def concept(self, ident: int, title: str, root: str, applies: int, requires: int, usage: int = MANDATORY,
                least: int = 0, most: int = UNBOUNDED) -> None:
        assert ident not in self.titles
        self.titles[ident] = title
        self.concepts.append((ident, self.schema.cls(root), applies, requires, usage, least, most))

    def encode(self) -> bytes:
        return encode((self.accepted, self.schema.table(), self.schema.parents(), self.name, self.claims,
                       self.allowed, self.excluded, self.program.code, self.concepts))


def encode(bundle) -> bytes:
    """The input format of `mvdvm::read_bundle`: numbers of 32 bits, big end first, and counted lists."""
    names, table, parents, name, claims, allowed, excluded, program, concepts = bundle
    out = bytearray(MAGIC)

    def words(xs, counted=True):
        xs = [ord(x) for x in xs] if isinstance(xs, str) else list(xs)
        out.extend(struct.pack(f">{len(xs) + counted}I", *([len(xs)] if counted else []), *xs))

    def texts(ts):
        words([len(ts)], False)
        for t in ts: words(t)

    texts(names)
    words([len(table)], False)
    for entity, policy, abstract in table:
        for blob in (entity, policy): out.extend(struct.pack(">I", len(blob)) + blob)
        words([int(abstract)], False)
    words(parents)
    words(name)
    texts(claims)
    words(allowed)
    words(excluded)
    words([len(program)], False)
    for op, a, b, c, text in program:
        words([op, a, b, c], False)
        words(text)
    words([len(concepts)], False)
    for concept in concepts: words(concept, False)
    return bytes(out)


# ---- Concepts

SHAPE_TYPES = ("Tessellation", "SweptSolid", "AdvancedSweptSolid", "MappedRepresentation")


def project(p: Profile, spatial: str | None) -> None:
    g = p.program
    p.concept(10, "Exactly one IfcProject", "Project", g.always(), g.always(), least=1, most=1)
    p.concept(11, "Project Units", "Project", g.always(),
              g.follow("Project", "UnitsInContext", g.isa("UnitAssignment", g.follow("UnitAssignment", "Units"))))
    context = "GeometricRepresentationContext"
    model = g.every(g.text(context, "ContextType", "Model"), g.token(context, "CoordinateSpaceDimension", "3"))
    p.concept(12, "Project Representation Context 3D", "Project", g.always(),
              g.follow("Project", "RepresentationContexts", g.isa(context, model)))
    if spatial is None: return
    p.concept(13, "Spatial root below IfcProject", "Project", g.always(),
              g.back("RelAggregates", "RelatingObject", g.follow("RelAggregates", "RelatedObjects", g.isa(spatial))))


def placed_in_structure(p: Profile, spatial: str) -> None:
    g = p.program
    contained = g.back("RelContainedInSpatialStructure", "RelatedElements",
                       g.follow("RelContainedInSpatialStructure", "RelatingStructure", g.isa(spatial)))
    part = g.some(g.back("RelAggregates", "RelatedObjects"), g.back("RelNests", "RelatedObjects"))
    # An opening belongs to its element through IfcRelVoidsElement, not to a storey.
    p.concept(20, "Element contained in the spatial structure, or part of another", "Element",
              g.negate(g.isa("FeatureElement")), g.some(contained, part))
    p.concept(21, "Spatial element is part of a project or spatial element", "SpatialStructureElement",
              g.always(), g.back("RelAggregates", "RelatedObjects"))


def properties(p: Profile) -> None:
    g = p.program
    p.concept(30, "Property set has a name and properties", "PropertySet", g.always(),
              g.every(g.named("PropertySet", "Name"), g.count(GE, 1, g.follow("PropertySet", "HasProperties"))))
    p.concept(31, "Quantity set has a name and quantities", "ElementQuantity", g.always(),
              g.every(g.named("ElementQuantity", "Name"), g.count(GE, 1, g.follow("ElementQuantity", "Quantities"))))


def shapes(p: Profile, placements: list[str]) -> None:
    g = p.program
    p.concept(40, "Product with a shape has a placement", "Product", g.given("Product", "Representation"),
              g.refers("Product", "ObjectPlacement", "ObjectPlacement"))
    p.concept(41, "Product Placement of a kind in this view", "Product", g.given("Product", "ObjectPlacement"),
              g.some(*(g.refers("Product", "ObjectPlacement", c) for c in placements)))
    context = "GeometricRepresentationContext"
    p.concept(42, "Shape representation has a context, an identifier and a type", "ShapeRepresentation", g.always(),
              g.every(g.refers("ShapeRepresentation", "ContextOfItems", context),
                      g.named("ShapeRepresentation", "RepresentationIdentifier"),
                      g.named("ShapeRepresentation", "RepresentationType")))


def rv_body(p: Profile) -> None:
    g = p.program
    p.concept(43, "Body geometry of a type in the Reference View", "ShapeRepresentation",
              g.text("ShapeRepresentation", "RepresentationIdentifier", "Body"),
              g.some(*(g.text("ShapeRepresentation", "RepresentationType", t) for t in SHAPE_TYPES)))


def types_and_materials(p: Profile) -> None:
    g = p.program
    not_part = g.negate(g.isa("FeatureElement"))
    p.concept(50, "Object Typing", "Element", not_part, g.back("RelDefinesByType", "RelatedObjects"), OPTIONAL)
    p.concept(51, "Type has a name", "TypeObject", g.always(), g.named("TypeObject", "Name"))
    p.concept(60, "Material Association", "Element", not_part, g.back("RelAssociatesMaterial", "RelatedObjects"), OPTIONAL)
    p.concept(61, "Material has a name", "Material", g.always(), g.named("Material", "Name"))
    p.concept(62, "Material layer set has layers", "MaterialLayerSet", g.always(),
              g.count(GE, 1, g.follow("MaterialLayerSet", "MaterialLayers", g.isa("MaterialLayer"))))


def rv_structure(p: Profile) -> None:
    g = p.program
    ramp = g.back("RelAggregates", "RelatedObjects", g.follow("RelAggregates", "RelatingObject", g.isa("Ramp")))
    p.concept(22, "Flight of a ramp has no containment of its own", "RampFlight", ramp,
              g.back("RelContainedInSpatialStructure", "RelatedElements"), EXCLUDED)
    top = g.back("RelAggregates", "RelatedObjects", g.follow("RelAggregates", "RelatingObject", g.isa("Project")))
    p.concept(23, "Building at the top has an absolute placement", "Building", top,
              g.follow("Building", "ObjectPlacement", g.isa("LocalPlacement", g.given("LocalPlacement", "PlacementRelTo"))),
              EXCLUDED)


def facilities(p: Profile) -> None:
    g = p.program

    def below(*classes: str) -> int:
        return g.back("RelAggregates", "RelatedObjects",
                      g.follow("RelAggregates", "RelatingObject", g.some(*(g.isa(c) for c in classes))))

    def nested(*classes: str) -> int:
        return g.back("RelNests", "RelatedObjects",
                      g.follow("RelNests", "RelatingObject", g.some(*(g.isa(c) for c in classes))))

    def holds(cls: str) -> int:
        return g.back("RelNests", "RelatingObject", g.follow("RelNests", "RelatedObjects", g.isa(cls)))

    p.concept(70, "Facility below a project, site or facility", "Facility", g.always(), below("Project", "Site", "Facility"))
    p.concept(71, "Facility part below a facility or a part", "FacilityPart", g.always(), below("Facility", "FacilityPart"))
    p.concept(80, "Alignment aggregated to the project or part of an alignment", "Alignment", g.always(),
              below("Project", "Alignment"))
    children = g.back("RelAggregates", "RelatingObject", g.follow("RelAggregates", "RelatedObjects", g.isa("Alignment")))
    p.concept(81, "Alignment has a horizontal layout", "Alignment", g.negate(g.some(below("Alignment"), children)),
              holds("AlignmentHorizontal"))
    for ident, layout in ((82, "AlignmentHorizontal"), (83, "AlignmentVertical"), (84, "AlignmentCant")):
        p.concept(ident, f"Ifc{layout} belongs to an alignment and has segments", layout, g.always(),
                  g.every(nested("Alignment"), holds("AlignmentSegment")))
    p.concept(85, "Alignment segment has design parameters", "AlignmentSegment", g.always(),
              g.refers("AlignmentSegment", "DesignParameters", "AlignmentParameterSegment"))


# ---- Concepts of one discipline. Their numbers start at 100, so that a report can tell them from the base.

def grouped(g: Program, *members: str) -> int:
    """This group has a member, or a member of one of these classes."""
    body = g.some(*(g.isa(c) for c in members)) if members else g.always()
    return g.back("RelAssignsToGroup", "RelatingGroup", g.follow("RelAssignsToGroup", "RelatedObjects", body))


def in_group(g: Program, cls: str) -> int:
    return g.back("RelAssignsToGroup", "RelatedObjects", g.follow("RelAssignsToGroup", "RelatingGroup", g.isa(cls)))


def part_of(g: Program, rel: str, *classes: str) -> int:
    return g.back(rel, "RelatedObjects", g.follow(rel, "RelatingObject", g.some(*(g.isa(c) for c in classes))))


def typed(g: Program, cls: str, body: int | None = None) -> int:
    return g.back("RelDefinesByType", "RelatedObjects", g.follow("RelDefinesByType", "RelatingType", g.isa(cls, body)))


def definition(g: Program, cls: str, body: int) -> int:
    """A property or quantity set that matches, on the occurrence or on its type."""
    match = g.isa(cls, body)
    return g.some(g.back("RelDefinesByProperties", "RelatedObjects",
                         g.follow("RelDefinesByProperties", "RelatingPropertyDefinition", match)),
                  typed(g, "TypeObject", g.follow("TypeObject", "HasPropertySets", match)))


def stated(g: Program, cls: str, field: str) -> int:
    """An item of the enumeration other than NOTDEFINED. USERDEFINED needs the text in ObjectType."""
    tests = [g.token(cls, field, f".{i}.") for i in g.schema.items(cls, field) if i not in ("NOTDEFINED", "USERDEFINED")]
    if "USERDEFINED" in g.schema.items(cls, field):
        tests.append(g.every(g.token(cls, field, ".USERDEFINED."), g.named(cls, "ObjectType")))
    return g.some(*tests)


def shown(g: Program) -> int:
    """A placement, and a shape of its own or parts that carry it."""
    return g.every(g.refers("Product", "ObjectPlacement", "ObjectPlacement"),
                   g.some(g.refers("Product", "Representation", "ProductRepresentation"),
                          g.back("RelAggregates", "RelatingObject")))


def named_group(p: Profile, ident: int, cls: str, applies: int, *members: str, least: int = 0) -> None:
    g = p.program
    p.concept(ident, f"Ifc{cls} has a name", cls, applies, g.named(cls, "Name"), least=least)
    p.concept(ident + 1, f"Ifc{cls} groups " + (" or ".join(f"Ifc{m}" for m in members) or "something"), cls, applies,
              grouped(g, *members))


def services(p: Profile) -> None:
    """Ports, flow and distribution elements, in IFC2X3 and in IFC4."""
    g, old = p.program, not p.schema.has("DistributionSystem")
    if old:
        # An analysis model is an IfcSystem too, but not one of building services.
        named_group(p, 100, "System", g.negate(g.isa("StructuralAnalysisModel")), least=1)
        owner = g.back("RelConnectsPortToElement", "RelatingPort",
                       g.follow("RelConnectsPortToElement", "RelatedElement", g.isa("Element")))
        where = "attached to an element"
    else:
        named_group(p, 100, "DistributionSystem", g.always(), least=1)
        p.concept(102, "Distribution system states its type", "DistributionSystem", g.always(),
                  stated(g, "DistributionSystem", "PredefinedType"))
        named_group(p, 103, "BuildingSystem", g.always())
        p.concept(105, "Building system states its type", "BuildingSystem", g.always(),
                  stated(g, "BuildingSystem", "PredefinedType"))
        # IfcDistributionElementType may own the ports of a type.
        owner = part_of(g, "RelNests", "Element", "ElementType")
        where = "nested in an element"
    p.concept(110, f"Port is {where}", "DistributionPort", g.always(), owner)
    p.concept(111, "Port states its flow direction", "DistributionPort", g.always(),
              stated(g, "DistributionPort", "FlowDirection"))
    other = g.isa("Port")
    linked = g.some(g.back("RelConnectsPorts", "RelatingPort", g.follow("RelConnectsPorts", "RelatedPort", other)),
                    g.back("RelConnectsPorts", "RelatedPort", g.follow("RelConnectsPorts", "RelatingPort", other)))
    link = g.isa("Port", linked)
    if old:
        has = g.back("RelConnectsPortToElement", "RelatedElement", g.follow("RelConnectsPortToElement", "RelatingPort", other))
        joined = g.back("RelConnectsPortToElement", "RelatedElement", g.follow("RelConnectsPortToElement", "RelatingPort", link))
    else:
        has = g.back("RelNests", "RelatingObject", g.follow("RelNests", "RelatedObjects", other))
        joined = g.back("RelNests", "RelatingObject", g.follow("RelNests", "RelatedObjects", link))
    # An open end is legitimate, for example at an air terminal. An element without any connection isn't in a network.
    p.concept(112, "Element with ports is connected through one of them", "DistributionElement", has, joined)
    p.concept(113, "Port is connected to a port", "DistributionPort", g.always(), linked, OPTIONAL)
    p.concept(114, "Connection joins two ports", "RelConnectsPorts", g.always(),
              g.every(g.refers("RelConnectsPorts", "RelatingPort", "Port"), g.refers("RelConnectsPorts", "RelatedPort", "Port")))
    p.concept(120, "Distribution element has a placement and a shape", "DistributionElement", g.always(), shown(g))
    p.concept(121, "Distribution element has a distribution type", "DistributionElement", g.always(),
              typed(g, "DistributionElementType"))
    # Where the type says NOTDEFINED, IFC4 leaves the answer to the occurrence. IFC2X3 occurrences have no such attribute.
    kind = p.schema.common_slot("DistributionElementType", "PredefinedType")
    known = typed(g, "DistributionElementType", g.every(g.add(10, kind), g.negate(g.add(14, kind, text=".NOTDEFINED."))))
    if not old:
        kind = p.schema.common_slot("DistributionElement", "PredefinedType")
        known = g.some(known, g.every(g.add(10, kind), g.negate(g.add(14, kind, text=".NOTDEFINED."))))
    p.concept(122, "Predefined type of the distribution element is known", "DistributionElement", g.always(), known)
    p.concept(123, "Distribution element has a property set with properties", "DistributionElement", g.always(),
              definition(g, "PropertySet", g.count(GE, 1, g.follow("PropertySet", "HasProperties"))))
    p.concept(124, "Distribution element belongs to a system", "DistributionElement", g.always(), in_group(g, "System"), OPTIONAL)


# Each has a Pset_...Common in the published Reference View 1.2.
STRUCTURAL = ("Beam", "Column", "Slab", "Wall", "Footing", "Pile", "Member", "Plate", "ReinforcingBar", "ReinforcingMesh")
# IfcMaterialList is deprecated in IFC4 and isn't among them.
MATERIALS = ("Material", "MaterialLayerSet", "MaterialLayerSetUsage", "MaterialProfileSet", "MaterialProfileSetUsage",
             "MaterialConstituentSet")


def structure(p: Profile) -> None:
    g = p.program
    member = g.some(*(g.isa(c) for c in STRUCTURAL))
    p.concept(200, "Structural member has a placement and a shape", "Element", member, shown(g), least=1)
    material = g.back("RelAssociatesMaterial", "RelatedObjects", g.follow(
        "RelAssociatesMaterial", "RelatingMaterial", g.some(*(g.isa(c) for c in MATERIALS))))
    p.concept(201, "Structural member or its type has a material", "Element", member,
              g.some(material, typed(g, "ElementType", material)))
    p.concept(202, "Structural member has a type", "Element", member, typed(g, "ElementType"))
    p.concept(203, "Material profile set has profiles", "MaterialProfileSet", g.always(),
              g.follow("MaterialProfileSet", "MaterialProfiles", g.isa("MaterialProfile")))
    p.concept(204, "Material constituent set has constituents", "MaterialConstituentSet", g.always(),
              g.follow("MaterialConstituentSet", "MaterialConstituents", g.isa("MaterialConstituent")))
    filled = g.count(GE, 1, g.follow("PropertySet", "HasProperties"))
    for i, cls in enumerate(STRUCTURAL):
        common = g.every(g.text("PropertySet", "Name", f"Pset_{cls}Common"), filled)
        p.concept(210 + i, f"Ifc{cls} has Pset_{cls}Common with properties", cls, g.always(), definition(g, "PropertySet", common))
    bearing = g.follow("PropertySet", "HasProperties", g.isa("PropertySingleValue", g.every(
        g.text("PropertySingleValue", "Name", "LoadBearing"), g.token("PropertySingleValue", "NominalValue", "IFCBOOLEAN(.T.)"))))
    p.concept(220, "Structural member is marked as load-bearing", "Element", member, definition(g, "PropertySet", bearing), OPTIONAL)


def analysis(p: Profile) -> None:
    g, model = p.program, "StructuralAnalysisModel"
    named_group(p, 300, model, g.always(), "StructuralMember", least=1)
    p.concept(302, "Analysis model states its type", model, g.always(), stated(g, model, "PredefinedType"))
    p.concept(310, "Structural member belongs to an analysis model", "StructuralMember", g.always(), in_group(g, model))
    p.concept(311, "Structural member has a placement and a representation", "StructuralMember", g.always(),
              g.every(g.refers("Product", "ObjectPlacement", "ObjectPlacement"),
                      g.refers("Product", "Representation", "ProductRepresentation")))
    rel = "RelConnectsStructuralMember"
    p.concept(312, "Structural member has a connection", "StructuralMember", g.always(),
              g.back(rel, "RelatingStructuralMember", g.follow(rel, "RelatedStructuralConnection", g.isa("StructuralConnection"))))
    p.concept(320, "Structural connection is linked to a member", "StructuralConnection", g.always(),
              g.back(rel, "RelatedStructuralConnection", g.follow(rel, "RelatingStructuralMember", g.isa("StructuralMember"))))
    named_group(p, 330, "StructuralLoadGroup", g.always())
    p.concept(332, "Load group states its type", "StructuralLoadGroup", g.always(), stated(g, "StructuralLoadGroup", "PredefinedType"))
    p.concept(333, "Load case has the type LOAD_CASE", "StructuralLoadCase", g.always(),
              g.token("StructuralLoadCase", "PredefinedType", ".LOAD_CASE."))
    p.concept(334, "Load group acts on an analysis model or belongs to a load group", "StructuralLoadGroup", g.always(),
              g.some(g.back(model, "LoadedBy"), in_group(g, "StructuralLoadGroup")))


def architecture(p: Profile) -> None:
    g = p.program
    voids = g.back("RelVoidsElement", "RelatedOpeningElement", g.follow("RelVoidsElement", "RelatingBuildingElement", g.isa("Element")))
    p.concept(400, "Opening voids an element", "OpeningElement", g.always(), voids)
    fills = g.back("RelFillsElement", "RelatedBuildingElement",
                   g.follow("RelFillsElement", "RelatingOpeningElement", g.isa("OpeningElement")))
    contained = g.back("RelContainedInSpatialStructure", "RelatedElements")
    part = g.some(g.back("RelAggregates", "RelatedObjects"), g.back("RelNests", "RelatedObjects"))
    for ident, cls in ((401, "Door"), (402, "Window")):
        p.concept(ident, f"{cls} fills an opening, is contained or is a part", cls, g.always(), g.some(fills, contained, part))
        p.concept(ident + 2, f"{cls} fills an opening", cls, g.always(), fills, OPTIONAL)
    p.concept(410, "Space is part of a storey or of another space", "Space", g.always(),
              part_of(g, "RelAggregates", "BuildingStorey", "Space"))
    p.concept(411, "Space has a name and a long name", "Space", g.always(), g.every(g.named("Space", "Name"), g.named("Space", "LongName")))
    for ident, cls in enumerate(("Stair", "Ramp", "Roof", "CurtainWall"), 420):
        p.concept(ident, f"Ifc{cls} has a placement, and a shape or parts", cls, g.always(), shown(g))
    for ident, cls, whole in ((424, "StairFlight", "Stair"), (425, "RampFlight", "Ramp")):
        p.concept(ident, f"Ifc{cls} is part of an Ifc{whole}", cls, g.always(), part_of(g, "RelAggregates", whole))


def zones(p: Profile, ident: int) -> None:
    # WR1 of IfcZone allows these members.
    named_group(p, ident, "Zone", p.program.always(), "Space", "SpatialZone", "Zone")


def boundaries(p: Profile) -> None:
    g, rel = p.program, "RelSpaceBoundary"
    p.concept(500, "Space boundary belongs to a space", rel, g.always(),
              g.some(g.refers(rel, "RelatingSpace", "Space"), g.refers(rel, "RelatingSpace", "ExternalSpatialElement")), least=1)
    p.concept(501, "Space boundary is physical or virtual", rel, g.always(), stated(g, rel, "PhysicalOrVirtualBoundary"))
    p.concept(502, "Space boundary is internal or external", rel, g.always(), stated(g, rel, "InternalOrExternalBoundary"))
    p.concept(503, "Space boundary has a connection geometry", rel, g.always(), g.refers(rel, "ConnectionGeometry", "ConnectionGeometry"))
    virtual = g.refers(rel, "RelatedBuildingElement", "VirtualElement")
    p.concept(504, "Physical boundary names its element", rel, g.token(rel, "PhysicalOrVirtualBoundary", ".PHYSICAL."),
              g.every(g.refers(rel, "RelatedBuildingElement", "Element"), g.negate(virtual)))
    p.concept(505, "Virtual boundary names a virtual element or an opening", rel, g.token(rel, "PhysicalOrVirtualBoundary", ".VIRTUAL."),
              g.some(virtual, g.refers(rel, "RelatedBuildingElement", "OpeningElement")))
    p.concept(506, "Space boundary is of the second level", rel, g.always(),
              g.some(g.isa("RelSpaceBoundary2ndLevel"), g.text(rel, "Name", "2ndLevel")), OPTIONAL)
    p.concept(507, "Space has a boundary", "Space", g.always(), g.back(rel, "RelatingSpace"), OPTIONAL)
    zones(p, 510)


def takeoff(p: Profile) -> None:
    g, qto = p.program, "ElementQuantity"
    p.concept(600, "Quantity set is attached to an object or a type", qto, g.always(),
              g.some(g.back("RelDefinesByProperties", "RelatingPropertyDefinition", g.follow("RelDefinesByProperties", "RelatedObjects")),
                     g.back("TypeObject", "HasPropertySets")), least=1)
    p.concept(601, "Quantity set measures BaseQuantities", qto, g.always(), g.text(qto, "MethodOfMeasurement", "BaseQuantities"), OPTIONAL)
    value = p.schema.common_slot("QuantityLength", "LengthValue")
    assert all(p.schema.common_slot(f"Quantity{k}", f"{k}Value") == value for k in ("Area", "Volume", "Weight", "Count", "Time"))
    p.concept(610, "Quantity has a name and a value", "PhysicalSimpleQuantity", g.always(),
              g.every(g.named("PhysicalSimpleQuantity", "Name"), g.add(10, value)))
    p.concept(611, "Complex quantity has a name and quantities", "PhysicalComplexQuantity", g.always(),
              g.every(g.named("PhysicalComplexQuantity", "Name"), g.count(GE, 1, g.follow("PhysicalComplexQuantity", "HasQuantities"))))
    measured = definition(g, qto, g.count(GE, 1, g.follow(qto, "Quantities")))
    split = g.negate(g.back("RelAggregates", "RelatingObject"))
    for ident, cls in ((620, "BuildingElement"), (621, "DistributionFlowElement")):
        p.concept(ident, f"Ifc{cls} without parts has quantities", cls, split, measured)


def handover(p: Profile) -> None:
    g = p.program
    for ident, cls, above in ((700, "Site", ("Project", "Site")), (701, "Building", ("Site", "Building")),
                              (702, "BuildingStorey", ("Building", "BuildingStorey")), (703, "Space", ("BuildingStorey", "Space"))):
        p.concept(ident, f"Ifc{cls} exists and is part of Ifc" + " or Ifc".join(above), cls, g.always(),
                  part_of(g, "RelAggregates", *above), least=1)
    p.concept(704, "Space has a name and a long name", "Space", g.always(), g.every(g.named("Space", "Name"), g.named("Space", "LongName")))
    zones(p, 710)
    named_group(p, 712, "System", g.negate(g.some(g.isa("Zone"), g.isa("StructuralAnalysisModel"))))
    rel, ref = "RelAssociatesClassification", "ClassificationReference"
    p.concept(720, "Classification reference has an identification or a name", rel, g.follow(rel, "RelatingClassification", g.isa(ref)),
              g.follow(rel, "RelatingClassification", g.isa(ref, g.some(g.named(ref, "Identification"), g.named(ref, "Name")))), least=1)
    asset = g.some(*(g.isa(c) for c in ("DistributionElement", "FurnishingElement", "TransportElement", "Door", "Window")))
    p.concept(730, "Maintainable asset has a name and a tag", "Element", asset, g.every(g.named("Element", "Name"), g.named("Element", "Tag")))
    p.concept(731, "Maintainable asset has a type", "Element", asset, typed(g, "ElementType"), OPTIONAL)


def infrastructure(p: Profile) -> None:
    g, axis = p.program, "LinearPositioningElement"
    p.concept(800, "Projected CRS has a name", "ProjectedCRS", g.always(), g.named("ProjectedCRS", "Name"), least=1)
    p.concept(801, "Map conversion from a model context to a projected CRS", "MapConversion", g.always(),
              g.every(g.refers("MapConversion", "SourceCRS", "GeometricRepresentationContext"),
                      g.refers("MapConversion", "TargetCRS", "ProjectedCRS")), least=1)
    p.concept(810, "Alignment has a name", "Alignment", g.always(), g.named("Alignment", "Name"), least=1)
    vertical = g.back("RelNests", "RelatingObject", g.follow("RelNests", "RelatedObjects", g.isa("AlignmentVertical")))
    p.concept(811, "Alignment or a part of it has a vertical layout", "Alignment", g.always(),
              g.some(vertical, g.back("RelAggregates", "RelatingObject",
                                      g.follow("RelAggregates", "RelatedObjects", g.isa("Alignment", vertical)))), OPTIONAL)
    p.concept(820, "Referent is nested in an alignment or another linear element", "Referent", g.always(), part_of(g, "RelNests", axis))
    p.concept(830, "Linear placement measures a distance along a curve", "LinearPlacement", g.always(),
              g.follow("LinearPlacement", "RelativePlacement", g.isa("Axis2PlacementLinear", g.follow(
                  "Axis2PlacementLinear", "Location", g.isa("PointByDistanceExpression", g.refers(
                      "PointByDistanceExpression", "BasisCurve", "Curve"))))))


# ---- Profiles

RV_CLAIMS = ["ReferenceView_V1.2", "ReferenceView_V1-2", "ReferenceView"]


def rv(schema: Schema, name: str, excluded: list[str]) -> Profile:
    p = Profile(name, schema, ["IFC4"], RV_CLAIMS, excluded)
    project(p, "SpatialElement")
    placed_in_structure(p, "SpatialElement")
    rv_structure(p)
    properties(p)
    shapes(p, ["LocalPlacement"])
    rv_body(p)
    types_and_materials(p)
    return p


def dtv(schema: Schema) -> Profile:
    p = Profile("IFC4_DTV_1_1", schema, ["IFC4"],
                ["DesignTransferView_V1.1", "DesignTransferView_V1-1", "DesignTransferView", "Design_Transfer_View"])
    project(p, "SpatialElement")
    placed_in_structure(p, "SpatialElement")
    properties(p)
    shapes(p, ["LocalPlacement", "GridPlacement"])
    types_and_materials(p)
    return p


def x3(schema: Schema, name: str = "IFC4X3_RV") -> Profile:
    p = Profile(name, schema, ["IFC4X3_ADD2", "IFC4X3"],
                ["ReferenceView", "AlignmentBasedReferenceView", "Alignment-basedReferenceView"], RV_SHAPES_X3)
    project(p, "SpatialElement")
    placed_in_structure(p, "SpatialElement")
    properties(p)
    shapes(p, ["LocalPlacement", "LinearPlacement"])
    types_and_materials(p)
    facilities(p)
    return p


# IFC4X3 has no published Reference View to read. This drops the shapes that sweep along an alignment.
RV_SHAPES_X3 = [c for c in RV_SHAPES if c not in ("FixedReferenceSweptAreaSolid", "SectionedSpine")]


def cv(schema: Schema, name: str = "IFC2X3_CV_2_0") -> Profile:
    p = Profile(name, schema, ["IFC2X3"], ["CoordinationView_V2.0", "CoordinationView"])
    project(p, "SpatialStructureElement")
    placed_in_structure(p, "SpatialStructureElement")
    properties(p)
    shapes(p, ["LocalPlacement", "GridPlacement"])
    types_and_materials(p)
    return p


def with_concepts(p: Profile, add) -> Profile:
    add(p)
    return p


def rv_with(schema: Schema, name: str, add) -> Profile:
    return with_concepts(rv(schema, name, RV_SHAPES + RV_CASES), add)


def addon(schema: Schema, name: str, claims: list[str], add) -> Profile:
    """An add-on to any view of IFC4: the general rules without the limits of the Reference View."""
    p = Profile(name, schema, ["IFC4"], claims)
    project(p, "SpatialElement")
    placed_in_structure(p, "SpatialElement")
    properties(p)
    shapes(p, ["LocalPlacement", "GridPlacement"])
    types_and_materials(p)
    return with_concepts(p, add)


def sav(schema: Schema) -> Profile:
    # An analysis model needs no building, so there is no duty of a spatial structure.
    p = Profile("IFC4_SAV", schema, ["IFC4"], ["StructuralAnalysisView"])
    project(p, None)
    properties(p)
    shapes(p, ["LocalPlacement", "GridPlacement"])
    return with_concepts(p, analysis)


PROFILES = {
    "IFC4_RV_1_2": ("IFC4_ADD2_TC1", lambda s: rv(s, "IFC4_RV_1_2", RV_SHAPES + RV_CASES)),
    "IFC4_RV_1_2_SUBSET": ("IFC4_ADD2_TC1", lambda s: rv(s, "IFC4_RV_1_2_SUBSET", RV_1_2_UNDOCUMENTED)),
    "IFC4_DTV_1_1": ("IFC4_ADD2_TC1", dtv),
    "IFC4X3_RV": ("IFC4X3", x3),
    "IFC2X3_CV_2_0": ("IFC2X3_TC1", cv),
    "IFC4_RV_1_2_MEP": ("IFC4_ADD2_TC1", lambda s: rv_with(s, "IFC4_RV_1_2_MEP", services)),
    "IFC2X3_CV_2_0_MEP": ("IFC2X3_TC1", lambda s: with_concepts(cv(s, "IFC2X3_CV_2_0_MEP"), services)),
    "IFC4_RV_1_2_STRUCT": ("IFC4_ADD2_TC1", lambda s: rv_with(s, "IFC4_RV_1_2_STRUCT", structure)),
    "IFC4_SAV": ("IFC4_ADD2_TC1", sav),
    "IFC4_RV_1_2_ARCH": ("IFC4_ADD2_TC1", lambda s: rv_with(s, "IFC4_RV_1_2_ARCH", architecture)),
    "IFC4_SPACE_BOUNDARY": ("IFC4_ADD2_TC1", lambda s: addon(s, "IFC4_SPACE_BOUNDARY", ["SpaceBoundary2ndLevelAddOnView"], boundaries)),
    "IFC4_QTO": ("IFC4_ADD2_TC1", lambda s: addon(s, "IFC4_QTO", ["QuantityTakeOffAddOnView"], takeoff)),
    "IFC4_FM_HANDOVER": ("IFC4_ADD2_TC1", lambda s: addon(s, "IFC4_FM_HANDOVER", ["FMHandOverView"], handover)),
    "IFC4X3_INFRA": ("IFC4X3", lambda s: with_concepts(x3(s, "IFC4X3_INFRA"), infrastructure)),
}


def build(directory: Path, name: str) -> Profile:
    schema, make = PROFILES[name]
    return make(Schema(directory, schema))


def main(args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit(__doc__)
    source, target, names = Path(args[0]), Path(args[1]), args[2:] or list(PROFILES)
    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        profile = build(source, name)
        data = profile.encode()
        (target / f"{name}.mvdbin").write_bytes(data)
        print(f"{name}: {len(profile.concepts)} concepts, {len(profile.program.code)} instructions, "
              f"{len(profile.excluded)} excluded classes, {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main(sys.argv[1:])
