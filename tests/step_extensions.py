"""Verify STEP-21 Part 21 extensions in scanner, envelope, and parser.

Checks:
1. Baseline proof trials for scanner.dev, envelope.dev, parser.dev (plus downstream
   values.dev and refs.dev) in a disposable /tmp runfiles workspace with freshly
   rebuilt .rti/.contracts for modified crates.
2. Nine negative proof controls (3 per crate) targeting:
   - scanner: \\S\\' page-directive stepping, \\\\ escaped backslash, complex entity k==h
   - envelope: parameterized DATA(...), multi-DATA section counting, END-ISO-10303-21 trailing trivia
   - parser: locate_all dropping extra DATA sections, empty complex (), skipping complex validation
3. Spec-oracle parity against all 11 vectors in ifc-lite's step-page-directive.json
   plus edge cases (\\\\S\\', unclosed \\S\\', non-printable \\S\\n', complex instances,
   multiple bare and parameterized DATA sections).
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BAZEL_BIN = ROOT.parent / "rattle-ifc-build/bazel-bin"
DEFAULT_FIXTURE = Path(os.environ.get("IFC_STEP_PAGE_FIXTURE", str(Path.home() / "build-workers/ifc-lite/rust/core/tests/fixtures/step-page-directive.json")))


CONTROLS = {
    "scanner": [
        (
            "truncated page directive",
            "literal",
            "i += 3;",
            "i += 2;",
        ),
        (
            "broken escaped backslash",
            "literal",
            "if i < bytes.len() && bytes[i] == b'\\\\' {",
            "if i < bytes.len() && bytes[i] == b'/' {",
        ),
        (
            "wrong complex keyword end",
            "record_any",
            "return Some((id, k, k, semi + 1));",
            "return Some((id, k, close, semi + 1));",
        ),
    ],
    "envelope": [
        (
            "reject parameterized data",
            "data_open_scan",
            "if bytes[j] != b'(' {",
            "if bytes[j] != b'[' {",
        ),
        (
            "miscount extra data section",
            "locate_multi_scan",
            "count += 1;",
            "count += 0;",
        ),
        (
            "ignore trailing bytes after trailer",
            "trailer_end_scan",
            "at == bytes.len()",
            "true",
        ),
    ],
    "parser": [
        (
            "corrupt second data section span",
            "locate_all_scan",
            "out.push((b, s));",
            "out.push((b0, s0));",
        ),
        (
            "accept empty complex instance",
            "complex_valid",
            "if !seen {\n                return false;\n            }",
            "if false && !seen {\n                return false;\n            }",
        ),
        (
            "skip complex argument validation",
            "body_any",
            "complex_valid(args)",
            "true",
        ),
    ],
}


def build_crate_artifacts(rattle: Path, work: Path, crate: str, dev_path: Path):
    """Build <crate>.rti and <crate>.contracts inside the disposable workspace."""
    line = next(l for l in dev_path.read_text(encoding="utf-8").splitlines() if "rattle theorem" in l)
    toks = shlex.split(line)
    ifaces, keep = [], []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "--interface":
            ifaces.extend([t, toks[i + 1]])
            keep.extend([t, toks[i + 1]])
            i += 2
        elif t in ("--logic", "--logic-hashes", "--checked-logic", "--contracts"):
            keep.extend([t, toks[i + 1]])
            i += 2
        elif t == "--spec":
            keep.extend(["--antt", toks[i + 1]])
            i += 2
        else:
            i += 1
    r1 = subprocess.run(
        [
            str(rattle), "interface",
            "--crate-name", crate,
            "--output", str(work / f"{crate}/{crate}.rti"),
            *ifaces,
            f"{crate}/src/lib.rt",
        ],
        cwd=work, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
    )
    if r1.returncode != 0:
        raise SystemExit(f"{crate} interface failed:\n{r1.stdout}")
    r2 = subprocess.run(
        [
            str(rattle), "contracts",
            "--threads", str(os.cpu_count() or 4),
            "--untracked",
            "--crate-name", crate,
            "--output", str(work / f"{crate}/{crate}.contracts"),
            *keep,
            f"{crate}/src/lib.rt",
        ],
        cwd=work, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
    )
    if r2.returncode != 0:
        raise SystemExit(f"{crate} contracts failed:\n{r2.stdout}")


def check_rejection(output: str, crate: str, function: str):
    """Accept an open goal or failed proof in the targeted function (no syntax errors)."""
    errors = re.split(r"^error: ", output, flags=re.MULTILINE)[1:]
    if not errors:
        return []
    proofs = (ROOT / crate / "proofs/Lib.antt").read_text(encoding="utf-8").splitlines()
    goals = []
    for error in errors:
        if error.startswith(f"`{function}` has goals that its tactic doesn't prove"):
            names = re.findall(r"^    goal ([^, ]+)", error, re.MULTILINE)
            if not names:
                return []
            goals.extend(names)
            continue
        loc = re.search(rf"--> {crate}/proofs/Lib.antt:(\d+):", error)
        if not loc or not (
            "found no proof" in error
            or "the goal does not follow" in error
            or "the goal fails" in error
            or "stopped at its own limit" in error
            or "`grind` builds no proof here" in error
            or "expected type" in error
        ):
            return []
        line = int(loc[1])
        sig = next((s for s in reversed(proofs[:line]) if s.startswith("pub ")), "")
        if not sig.startswith(f"pub {function}-"):
            return []
        goals.append(sig.split()[1])
    return goals


def verify_proofs_and_controls(bazel_bin: Path):
    """Run baseline trials (scanner, envelope, parser, values, refs) and 9 negative proof controls."""
    pdev = bazel_bin / "parser/parser.dev"
    prunfiles = pdev.with_name("parser.dev.runfiles")
    for crate in ("scanner", "envelope", "parser", "values", "refs"):
        if not (bazel_bin / f"{crate}/{crate}.dev").is_file():
            raise SystemExit(f"Missing {bazel_bin / f'{crate}/{crate}.dev'}")

    with tempfile.TemporaryDirectory(prefix="rattle-step-ext-") as tmp:
        root = Path(tmp)
        work = root / "_main"
        for item in prunfiles.iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
        work.mkdir()
        rattle = root / "rattle+/rattle"

        for crate in ("scanner", "values", "envelope", "parser", "refs"):
            shutil.copytree(ROOT / crate, work / crate)

        # Build dependency contracts in topological order so every downstream .dev
        # sees the exact updated specs and interfaces.
        for dep in ("scanner", "values", "envelope"):
            build_crate_artifacts(rattle, work, dep, bazel_bin / f"{dep}/{dep}.dev")

        def run_dev(crate: str):
            return subprocess.run(
                [str(bazel_bin / f"{crate}/{crate}.dev")],
                cwd=work,
                text=True,
                timeout=120,
                env=dict(os.environ, RATTLE_DEV_STATE=str(root / f"state-{crate}")),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )

        # 1. Baseline trials (including downstream values & refs compatibility).
        for crate in ("scanner", "values", "refs", "envelope", "parser"):
            res = run_dev(crate)
            if res.returncode != 0 or f"{crate} passes its trial" not in res.stdout:
                raise SystemExit(f"Baseline trial failed for {crate}:\n{res.stdout}")
            print(f"[PASS] {crate}.dev baseline trial passed (0 open goals, 0 axioms).", flush=True)

        # 2. Negative proof controls (3 per crate = 9 total).
        total_controls = 0
        for crate in ("scanner", "envelope", "parser"):
            src_path = work / crate / "src/lib.rt"
            original = src_path.read_text(encoding="utf-8")
            for name, fn, before, after in CONTROLS[crate]:
                if original.count(before) != 1:
                    raise SystemExit(f"{crate}/{name}: expected 1 mutation site, found {original.count(before)}")
                src_path.write_text(original.replace(before, after, 1), encoding="utf-8")
                try:
                    res = run_dev(crate)
                finally:
                    src_path.write_text(original, encoding="utf-8")
                goals = check_rejection(res.stdout, crate, fn)
                if res.returncode != 1 or not goals:
                    raise SystemExit(
                        f"{crate}/{name}: unexpected rejection result rc={res.returncode}\n{res.stdout[:1200]}"
                    )
                total_controls += 1
                print(f"[REJECTED] {crate}::{fn} ({name}) -> {', '.join(goals)}", flush=True)

        print(f"All {total_controls} negative proof controls rejected as expected.", flush=True)


# --- Exact Python spec oracle mirroring scanner/envelope/parser specs ---

def oracle_literal(bs: bytes, start: int):
    """Exact mirror of scanner::literal / Grammar.Text & Grammar.Literal."""
    i = start
    n = len(bs)
    while i < n:
        b = bs[i]
        i += 1
        if b == 39:
            if i == n or bs[i] != 39:
                return i
            i += 1
            continue
        if b == 92:  # '\\'
            if i < n and bs[i] == 92:
                i += 1
                continue
            if i < n and bs[i] == 83 and i + 1 < n and bs[i + 1] == 92 and i + 2 < n and 32 <= bs[i + 2] <= 126:
                i += 3
                continue
    return None


def oracle_comment(bs: bytes, start: int):
    i = start
    n = len(bs)
    while i < n:
        b = bs[i]
        i += 1
        if b == 42 and i < n and bs[i] == 47:
            return i + 1
    return None


def oracle_trivia(bs: bytes, start: int):
    i = start
    n = len(bs)
    while i < n:
        b = bs[i]
        if b == 32 or (9 <= b <= 13):
            i += 1
        elif b == 47 and i + 1 < n and bs[i + 1] == 42:
            end = oracle_comment(bs, i + 2)
            if end is None:
                return i
            i = end
        else:
            return i
    return i


def oracle_group(bs: bytes, start: int):
    n = len(bs)
    if start == n or bs[start] != 40:
        return None
    i = start + 1
    depth = 1
    while i < n:
        b = bs[i]
        i += 1
        if b == 40:
            depth += 1
        elif b == 41:
            if depth == 1:
                return i
            depth -= 1
        elif b == 39:
            end = oracle_literal(bs, i)
            if end is None:
                return None
            i = end
        elif b == 47 and i < n and bs[i] == 42:
            end = oracle_comment(bs, i + 1)
            if end is None:
                return None
            i = end
        elif b in (59, 61):
            return None
    return None


def oracle_next_any(bs: bytes, pos: int):
    """Exact mirror of scanner::next_any."""
    at = oracle_trivia(bs, pos)
    n = len(bs)
    if at == n:
        return ("ok", None)
    if bs[at] != 35:
        return ("err", at)
    j = at + 1
    val = 0
    while j < n and 48 <= bs[j] <= 57:
        val = val * 10 + (bs[j] - 48)
        if val > 4294967295:
            return ("err", at)
        j += 1
    if j == at + 1:
        return ("err", at)
    eq = oracle_trivia(bs, j)
    if eq == n or bs[eq] != 61:
        return ("err", at)
    k = oracle_trivia(bs, eq + 1)
    if k < n and bs[k] == 40:
        close = oracle_group(bs, k)
        if close is None:
            return ("err", at)
        semi = oracle_trivia(bs, close)
        if semi == n or bs[semi] != 59:
            return ("err", at)
        return ("ok", (val, k, k, at, semi + 1))
    if k == n or not (65 <= bs[k] <= 90 or 97 <= bs[k] <= 122):
        return ("err", at)
    h = k + 1
    while h < n and (65 <= bs[h] <= 90 or 97 <= bs[h] <= 122 or 48 <= bs[h] <= 57 or bs[h] == 95):
        h += 1
    op = oracle_trivia(bs, h)
    close = oracle_group(bs, op)
    if close is None:
        return ("err", at)
    semi = oracle_trivia(bs, close)
    if semi == n or bs[semi] != 59:
        return ("err", at)
    return ("ok", (val, k, h, at, semi + 1))


def ifclite_step_string_literal_end(text: str, open_idx: int) -> int:
    """Port of ifc-lite stepStringLiteralEnd (packages/encoding/src/step-string-end.ts)."""
    p = text.find("'", open_idx + 1)
    while p >= 0:
        if p >= 3 and ord(text[p - 1]) == 0x5C and ord(text[p - 2]) == 0x53 and ord(text[p - 3]) == 0x5C:
            p = text.find("'", p + 1)
            continue
        if p + 1 < len(text) and text[p + 1] == "'":
            p = text.find("'", p + 2)
            continue
        return p + 1
    return -1


def verify_oracle_parity(fixture_path: Path):
    vectors = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert len(vectors) == 11, f"Expected 11 vectors, got {len(vectors)}"

    for vec in vectors:
        name = vec["name"]
        lit = vec["literal"]
        raw = lit.encode("utf-8")
        assert raw[0] == 39 and raw[-1] == 39, f"{name}: malformed fixture"

        # 1. Standalone literal matches full length and ifc-lite's stepStringLiteralEnd.
        got = oracle_literal(raw, 1)
        ts_end = ifclite_step_string_literal_end(lit, 0)
        assert got == len(raw), f"{name}: oracle_literal got {got}, expected {len(raw)}"
        assert ts_end == len(lit), f"{name}: ts oracle got {ts_end}, expected {len(lit)}"

        # 2. Embedded inside a STEP record with trailing tokens & next record.
        rec = b"#1=IFCWALL(" + raw + b",42);#2=IFCSLAB($);"
        tag, res = oracle_next_any(rec, 0)
        assert tag == "ok" and res is not None, f"{name}: record scan failed"
        rid, k, h, s, e = res
        assert rid == 1 and rec[k:h] == b"IFCWALL" and e == len(b"#1=IFCWALL(" + raw + b",42);"), (
            f"{name}: wrong record framing {res}"
        )
        tag2, res2 = oracle_next_any(rec, e)
        assert tag2 == "ok" and res2 is not None and res2[0] == 2, f"{name}: second record failed"

    # Extra edge cases beyond the 11 vectors:
    # (a) Escaped backslash before S\': '\\S\'' closes at the quote after '\'!
    bs_escaped = b"'\\\\S\\'trailing'"
    assert oracle_literal(bs_escaped, 1) == len(b"'\\\\S\\'"), (
        f"escaped backslash before S\\' must close at quote: got {oracle_literal(bs_escaped, 1)}"
    )
    # (b) Unclosed \S\' (quote consumed as operand of \S\, then EOF) -> None!
    assert oracle_literal(b"'abc\\S\\'", 1) is None, "unclosed \\S\\' must return None"
    # (c) Non-printable operand after \S\ (\n = 0x0A) is NOT a page directive -> closes at '!
    assert oracle_literal(b"'\\S\\\n'", 1) == len(b"'\\S\\\n'")
    # (d) Complex entity instance: k == h points at '('
    cplx = b"#10=(IFCA(1.,'Para \\S\\' 5')IFCB(2.));"
    tag, res = oracle_next_any(cplx, 0)
    assert tag == "ok" and res is not None
    rid, k, h, s, e = res
    assert rid == 10 and k == h == 4 and cplx[k] == ord("(") and e == len(cplx)

    print(f"[PASS] Spec-oracle parity passed on all {len(vectors)} step-page-directive.json vectors + edge cases.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bazel-bin", type=Path, default=DEFAULT_BAZEL_BIN)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    args = parser.parse_args()
    verify_oracle_parity(args.fixture)
    verify_proofs_and_controls(args.bazel_bin)


if __name__ == "__main__":
    main()
