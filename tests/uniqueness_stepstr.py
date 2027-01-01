"""Check that UNIQUE keys compare strings by the text that their STEP-21 escapes spell.

The proof trial and its negative controls run in a disposable copy of the
runfiles of uniqueness.dev. The contracts of stepstr come from this checkout and
not from the build, which can hold an older grammar. stepstr's own proofs are
not checked here; tests/stepstr.py does that.

The second part compiles relcli without proofs and runs it. That shows what the
code does, but no theorem covers that program.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUILD = ROOT.parent / "rattle-ifc-build/bazel-bin"
STEPSTR = ("--interface", "stepstr/stepstr.rti", "--contracts", "stepstr/stepstr.contracts",
           "--records", "stepstr/stepstr.contracts.records")

LIBRARY = ("core", "os", "access", "global", "alloc", "heap", "std")

CONTROLS = [
    ("skip stepstr::decode and key every string by its raw bytes", "canon",
     "return match stepstr::decode(value) {", "return match None::<Vec<u32>> {"),
    ("give malformed strings the tag of decoded text", "raw",
     "    out.push(0);\n", "    out.push(b'\\'');\n"),
    ("drop the high bits of a code point", "wide",
     "out.push((c / 65536 % 256) as u8);", "out.push(0);"),
]


def make_runfiles(build: Path, root: Path) -> Path:
    """Link the built dependencies and copy this checkout's uniqueness crate."""
    work = root / "_main"
    runfiles = build / "uniqueness/uniqueness.dev.runfiles"
    for item in runfiles.iterdir():
        if item.is_dir() and item.name != "_main":
            (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
    shutil.copytree(ROOT / "uniqueness", work / "uniqueness")
    for item in (runfiles / "_main").iterdir():
        if item.name not in ("uniqueness", "stepstr"):
            (work / item.name).symlink_to(item.resolve(), target_is_directory=item.is_dir())
    write_contracts(build, work)
    return work


def write_contracts(build: Path, work: Path) -> None:
    """Write what other crates' proofs read of this checkout's stepstr, with the options of its dev script."""
    script = (build / "stepstr/stepstr.dev").read_text(encoding="utf-8")
    words = shlex.split(next(line for line in script.splitlines() if " theorem " in line))
    options = {name: [] for name in ("--crate-name", "--interface", "--contracts", "--logic-hashes", "--checked-logic", "--logic")}
    for name, value in zip(words, words[1:]):
        if name in options:
            options[name] += [name, value]
    crate = options["--crate-name"] + options["--interface"]
    logic = options["--contracts"] + options["--logic-hashes"] + options["--checked-logic"] + options["--logic"]
    library = (build / "external/rattle+/library").resolve()
    codegen = [word for name in ("core", "std") for word in ("--codegen-interface", f"{library}/{name}/{name}.rtc")]
    (work / "stepstr").mkdir()
    source = str(ROOT / "stepstr/src/lib.rt")
    for step in (["interface", *crate, "--output", "stepstr/stepstr.rti", source],
                 ["contracts", "--library-crates", ",".join(LIBRARY), *crate, *codegen, *logic, "--threads", "4", "--untracked",
                  "--antt", f"Lib.antt={ROOT / 'stepstr/specs/Lib.antt'}", "--output", "stepstr/stepstr.contracts", source]):
        result = subprocess.run(["./../rattle+/rattle", *step], cwd=work, text=True, capture_output=True, timeout=120)
        assert result.returncode == 0, result.stderr[:2000]


def check_proofs(build: Path, root: Path) -> None:
    work = make_runfiles(build, root)
    dev = build / "uniqueness/uniqueness.dev"
    # A dev script from before the new dependency does not name stepstr yet.
    extra = () if "stepstr/stepstr.rti" in dev.read_text(encoding="utf-8") else STEPSTR
    source = work / "uniqueness/src/lib.rt"
    original = source.read_text(encoding="utf-8")

    def trial() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(dev), *extra], cwd=work, text=True, timeout=120, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=dict(os.environ, RATTLE_DEV_STATE=str(root / "dev")))

    baseline = trial()
    assert baseline.returncode == 0 and "uniqueness passes its trial" in baseline.stdout, baseline.stdout[:4000]
    print("Baseline trial: uniqueness passes with stepstr")

    for name, function, before, after in CONTROLS:
        assert original.count(before) == 1, f"{name}: expected one mutation site"
        source.write_text(original.replace(before, after), encoding="utf-8")
        result = trial()
        # Every error must be an unproved goal of the mutated function, not a syntax or type error.
        errors = re.findall(r"^error: (.*)", result.stdout, re.MULTILINE)
        assert result.returncode == 1 and errors, f"{name}: not rejected\n{result.stdout[:2000]}"
        assert all(e.startswith(f"`{function}` has goals that its tactic doesn't prove") for e in errors), (
            f"{name}: rejected for another reason\n{result.stdout[:2000]}")
        goals = re.findall(r"^    goal ([^, ]+)", result.stdout, re.MULTILINE)
        assert goals, result.stdout[:2000]
        print(f"Negative control rejected in {function} ({', '.join(goals)}): {name}")
    source.write_text(original, encoding="utf-8")
    restored = trial()
    assert restored.returncode == 0, restored.stdout[:2000]
    print(f"Negative proof controls: {len(CONTROLS)}/{len(CONTROLS)} rejected by AnTT")


def compile_unproved(build: Path, output: Path) -> None:
    """Compile relcli with this checkout's uniqueness and stepstr and the built interfaces of all other crates."""
    build = build.resolve()
    library = build / "external/rattle+/library"
    crates: dict[str, list[str]] = {}

    def visit(crate: str) -> None:
        if crate in crates:
            return
        text = (ROOT / crate / "BUILD.bazel").read_text(encoding="utf-8")
        needs = re.findall(r'"//(\w+)"', text.partition("deps")[2])
        for need in needs:
            visit(need)
        crates[crate] = needs

    visit("relcli")
    roots, below = [], []
    for name in LIBRARY:
        roots.append(",".join([f"{name}={library}/{name}/{name}.rti", *below]))
        below.append(name)
    own = {"relcli": ROOT / "relcli/src/main.rt", "uniqueness": ROOT / "uniqueness/src/lib.rt",
           "stepstr": ROOT / "stepstr/src/lib.rt"}
    for crate, needs in sorted(crates.items(), key=lambda item: item[0] in own):  # Interfaces come before sources.
        path = own.get(crate, build / crate / f"{crate}.rti")
        roots.append(",".join([f"{crate}={path}", "core", *needs, "std"]))
    tool = build / "uniqueness/uniqueness.dev.runfiles/rattle+/rattle"
    subprocess.run([str(tool), "build", "--unproved", "--threads", "4", "--crate-name", "relcli",
                    "--output", str(output), *roots], check=True, timeout=300, capture_output=True)


def keys(relcli: Path, records: list[bytes]) -> list[str]:
    source = (b"ISO-10303-21;HEADER;FILE_DESCRIPTION((''),'2;1');FILE_NAME('','',(''),(''),'','','');"
              b"FILE_SCHEMA(('IFC4'));ENDSEC;DATA;" + b"".join(records) + b"ENDSEC;END-ISO-10303-21;")
    result = subprocess.run([str(relcli)], input=b"4\n" + source, capture_output=True, timeout=60)
    assert result.returncode == 0, (result.returncode, result.stderr, records)
    return [line for line in result.stdout.decode().splitlines() if line[0] in "UN"]


def check_runtime(relcli: Path) -> None:
    def same(a: bytes, b: bytes) -> bool:
        """Compare two names of IfcPropertyEnumeration, whose UR1 has the key (Name)."""
        rows = keys(relcli, [b"#%d=IFCPROPERTYENUMERATION(%s,(IFCLABEL('x')),$);" % (i + 1, text)
                             for i, text in enumerate((a, b))])
        first, second = rows
        rule = first.split()[1]
        assert first == f"U {rule} 1 1 1" and second in (f"U {rule} 2 1 0", f"U {rule} 2 2 1"), (a, b, rows)
        return second.endswith(" 0")

    muller = [rb"'M\X\FCller'", rb"'M\X2\00FC\X0\ller'", rb"'M\S\|ller'", rb"'M\N\\X\FCller'",
              rb"'M\F\\X\fcller'", rb"'M\X4\000000FC\X0\ller'", rb"'\PB\M\S\|ller'"]
    equal = [(a, b) for i, a in enumerate(muller) for b in muller[i + 1:]] + [
        (rb"'\X\41'", b"'A'"), (rb"'\PE\\S\0'", rb"'\X2\0410\X0\'"), (rb"'\X\27'", b"''''"), (rb"'\X\5C'", rb"'\\'"),
        (b"''", rb"'\N\'"), (rb"'a\Qb'", rb"'a\Qb'")]
    different = [
        (muller[0], b"'Muller'"), (b"'a'", b"'A'"), (b"'.t.'", b"'.T.'"), (b"'#1'", b"'#01'"), (b"''", b"' '"),
        # One code point must not look like several, nor lose its high bytes.
        (rb"'\X2\0141\X0\'", rb"'\X\01\X\41'"), (rb"'\X4\00010041\X0\'", b"'A'"), (rb"'\X2\0141\X0\'", b"'A'"),
        # Malformed escapes keep their bytes, apart from each other and from any text.
        (rb"'a\Qb'", rb"'a\Rb'"), (rb"'a\Qb'", rb"'a\\Qb'"), (rb"'\X2\D800\X0\'", rb"'\X2\D801\X0\'"),
        # A key that is no string never equals one.
        (b"'A'", b".A."), (b"'35'", b"35")]
    for a, b in equal:
        assert same(a, b), (a, b)
    for a, b in different:
        assert not same(a, b), (a, b)

    # The other three rules: IfcApplication.UR1, its two-slot UR2, and IfcRoot.UR1.
    application = b"#%d=IFCAPPLICATION($,%s,%s,%s);"
    rows = keys(relcli, [application % (1, b"'1'", muller[0], b"'A'"), application % (2, rb"'\X\31'", muller[2], rb"'\X\41'"),
                         application % (3, b"'2'", muller[1], b"'B'")])
    assert sorted(row.split(" ", 2)[2] for row in rows) == sorted(["1 1 1", "2 1 0", "3 3 1"] * 2), rows
    rows = keys(relcli, [b"#%d=IFCWALL(%s,$,$,$,$,$,$,$,$);" % (i + 1, text) for i, text in enumerate((
        b"'0000000000000000000010'", rb"'\X\30000000000000000000010'"))])
    assert [row.split(" ", 2)[2] for row in rows] == ["1 1 1", "2 1 0"], rows
    print(f"Runtime (unproved relcli): {len(equal)} equal and {len(different)} different pairs, all four UNIQUE rules")


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bazel-bin", type=Path, default=DEFAULT_BUILD)
    args = cli.parse_args()
    build = args.bazel_bin.resolve()
    for needed in ("uniqueness/uniqueness.dev", "stepstr/stepstr.dev"):
        if not (build / needed).is_file():
            raise SystemExit(f"Missing {build / needed}; build //uniqueness and //stepstr first")
    with tempfile.TemporaryDirectory(prefix="rattle-uniqueness-stepstr-") as temp:
        check_proofs(build, Path(temp))
        relcli = Path(temp) / "relcli"
        compile_unproved(build, relcli)
        check_runtime(relcli)


if __name__ == "__main__":
    main()
