"""Try incorrect implementations against unchanged contracts in disposable runfiles."""
import argparse
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
# An open goal in the named function is required. Compiler errors and timeouts fail the test.
MUTATIONS = [
    ("decimal", "extend", "Some(id * 10 + d)", "Some(id * 9 + d)"),
    ("keyword", "keyword", "b != b'_'", "b != b'!'"),
    ("short comment", "comment", "return Some(i + 1);", "return Some(i);"),
    ("quotes", "literal", "bytes[i] != 39", "bytes[i] != 33"),
    ("separator", "group", "b == b';' || b == b'='", "b == b';' || b == b'!'"),
    ("record end", "next", "Ok(Some((id, k, h, start, end)))", "Ok(Some((id, k, h, start, h)))"),
    ("truncated input", "next", "if start == bytes.len() {", "if start <= bytes.len() {"),
    ("spurious refusal", "record", "bytes[start] != b'#' {", "start == 0 || bytes[start] != b'#' {"),
    ("synthetic ID", "next", "Ok(Some((id, k, h, start, end)))", "Ok(Some((0, k, h, start, end)))"),
]


CONTROLS = {
    "scanner": MUTATIONS,
    "values": [
        ("discard accepted result", "valid", "    accepted\n}", "    false\n}"),
        ("reject all lists", "valid", "scanner::trivia(bytes, end) == bytes.len()", "false"),
        ("extra nesting level", "valid", "group(bytes, start, 127, false)", "group(bytes, start, 128, false)"),
        ("accept broken lists", "valid", "        None => false,", "        None => true,"),
    ],
    "envelope": [
        ("false overlap", "locate", "if start > stop {", "if start >= stop {"),
    ],
    "wire": [
        ("changed record marker", "line", "out.push(b'R');", "out.push(b'X');"),
        ("wrong digit", "number", "out.push(b'0' + n as u8);", "out.push(b'1' + n as u8);"),
    ],
    "refs": [
        ("lost reference", "walk", "ids.push(id);", "ids.push(0);"),
    ],
    "ids": [
        ("allow duplicates", "unique", "ids[i - 1] >= ids[i]", "ids[i - 1] > ids[i]"),
        ("accept missing ID", "contains", "Err(_) => false,", "Err(_) => true,"),
    ],
    "graph": [
        ("ignore duplicate", "check", "return 2;", "return 0;"),
        ("ignore broken link", "check", "return 3;", "return 0;"),
    ],
    "kinds": [
        ("mislabel direction", "decide", "return 3;", "return 1;"),
    ],
    "shape": [
        ("one point line", "close", "n != 0 || m < 2", "n != 0 || m < 1"),
        ("reject three coordinates", "close", "n > 3", "n > 2"),
    ],
    "magnitude": [
        ("accept zero digit", "component", "b >= b'1'", "b >= b'0'"),
    ],
    "dimensions": [
        ("index directions as points", "points", "node.1 == 1", "node.1 == 3"),
    ],
    "model": [
        ("claim every row covered", "covered", "if node.1 == 0", "if node.1 == 4"),
    ],
    "lookup": [
        ("return first row for any match", "find", "return Some(i);", "return Some(0);"),
    ],
    "fields": [
        ("accept missing close", "closing", "return false;", "return true;"),
    ],
    "fixed": [
        ("rescale tenths", "pad", "return Some(raw * 100000);", "return Some(raw * 10000);"),
    ],
    "metric": [
        ("drop Z axis", "squared", "Some(x + y + z)", "Some(x + y)"),
    ],
    "segment": [
        ("use first vertex twice", "edge", "refs[index + 1]", "refs[index]"),
        ("swap endpoint identities", "measure", "Some((line, left, right, squared))", "Some((line, right, left, squared))"),
    ],
    "wide": [
        ("invert coordinate sign", "parse", "if negative {", "if !negative {"),
    ],
    "precise": [
        ("return delta without squaring", "component", "Some(d * d)", "Some(d)"),
    ],
    "exact": [
        ("exchange high precision endpoints", "measure", "Some((line, left, right, squared))",
         "Some((line, right, left, squared))"),
    ],
    "bignat": [
        ("discard carry", "step", "(n % 10, n / 10)", "(n % 10, 0)"),
        ("drop addend", "add", "accumulate(a, 1, b)", "accumulate(a, 0, b)"),
        ("reverse strict comparison", "lt", "!le(b, a)", "!le(a, b)"),
        ("lose borrow", "subtract_digit", "(x + 10 - debt, 1)", "(x + 10 - debt, 0)"),
    ],
    "decimal": [
        ("duplicate Y", "squared", "bignat::add(&xy, &z)", "bignat::add(&xy, &y)"),
    ],
    "layout": [
        ("allow missing mandatory", "accepts", "(arg == b'1' && slot == b'1')", "(arg == b'1' && slot == b'0')"),
    ],
    "frame": [
        ("invert translation", "dot", "x + y + z + t", "x + y + z - t"),
    ],
    "conformance": [
        ("invert class match", "reaches", "if a == b { return true; }", "if a == b { return false; }"),
    ],
    "aggregate": [
        ("reject lower boundary", "valid", "classes.len() < lo as usize", "classes.len() <= lo as usize"),
    ],
    "required": [
        ("misreport missing offset", "inspect", "Some(offset)", "Some(h)"),
    ],
    "positive": [
        ("accept wrong entity", "inspect", "!kinds::same(key, keyword)", "kinds::same(key, keyword)"),
    ],
    "dispatch": [
        ("substitute first schema entry", "find", "return Some(i);", "return Some(0);"),
    ],
    "globalid": [
        ("accept excessive leading digit", "check", "first > b'3'", "first > b'4'"),
    ],
    "assessment": [
        ("suppress wrapped failure", "supplied", "if sign == 4 || sign == 5 { return 3; }",
         "if sign == 4 || sign == 5 { return 0; }"),
        ("accept malformed identifier", "content", "return 7;", "return 0;"),
    ],
    "signs": [
        ("reverse mantissa sign", "sign", "if bytes[start] == b'-' { return 1; }",
         "if bytes[start] == b'-' { return 3; }"),
    ],
    "binding": [
        ("accept truncated row", "row_status", "else if declared == supplied { 0 } else { 1 }",
         "else if declared == supplied { 0 } else { 0 }"),
        ("redirect field to slot zero", "cell", "policy(slots, index)", "policy(slots, 0)"),
        ("invent passing verdict", "cell", "base + b, code, verdict", "base + b, code, 0"),
        ("suppress result rows", "load", "Some((rows, nodes))", "Some((rows, Vec::new()))"),
    ],
    "profile": [
        ("invert schema uniqueness", "accept", "if seen || !selected(args, x3)",
         "if !seen || !selected(args, x3)"),
    ],
    "wr11": [
        ("render non-targets", "row", "if e.1 != 4", "if e.1 == 4"),
        ("replace map count with aspect count", "row", "wire::field(&mut out, v.1);",
         "wire::field(&mut out, v.2);"),
        ("invert verdict", "bit", "if pass { 1 } else { 0 }", "if pass { 0 } else { 1 }"),
        ("swap WR11 table", "select", "checked(bytes, false, four)", "checked(bytes, false, three)"),
    ],
    "sources": [
        ("read map origin", "links", "if code == 2 { return read(args, code, 1); }",
         "if code == 2 { return read(args, code, 0); }"),
        ("accept non-reference", "bare", "bytes[start] == b'#'", "bytes[start] != b'#'"),
    ],
    "roles": [
        ("wrong role count", "decide", "let a = count(events, target, 3);", "let a = count(events, target, 2);"),
        ("use equality for parity", "xor", "    a != b", "    a == b"),
    ],
    "chain": [
        ("reject i64 max", "narrow", "x > 9223372036854775807", "x > 9223372036854775806"),
    ],
    "ledger": [
        ("invert header check", "checked", "if !profile::matches(bytes, x3)", "if profile::matches(bytes, x3)"),
        ("swap IFC4 table", "select", "checked(bytes, false, four)", "checked(bytes, false, three)"),
        ("erase row verdict", "row", "wire::field(&mut out, node.4 as usize);",
         "wire::field(&mut out, 0);"),
        ("substitute policy for verdict", "cell", "wire::field(out, c.3 as usize);",
         "wire::field(out, c.2 as usize);"),
        ("corrupt ledger prefix", "row", "out.push(b'R');", "out.push(b'X');"),
    ],
    "precision": [
        ("drop final nine", "put", "b <= b'9'", "b < b'9'"),
    ],
    "scale": [
        ("reject exact shift limit", "sum_at", "gap > 1000000", "gap >= 1000000"),
        ("invert combined operand", "combine", "return signed(&left, sa, &right, !sb);", "return signed(&left, sa, &right, sb);"),
        ("misalign exponent", "common", "return (x, 0, (y as i64 - x as i64) as usize);",
         "return (x, 1, (y as i64 - x as i64) as usize);"),
    ],
    "compose": [
        ("drop homogeneous translation", "columns", "(a.3, b.3, c.3, w)", "(a.3, b.3, c.3, 0)"),
    ],
    "logic": [
        ("negate true incorrectly", "complement", "if x == b'T' { return b'F'; }", "if x == b'T' { return b'T'; }"),
    ],
    "negative": [
        ("accept a plus sign", "negative", "bytes[start] != b'-'", "bytes[start] != b'+'"),
    ],
    "project": [
        ("ignore broken graph", "certify", "return 3;", "return 0;"),
        ("accept another project", "check", "return 2;", "return 0;"),
    ],
    "parser": [
        ("wrong error byte", "body", "Some(base + start)", "Some(base + h)"),
        ("empty output", "parse", "Some((base, stop)) => body(bytes.split_at(stop).0.split_at(base).1, base)",
         "Some((base, stop)) => (Vec::new(), None)"),
    ],
    "expschema": [
        ("drop compiled result", "compile", "build(exp_bytes)", "None"),
    ],
    "inverses": [
        ("off-by-one upper bound", "within",
         "rule.3 <= n && n <= rule.4", "rule.3 <= n && n < rule.4"),
        ("swap owner and referrer", "blocks",
         "let referrers = mask(parents, rule.1);", "let referrers = mask(parents, rule.0);"),
    ],
    "uniqueness": [
        ("keep leading zeros in instance name", "name",
         "if lead && b == b'0' { continue; }", "if false && lead && b == b'0' { continue; }"),
        ("ignore derived marker", "marker",
         "value[0] == b'$' || value[0] == b'*'", "value[0] == b'$' || value[0] == b'$'"),
        ("force passing duplicate verdict", "step",
         "line(out, k, node.0, nodes[j].0, j == i)", "line(out, k, node.0, nodes[j].0, true)"),
    ],
    "reftypes": [
        ("drop derived marker", "marker", "b == b'$' || b == b'*'", "b == b'$'"),
        ("allow trailing ref bytes", "instance",
         "if end != bytes.len() { return None; }", "if end > bytes.len() { return None; }"),
        ("skip subtype check", "reference_id",
         "if !conformance::accepts(parents, class as u32 + 1, choices) { return None; }",
         "if false && !conformance::accepts(parents, class as u32 + 1, choices) { return None; }"),
        ("allow integer for real", "scalar",
         "9 => number(bytes) && !integer(bytes),", "9 => number(bytes),"),
        ("disable ref set uniqueness", "ref_list",
         "aggregate::valid(bounds.0, bounds.1, bounds.2, ids)",
         "aggregate::valid(bounds.0, bounds.1, false, ids)"),
        ("accept extra supplied slot", "check_cell",
         "if i >= slots.len() { return (a, b, status, false); }",
         "if i >= slots.len() { return (a, b, status, true); }"),
    ],
    "wherevm": [
        ("invert tri_not(0)", "tri_not", "if x == 0 { return 1; }", "if x == 0 { return 0; }"),
        ("absent TYPEOF returns Unknown", "eval_type_of",
         "    let Some(k) = deref_node(bytes, nodes, node, slot) else { return 0; };\n    if matches_class(parents, &nodes[k], target_class) { 1 } else { 0 }",
         "    let Some(k) = deref_node(bytes, nodes, node, slot) else { return 2; };\n    if matches_class(parents, &nodes[k], target_class) { 1 } else { 0 }"),
        ("corrupt verdict wire prefix", "verdict_line", "out.push(b'V');", "out.push(b'X');"),
        ("accept wrong-arity row", "arity_ok",
         "status == 0 || status == 2", "status == 0 || status == 1"),
        ("allow zero class ID", "valid_class",
         "cls > 0 && (cls as usize) < parents.len()", "(cls as usize) < parents.len()"),
        ("treat derived '*' as supplied", "is_absent",
         "b - a == 1 && (bytes[a] == b'$' || bytes[a] == b'*')", "b - a == 1 && bytes[a] == b'$'"),
    ],
    "support": [
        ("accept a zero byte", "ends", "if b == 0 { return true; }", "if b == 0 { return false; }"),
        ("accept the text pattern", "ends", "{ return page; }", "{ return false; }"),
        ("accept a split end of comment", "ends", "if bytes[i - 1] != b'*' { return true; }", "if bytes[i - 1] != b'*' { return false; }"),
        ("accept slash, star, slash", "ends", "i >= 2 && bytes[i - 2] == b'/'", "false"),
        ("refuse every end of comment", "ends", "i >= 2 && bytes[i - 2] == b'/'", "true"),
        ("read a space as something in between", "supported", "b >= 32", "b > 32"),
        ("read 0x7F as a plain byte", "supported", "b <= 126", "b <= 127"),
        ("take any S for the letter", "supported", "letter = both(b == b'S', slash);", "letter = b == b'S';"),
        ("leave out the last byte", "supported", "while i < bytes.len()", "while i + 1 < bytes.len()"),
    ],
    "placement": [
        ("strict square root", "isqrt", "if mid * mid <= n {", "if mid * mid < n {"),
        ("reflect 2D frame", "build_basis_2d",
         "let y: Vec3 = (ndy, dx, 0);", "let y: Vec3 = (dy, dx, 0);"),
        ("drop minus sign", "parse_decimal", "Some((-val, norm_exp))", "Some((val, norm_exp))"),
        ("swap point X and Y", "read_point", "align_point(d0, d1, d2)", "align_point(d1, d0, d2)"),
    ],
}


def check_rejection(output, crate, function):
    """Accept a generated open goal or failed tactic in the specific handwritten proof."""
    errors = re.split(r"^error: ", output, flags=re.MULTILINE)[1:]
    goals = []
    proofs = (ROOT / crate / "proofs/Lib.antt").read_text(encoding="utf-8").splitlines()
    for error in errors:
        if error.startswith(f"`{function}` has goals that its tactic doesn't prove"):
            names = re.findall(r"^    goal ([^, ]+)", error, re.MULTILINE)
            if not names:
                return []
            goals.extend(names)
            continue
        location = re.search(rf"--> {crate}/proofs/Lib.antt:(\d+):", error)
        # A typed proof constructor can also fail by producing the original
        # byte or ID where the mutated code now requires a different one.
        wrong_digit = (crate == "wire" and function == "number"
                       and error.startswith("this `one` lands at index")
                       and "48 + p.args.n" in error and "49 + p.args.n" in error)
        wrong_id = (crate == "refs" and function == "walk"
                    and "expected type" in error and "p.in_ok-id.field-0.0" in error
                    and "p.loop-i.ids ++ 0 ∷ []" in error)
        # Swapping row indices preserves the metric. The left and right
        # vertex obligations then lack witnesses for those indices.
        wrong_endpoint = (crate in ("segment", "exact") and function == "measure"
                          and "`grind` builds no proof here" in error
                          and "found no value for it" in error
                          and re.search(r"p\.vertex-(left|right)\.ensures\.sound", error))
        # The selection proof must consume the policy at the current position.
        # Redirecting every field to zero changes exactly this premise.
        wrong_slot = (crate == "binding" and function == "cell"
                      and error.startswith("expected type `Policy p.args.slots.now 0 c.2`")
                      and "has type `Policy p.args.slots.now p.args.index c.2`" in error)
        wrong_verdict = (crate == "uniqueness" and function == "step"
                         and "expected type `Line " in error
                         and "eqb p.first-j.result p.args.i" in error
                         and "true p.line.result" in error)
        if not location or not (
            "found no proof" in error
            or "the goal does not follow" in error
            or "`grind` builds no proof here" in error
            or wrong_digit or wrong_id or wrong_endpoint or wrong_slot or wrong_verdict
        ):
            return []
        line = int(location[1])
        signature = next((s for s in reversed(proofs[:line]) if s.startswith("pub ")), "")
        if not signature.startswith(f"pub {function}-"):
            return []
        goals.append(signature.split()[1])
    return goals


def check_crate(crate, bazel_bin=None):
    dev = (bazel_bin or (ROOT / "bazel-bin")) / f"{crate}/{crate}.dev"
    if not dev.is_file():
        raise SystemExit(f"Build //{crate}:{crate}.dev first")
    with tempfile.TemporaryDirectory(prefix="rattle-controls-") as temp:
        root = Path(temp)
        work = root / "_main"
        runfiles = dev.with_name(f"{crate}.dev.runfiles")
        for item in runfiles.iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
        shutil.copytree(ROOT / crate, work / crate)
        # Preserve any nested subpackage build artifacts (e.g. expschema/lex/*.rti) from runfiles.
        crate_runfiles = runfiles / "_main" / crate
        if crate_runfiles.is_dir():
            for sub in crate_runfiles.iterdir():
                dst = work / crate / sub.name
                if sub.is_dir() and sub.name not in ("src", "specs", "proofs"):
                    if dst.exists():
                        shutil.rmtree(dst)
                    dst.symlink_to(sub.resolve(), target_is_directory=True)
        # Keep dependency contracts identical to the linked build. Never write
        # the crate under test through a runfiles symlink.
        for dep in (runfiles / "_main").iterdir():
            if dep.name != crate:
                (work / dep.name).symlink_to(dep.resolve(), target_is_directory=dep.is_dir())
        source = work / crate / "src/lib.rt"
        original = source.read_text(encoding="utf-8")

        def trial():
            return subprocess.run([str(dev)], cwd=work, text=True, timeout=120,
                                  env=dict(os.environ, RATTLE_DEV_STATE=str(root / "dev")),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

        baseline = trial()
        if baseline.returncode or f"{crate} passes its trial" not in baseline.stdout:
            raise SystemExit("Baseline failed\n" + baseline.stdout)
        failures = []
        for name, function, before, after in CONTROLS[crate]:
            if original.count(before) != 1:
                raise SystemExit(f"{name}: expected one mutation site")
            source.write_text(original.replace(before, after), encoding="utf-8")
            result = trial()
            goals = check_rejection(result.stdout, crate, function)
            if result.returncode != 1 or not goals:
                failures.append(name)
                print(f"{name}: unexpected trial result {result.returncode}\n{result.stdout[:900]}")
                continue
            print(f"{name} rejected in {function}: {', '.join(goals)}", flush=True)
        if failures:
            raise SystemExit(f"Unexpected results for {failures}")
        print(f"{len(CONTROLS[crate])} negative proof controls passed for {crate}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crate", choices=[*CONTROLS, "all"], default="scanner")
    parser.add_argument("--bazel-bin", type=Path, default=ROOT / "bazel-bin")
    args = parser.parse_args()
    choice = args.crate
    for crate in (CONTROLS if choice == "all" else [choice]):
        check_crate(crate, args.bazel_bin)


if __name__ == "__main__":
    main()
