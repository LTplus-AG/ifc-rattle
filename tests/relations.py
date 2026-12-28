"""Diagnostic tests for EXPRESS INVERSE and entity UNIQUE evaluation."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from parser import build

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from express_inventory import inventory
from relations import Relations
from typed_graph import Graph


def _assert_json_roundtrip(report):
    dumped = json.dumps(report)
    assert json.loads(dumped) == report


def _check_schema_pinning(args):
    ifc4 = args.schemas / "IFC4_ADD2_TC1.exp"
    ifc4x3 = args.schemas / "IFC4X3.exp"
    pt = build(b"#1=IFCCARTESIANPOINT((0.,0.));")[0]
    g4 = Graph._project(pt, ifc4, args.columns, args.objects)
    # Cross-schema mismatch must be rejected.
    try:
        Relations(g4, ifc4x3)
    except ValueError as exc:
        assert "schema mismatch" in str(exc), exc
    else:
        raise AssertionError("accepted mismatched schema_path")
    # Unpinned schema bytes must be rejected.
    with TemporaryDirectory() as tmp:
        bad_schema = Path(tmp) / "tampered.exp"
        bad_schema.write_bytes(ifc4.read_bytes() + b"\n")
        try:
            Relations(g4, bad_schema)
        except ValueError as exc:
            assert "unrecognized schema digest" in str(exc), exc
        else:
            raise AssertionError("accepted tampered schema")
    # Unknown entity in Graph._project output must be rejected.
    bad_ent = build(b"#1=IFCNOTANENTITY();")[0]
    g_bad = Graph._project(bad_ent, ifc4, args.columns, args.objects)
    try:
        Relations(g_bad, ifc4)
    except ValueError as exc:
        assert "unknown entity" in str(exc), exc
    else:
        raise AssertionError("accepted unknown entity")
    print("Schema pinning, mismatch and unknown-entity controls passed.")


def _test_schema(args, filename, expected_inv, expected_uniq):
    schema = args.schemas / filename
    inv = inventory(schema)
    assert inv["totals"]["ENTITY.INVERSE"] == expected_inv
    assert inv["totals"]["ENTITY.UNIQUE"] == expected_uniq

    def run(body):
        graph = Graph._project(build(body)[0], schema, args.columns, args.objects)
        rel = Relations(graph, schema)
        report = rel.check(args.aggregate)
        _assert_json_roundtrip(report)
        return graph, rel, report

    # 0. Empty DATA section and str schema_path acceptance + idempotent .check().
    empty_g = Graph._project(build()[0], schema, args.columns, args.objects)
    empty_rel = Relations(empty_g, str(schema))
    assert empty_rel.inverse == {}
    empty_rep1 = empty_rel.check(args.aggregate)
    empty_rep2 = empty_rel.check(str(args.aggregate))
    assert empty_rep1 == empty_rep2
    assert empty_rep1["instances"] == 0 and empty_rep1["counts"]["violations"] == 0
    assert empty_rep1["counts"]["unique_checks"] == expected_uniq

    # 1. Inventory parity: every INVERSE and UNIQUE declaration parsed cleanly.
    _, rel0, rep0 = run(b"#1=IFCCARTESIANPOINT((0.,0.,0.));")
    assert len(rel0.inverse_specs) == expected_inv
    assert len(rel0.unique_specs) == expected_uniq
    parsed_inv = {(s.owner, s.field_upper) for s in rel0.inverse_specs}
    inv_from_index = {
        (owner.upper(), member.upper())
        for sec, owner, member, _ in inv["declarations"]
        if sec == "ENTITY.INVERSE"
    }
    assert parsed_inv == inv_from_index, (parsed_inv ^ inv_from_index)
    parsed_uniq = {(s.owner, s.label.upper()) for s in rel0.unique_specs}
    uniq_from_index = {
        (owner.upper(), member.upper())
        for sec, owner, member, _ in inv["declarations"]
        if sec == "ENTITY.UNIQUE"
    }
    assert parsed_uniq == uniq_from_index, (parsed_uniq ^ uniq_from_index)

    # 2. Empty inverse lists present with uppercase keys (including inherited inverses).
    assert rel0.inverse[(1, "LAYERASSIGNMENT")] == []
    assert rel0.inverse[(1, "STYLEDBYITEM")] == []
    assert rep0["counts"]["violations"] == 0 and rep0["findings"] == []

    wall = b"#10=IFCWALL('0000000000000000000010',$,'W1',$,$,$,$,$,$);"
    _, rel_w, rep_w = run(wall)
    assert rel_w.inverse[(10, "CONTAINEDINSTRUCTURE")] == []
    assert rel_w.inverse[(10, "HASASSOCIATIONS")] == []
    assert rel_w.inverse[(10, "ISDECOMPOSEDBY")] == []
    assert rel_w.inverse[(10, "HASOPENINGS")] == []
    assert rep_w["findings"] == []

    # 3. SET [0:1] upper bound: IfcElement.ContainedInStructure.
    storey1 = b"#20=IFCBUILDINGSTOREY('0000000000000000000020',$,'S1',$,$,$,$,$,$,$);"
    storey2 = b"#21=IFCBUILDINGSTOREY('0000000000000000000021',$,'S2',$,$,$,$,$,$,$);"
    c1 = b"#30=IFCRELCONTAINEDINSPATIALSTRUCTURE('0000000000000000000030',$,$,$,(#10),#20);"
    c2 = b"#31=IFCRELCONTAINEDINSPATIALSTRUCTURE('0000000000000000000031',$,$,$,(#10),#21);"
    _, rel_ok, rep_ok = run(wall + storey1 + c1)
    assert rel_ok.inverse[(10, "CONTAINEDINSTRUCTURE")] == [30]
    assert rel_ok.inverse[(20, "CONTAINSELEMENTS")] == [30]
    assert rep_ok["findings"] == []

    _, rel_bad, rep_bad = run(wall + storey1 + storey2 + c1 + c2)
    assert rel_bad.inverse[(10, "CONTAINEDINSTRUCTURE")] == [30, 31]
    assert len(rep_bad["findings"]) == 1, rep_bad
    f = rep_bad["findings"][0]
    assert (f["kind"], f["id"], f["entity"], f["owner"], f["field"], f["field_upper"],
            f["min"], f["max"], f["actual"], f["referrers"]) == (
        "inverse", 10, "IFCWALL", "IFCELEMENT", "ContainedInStructure",
        "CONTAINEDINSTRUCTURE", 0, 1, 2, [30, 31],
    ), f

    # 4. SELECT target dispatch with different bounds: LayerAssignments [0:?] vs LayerAssignment [0:1].
    ctx = (b"#1=IFCCARTESIANPOINT((0.,0.,0.));#2=IFCAXIS2PLACEMENT3D(#1,$,$);"
           b"#3=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#2,$);"
           b"#4=IFCSHAPEREPRESENTATION(#3,'Body','Brep',(#1));")
    lay1 = b"#5=IFCPRESENTATIONLAYERASSIGNMENT('L1',$,(#4),$);"
    lay2 = b"#6=IFCPRESENTATIONLAYERASSIGNMENT('L2',$,(#4),$);"
    _, rel_lrep, rep_lrep = run(ctx + lay1 + lay2)
    assert rel_lrep.inverse[(4, "LAYERASSIGNMENTS")] == [5, 6]
    assert rel_lrep.inverse[(1, "LAYERASSIGNMENT")] == []
    assert rep_lrep["findings"] == []

    lay_pt1 = b"#5=IFCPRESENTATIONLAYERASSIGNMENT('L1',$,(#1),$);"
    lay_pt2 = b"#6=IFCPRESENTATIONLAYERASSIGNMENT('L2',$,(#1),$);"
    _, rel_lpt, rep_lpt = run(ctx + lay_pt1 + lay_pt2)
    assert rel_lpt.inverse[(1, "LAYERASSIGNMENT")] == [5, 6]
    assert [(x["kind"], x["id"], x["field_upper"]) for x in rep_lpt["findings"]] == [
        ("inverse", 1, "LAYERASSIGNMENT")
    ]

    # 5. SET [1:?] lower bound: IfcProductDefinitionShape.ShapeOfProduct.
    pds = b"#40=IFCPRODUCTDEFINITIONSHAPE($,$,(#4));"
    _, rel_pds0, rep_pds0 = run(ctx + pds)
    assert rel_pds0.inverse[(40, "SHAPEOFPRODUCT")] == []
    assert len(rep_pds0["findings"]) == 1
    f = rep_pds0["findings"][0]
    assert (f["kind"], f["id"], f["field_upper"], f["min"], f["max"], f["actual"]) == (
        "inverse", 40, "SHAPEOFPRODUCT", 1, None, 0
    ), f

    wall_pds = b"#10=IFCWALL('0000000000000000000010',$,'W1',$,$,$,#40,$,$);"
    slab_pds = b"#11=IFCSLAB('0000000000000000000011',$,'S1',$,$,$,#40,$,$);"
    _, rel_pds2, rep_pds2 = run(ctx + pds + wall_pds + slab_pds)
    assert rel_pds2.inverse[(40, "SHAPEOFPRODUCT")] == [10, 11]
    assert rep_pds2["findings"] == []

    # 6. Single-valued [1:1] inverse + LIST deduplication: IfcMaterialLayer.ToMaterialLayerSet.
    layer = b"#50=IFCMATERIALLAYER($,100.,$,$,$,$,$);"
    lset1 = b"#51=IFCMATERIALLAYERSET((#50),'Set1',$);"
    lset2 = b"#52=IFCMATERIALLAYERSET((#50),'Set2',$);"
    lset_dup = b"#51=IFCMATERIALLAYERSET((#50,#50),'SymWall',$);"

    _, rel_ml0, rep_ml0 = run(layer)
    assert rel_ml0.inverse[(50, "TOMATERIALLAYERSET")] == []
    assert [(x["id"], x["field_upper"], x["min"], x["max"], x["actual"]) for x in rep_ml0["findings"]] == [
        (50, "TOMATERIALLAYERSET", 1, 1, 0)
    ]

    _, rel_ml1, rep_ml1 = run(layer + lset1)
    assert rel_ml1.inverse[(50, "TOMATERIALLAYERSET")] == [51]
    assert rep_ml1["findings"] == []

    # Same referrer listing the layer twice in a LIST collapses to one referring set instance.
    _, rel_mld, rep_mld = run(layer + lset_dup)
    assert rel_mld.inverse[(50, "TOMATERIALLAYERSET")] == [51]
    assert rep_mld["findings"] == []

    _, rel_ml2, rep_ml2 = run(layer + lset1 + lset2)
    assert rel_ml2.inverse[(50, "TOMATERIALLAYERSET")] == [51, 52]
    assert [(x["id"], x["field_upper"], x["min"], x["max"], x["actual"]) for x in rep_ml2["findings"]] == [
        (50, "TOMATERIALLAYERSET", 1, 1, 2)
    ]

    # Single-valued [1:1] via subtype: IfcOpeningElement inherits IfcFeatureElementSubtraction.VoidsElements.
    opening = b"#60=IFCOPENINGELEMENT('0000000000000000000060',$,'Op',$,$,$,$,$,$);"
    void1 = b"#61=IFCRELVOIDSELEMENT('0000000000000000000061',$,$,$,#10,#60);"
    void2 = b"#62=IFCRELVOIDSELEMENT('0000000000000000000062',$,$,$,#10,#60);"
    assert len(run(wall + opening)[2]["findings"]) == 1
    assert run(wall + opening + void1)[2]["findings"] == []
    _, rel_v2, rep_v2 = run(wall + opening + void1 + void2)
    assert rel_v2.inverse[(60, "VOIDSELEMENTS")] == [61, 62]
    assert rel_v2.inverse[(10, "HASOPENINGS")] == [61, 62]
    assert [(x["id"], x["field_upper"]) for x in rep_v2["findings"]] == [(60, "VOIDSELEMENTS")]

    # 7. SELECT-wrapped aggregate: IfcPropertySetDefinitionSet in IfcRelDefinesByProperties.
    ps1 = b"#70=IFCPROPERTYSET('0000000000000000000070',$,'P1',$,());"
    ps2 = b"#71=IFCPROPERTYSET('0000000000000000000071',$,'P2',$,());"
    rdef_direct = b"#72=IFCRELDEFINESBYPROPERTIES('0000000000000000000072',$,$,$,(#10),#70);"
    rdef_set = (b"#73=IFCRELDEFINESBYPROPERTIES('0000000000000000000073',$,$,$,(#10),"
                b"IFCPROPERTYSETDEFINITIONSET((#70,#71)));")
    _, rel_def, rep_def = run(wall + ps1 + ps2 + rdef_direct + rdef_set)
    assert rel_def.inverse[(70, "DEFINESOCCURRENCE")] == [72, 73]
    assert rel_def.inverse[(71, "DEFINESOCCURRENCE")] == [73]
    assert rel_def.inverse[(10, "ISDEFINEDBY")] == [72, 73]
    assert rep_def["findings"] == []

    # 8. Subtype of ref_entity + disjoint owners sharing same inverse field name:
    # IfcRelAssociatesMaterial (subtype of IfcRelAssociates) -> IfcObjectDefinition & IfcPropertyDefinition.
    mat = b"#80=IFCMATERIAL('Concrete',$,$);"
    rassoc = b"#81=IFCRELASSOCIATESMATERIAL('0000000000000000000081',$,$,$,(#10,#70),#80);"
    _, rel_ass, rep_ass = run(wall + ps1 + mat + rassoc)
    assert rel_ass.inverse[(10, "HASASSOCIATIONS")] == [81]
    assert rel_ass.inverse[(70, "HASASSOCIATIONS")] == [81]
    assert rel_ass.inverse[(80, "ASSOCIATEDTO")] == [81]
    assert rep_ass["findings"] == []

    # 9. Self-reference / cycle and u32::MAX entity IDs.
    big_a = 4294967294
    big_b = 4294967295
    cycle = (
        f"#{big_a}=IFCCARTESIANPOINT((0.,0.,0.));"
        f"#2=IFCAXIS2PLACEMENT3D(#{big_a},$,$);"
        f"#{big_b}=IFCLOCALPLACEMENT(#{big_b},#2);"
    ).encode()
    _, rel_cyc, rep_cyc = run(cycle)
    assert rel_cyc.inverse[(big_b, "REFERENCEDBYPLACEMENTS")] == [big_b]
    assert rep_cyc["findings"] == []

    # 10. Malformed Graph._project tolerance: wrong ref target type ignored cleanly,
    # missing/$ UNIQUE attribute skipped without false duplicate.
    wrong_ref = (
        b"#1=IFCCARTESIANPOINT((0.,0.,0.));"
        b"#20=IFCBUILDINGSTOREY('0000000000000000000020',$,'S1',$,$,$,$,$,$,$);"
        b"#30=IFCRELCONTAINEDINSPATIALSTRUCTURE('0000000000000000000030',$,$,$,(#1),#20);"
    )
    _, rel_wr, rep_wr = run(wrong_ref)
    assert (1, "CONTAINEDINSTRUCTURE") not in rel_wr.inverse
    assert rel_wr.inverse[(20, "CONTAINSELEMENTS")] == [30]
    assert rep_wr["findings"] == []

    dollar_gid = (
        b"#10=IFCWALL($,$,'W1',$,$,$,$,$,$);"
        b"#11=IFCSLAB($,$,'S1',$,$,$,$,$,$);"
    )
    _, _, rep_dg = run(dollar_gid)
    assert rep_dg["counts"]["unique_skipped"] == 2
    assert rep_dg["findings"] == []

    # 11. All 4 entity UNIQUE rules: positive and negative controls.
    # 11a. IfcRoot.UR1 (GlobalId) across distinct subtypes + multiple colliding groups.
    dup_root = (
        b"#10=IFCWALL('DUP_GID_00000000000001',$,'W1',$,$,$,$,$,$);"
        b"#11=IFCSLAB('DUP_GID_00000000000001',$,'S1',$,$,$,$,$,$);"
        b"#12=IFCWALL('DUP_GID_00000000000001',$,'W2',$,$,$,$,$,$);"
        b"#13=IFCWALL('DUP_GID_00000000000002',$,'W3',$,$,$,$,$,$);"
        b"#14=IFCSLAB('DUP_GID_00000000000002',$,'S2',$,$,$,$,$,$);"
        b"#15=IFCWALL('OK__GID_00000000000003',$,'W4',$,$,$,$,$,$);"
    )
    _, _, rep_dr = run(dup_root)
    assert rep_dr["counts"]["unique_violations"] == 2
    assert [(x["kind"], x["entity"], x["rule"], x["fields"], x["ids"], x["values"])
            for x in rep_dr["findings"]] == [
        ("unique", "IFCROOT", "UR1", ["GlobalId"], [10, 11, 12], ["'DUP_GID_00000000000001'"]),
        ("unique", "IFCROOT", "UR1", ["GlobalId"], [13, 14], ["'DUP_GID_00000000000002'"]),
    ], rep_dr["findings"]

    # 11b. IfcApplication.UR1 (ApplicationIdentifier) and UR2 (ApplicationFullName, Version).
    org = b"#1=IFCORGANIZATION($,'Org',$,$,$);"
    app_ok = (
        org
        + b"#2=IFCAPPLICATION(#1,'1.0','AppA','ID1');"
        + b"#3=IFCAPPLICATION(#1,'2.0','AppA','ID2');"  # same full name, different version
        + b"#4=IFCAPPLICATION(#1,'1.0','AppB','ID3');"  # same version, different full name
    )
    assert run(app_ok)[2]["findings"] == []

    app_ur1 = org + b"#2=IFCAPPLICATION(#1,'1.0','AppA','SAME');" + b"#3=IFCAPPLICATION(#1,'2.0','AppB','SAME');"
    rep_ur1 = run(app_ur1)[2]
    assert [(x["entity"], x["rule"], x["fields"], x["ids"]) for x in rep_ur1["findings"]] == [
        ("IFCAPPLICATION", "UR1", ["ApplicationIdentifier"], [2, 3])
    ]

    app_ur2 = org + b"#2=IFCAPPLICATION(#1,'1.0','AppA','ID1');" + b"#3=IFCAPPLICATION(#1,'1.0','AppA','ID2');"
    rep_ur2 = run(app_ur2)[2]
    assert [(x["entity"], x["rule"], x["fields"], x["ids"], x["values"]) for x in rep_ur2["findings"]] == [
        ("IFCAPPLICATION", "UR2", ["ApplicationFullName", "Version"], [2, 3], ["'AppA'", "'1.0'"])
    ]

    app_both = org + b"#2=IFCAPPLICATION(#1,'1.0','AppA','ID1');" + b"#3=IFCAPPLICATION(#1,'1.0','AppA','ID1');"
    rep_both = run(app_both)[2]
    assert [(x["entity"], x["rule"], x["ids"]) for x in rep_both["findings"]] == [
        ("IFCAPPLICATION", "UR1", [2, 3]),
        ("IFCAPPLICATION", "UR2", [2, 3]),
    ]

    # 11c. IfcPropertyEnumeration.UR1 (Name).
    enum_ok = (
        b"#2=IFCPROPERTYENUMERATION('Colors',(IFCLABEL('Red')),$);"
        b"#3=IFCPROPERTYENUMERATION('Sizes',(IFCLABEL('Large')),$);"
    )
    assert run(enum_ok)[2]["findings"] == []

    enum_bad = (
        b"#2=IFCPROPERTYENUMERATION('Colors',(IFCLABEL('Red')),$);"
        b"#3=IFCPROPERTYENUMERATION('Colors',(IFCLABEL('Blue')),$);"
    )
    rep_eb = run(enum_bad)[2]
    assert [(x["entity"], x["rule"], x["fields"], x["ids"], x["values"]) for x in rep_eb["findings"]] == [
        ("IFCPROPERTYENUMERATION", "UR1", ["Name"], [2, 3], ["'Colors'"])
    ]

    # 12. IFC4X3-specific dual inverse on IfcSystem and single-valued IfcSurfaceFeature.AdheresToElement.
    if filename == "IFC4X3.exp":
        sys_ent = b"#90=IFCSYSTEM('0000000000000000000090',$,'HVAC',$,$);"
        rref = b"#91=IFCRELREFERENCEDINSPATIALSTRUCTURE('0000000000000000000091',$,$,$,(#90),#20);"
        _, rel_sys, rep_sys = run(storey1 + sys_ent + rref)
        assert rel_sys.inverse[(90, "REFERENCEDINSTRUCTURES")] == [91]
        assert rel_sys.inverse[(90, "SERVICESFACILITIES")] == [91]
        assert rep_sys["findings"] == []

        sf = b"#92=IFCSURFACEFEATURE('0000000000000000000092',$,'Patch',$,$,$,$,$,$);"
        adh = b"#93=IFCRELADHERESTOELEMENT('0000000000000000000093',$,$,$,#10,(#92));"
        assert [(x["id"], x["field_upper"], x["min"], x["max"], x["actual"])
                for x in run(wall + sf)[2]["findings"]] == [(92, "ADHERESTOELEMENT", 1, 1, 0)]
        _, rel_sf, rep_sf = run(wall + sf + adh)
        assert rel_sf.inverse[(92, "ADHERESTOELEMENT")] == [93]
        assert rel_sf.inverse[(10, "HASSURFACEFEATURES")] == [93]
        assert rep_sf["findings"] == []

    print(f"{filename} passed all {expected_inv} INVERSE + {expected_uniq} UNIQUE diagnostic checks.")


def _test_examples_and_cli(args):
    ifc4 = args.schemas / "IFC4_ADD2_TC1.exp"
    for name in ("boundary.ifc", "placement.ifc", "ratio.ifc", "segment.ifc"):
        src = (ROOT / "tests/examples" / name).read_bytes()
        graph = Graph._project(src, ifc4, args.columns, args.objects)
        rel = Relations(graph, ifc4)
        rep = rel.check(args.aggregate)
        _assert_json_roundtrip(rep)
        assert rep["findings"] == [], (name, rep["findings"])
        if name == "boundary.ifc":
            assert rel.inverse[(33774, "BOUNDEDBY")] == [77426]
        elif name == "placement.ifc":
            assert rel.inverse[(100, "REFERENCEDBYPLACEMENTS")] == [200]
            assert rel.inverse[(200, "REFERENCEDBYPLACEMENTS")] == []

    with TemporaryDirectory() as tmp:
        good_file = Path(tmp) / "good.ifc"
        bad_file = Path(tmp) / "bad.ifc"
        good_file.write_bytes(build(b"#1=IFCCARTESIANPOINT((0.,0.));")[0])
        bad_file.write_bytes(build(
            b"#10=IFCWALL('SAME_GID_0000000000001',$,$,$,$,$,$,$,$);"
            b"#11=IFCSLAB('SAME_GID_0000000000001',$,$,$,$,$,$,$,$);"
        )[0])
        cmd = [
            sys.executable, str(ROOT / "tools/relations.py"),
            "--schema", str(ifc4),
            "--columns", str(args.columns),
            "--objects", str(args.objects),
            "--aggregate", str(args.aggregate),
        ]
        r_ok = subprocess.run([*cmd, str(good_file)], capture_output=True, text=True, timeout=30)
        assert r_ok.returncode == 0, (r_ok.returncode, r_ok.stderr, r_ok.stdout)
        j_ok = json.loads(r_ok.stdout)
        assert j_ok["counts"]["violations"] == 0

        r_bad = subprocess.run([*cmd, str(bad_file)], capture_output=True, text=True, timeout=30)
        assert r_bad.returncode == 1, (r_bad.returncode, r_bad.stderr, r_bad.stdout)
        j_bad = json.loads(r_bad.stdout)
        assert j_bad["counts"]["unique_violations"] == 1
        assert j_bad["findings"][0]["ids"] == [10, 11]

        bad_schema = Path(tmp) / "bad.exp"
        bad_schema.write_bytes(b"SCHEMA BAD; END_SCHEMA;")
        r_err = subprocess.run(
            [sys.executable, str(ROOT / "tools/relations.py"), str(good_file),
             "--schema", str(bad_schema), "--columns", str(args.columns),
             "--objects", str(args.objects), "--aggregate", str(args.aggregate)],
            capture_output=True, text=True, timeout=30,
        )
        assert r_err.returncode == 2, (r_err.returncode, r_err.stderr)
    print("Tiny example fixtures and CLI exit codes (0/1/2) passed.")


def _test_model(args):
    schema = args.schemas / "IFC4_ADD2_TC1.exp"
    graph = Graph._project(args.model.read_bytes(), schema, args.columns, args.objects)
    rel = Relations(graph, schema)
    report = rel.check(args.aggregate)
    _assert_json_roundtrip(report)
    counts = report["counts"]
    assert report["schema"] == "IFC4_ADD2_TC1"
    assert report["instances"] == len(graph.nodes)
    assert counts["inverse_declarations"] == 153
    assert counts["unique_declarations"] == 4
    assert counts["inverse_slots"] == len(rel.inverse)
    assert counts["inverse_checks"] == len(rel.inverse)
    assert counts["unique_checks"] == 4
    assert counts["violations"] == len(report["findings"])
    assert counts["inverse_violations"] + counts["unique_violations"] == len(report["findings"])
    for (tid, field), refs in rel.inverse.items():
        assert tid in graph.nodes and field == field.upper()
        assert isinstance(refs, list) and all(isinstance(r, int) and r in graph.nodes for r in refs)
    print("Model relations summary:", json.dumps(counts), f"findings={len(report['findings'])}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("schemas", "columns", "objects", "aggregate"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()
    _check_schema_pinning(args)
    _test_schema(args, "IFC4_ADD2_TC1.exp", 153, 4)
    _test_schema(args, "IFC4X3.exp", 165, 4)
    _test_examples_and_cli(args)
    if args.model:
        _test_model(args)


if __name__ == "__main__":
    main()
