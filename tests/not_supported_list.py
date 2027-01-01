#!/usr/bin/env python3
"""Every program of the build either asks `support` about its IFC bytes, or has a written reason.

Usage: not_supported_list.py [ROOT]
       not_supported_list.py --self-test
The list is tests/not_supported.json. A new program that is missing there makes this check fail.
"""
import json
import pathlib
import re
import shutil
import sys
import tempfile

LIST = "tests/not_supported.json"
CALL = re.compile(r"\bsupport::supported\s*\(")
REFUSE = re.compile(r"\breturn\s+support::refuse\s*\(\s*\)\s*;")
SKIPPED = {".git", ".rattle", "dist", "__pycache__"}


def files(root):
    for path in sorted(root.rglob("*")):
        parts = path.relative_to(root).parts
        if path.is_file() and not any(p in SKIPPED or p.startswith("bazel-") for p in parts):
            yield path


def code(path):
    """Rattle source without comments and texts, so that a mention is not a call."""
    text = path.read_text("utf-8")
    return re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', " ", text, flags=re.S)


def problems(root):
    found = []
    listed = json.loads((root / LIST).read_text("utf-8"))
    call, reasons = listed["call"], listed["no_call"]
    for package in sorted(set(call) & set(reasons)):
        found.append(f"{package}: stands in both lists")
    for package, entry in sorted(reasons.items()):
        if len(entry) != 2 or len(str(entry[1]).split()) < 5:
            found.append(f"{package}: no written reason")
    built = {}
    mains = set()
    for path in files(root):
        package = path.parent.relative_to(root).as_posix()
        if path.name in ("BUILD", "BUILD.bazel") or path.suffix == ".bzl":
            text = re.sub(r"#[^\n]*", "", path.read_text("utf-8"))
            blocks = re.findall(r"^rattle_binary\((.*?)^\)", text, re.S | re.M)
            # One mention in `load`, one per program. Anything else would be a program this check can't see.
            if text.count("rattle_binary") != len(blocks) + (1 if blocks else 0) or len(blocks) > 1:
                found.append(f"{path.relative_to(root)}: `rattle_binary` is used in a way this check can't read")
            for name in re.findall(r"\b(\w+_binary)\s*\(", text):
                if name != "rattle_binary":
                    found.append(f"{path.relative_to(root)}: unknown kind of program `{name}`")
            if blocks:
                built[package] = blocks[0]
        elif path.suffix == ".rt" and re.search(r"^\s*(?:pub\s+)?fn\s+main\s*\(", code(path), re.M):
            if path.name != "main.rt" or path.parent.name != "src":
                if not re.search(r"(^|/)(proofs|tests|specs|sources|examples)(/|$)", package):
                    found.append(f"{path.relative_to(root)}: `main` outside <package>/src/main.rt")
            else:
                mains.add(path.parent.parent.relative_to(root).as_posix())
    for package in sorted(mains ^ set(built)):
        found.append(f"{package}: src/main.rt and `rattle_binary` don't belong together")
    for package in sorted(set(built) - set(call) - set(reasons)):
        found.append(f"{package}: new program without the call and without a written reason in {LIST}")
    for package in sorted((set(call) | set(reasons)) - set(built)):
        found.append(f"{package}: in the list, but not in the build")
    for package, block in sorted(built.items()):
        source = root / package / "src/main.rt"
        text = code(source) if source.exists() else ""
        depends = '"//support"' in block or '"//support:support"' in block
        asks = bool(CALL.search(text))
        refuses = bool(REFUSE.search(text))
        if package in call:
            if not depends:
                found.append(f"{package}: BUILD.bazel doesn't depend on //support")
            if not asks:
                found.append(f"{package}: main.rt doesn't call support::supported")
            if not refuses:
                found.append(f"{package}: main.rt doesn't end with support::refuse")
        elif package in reasons and (depends or asks or refuses):
            found.append(f"{package}: has a reason for no call, but uses support")
    release = (root / "scripts/verify-release.sh").read_text("utf-8")
    shipped = set(re.findall(r"^(\w+) ([\w-]+)$", release.split("<<'BINARIES'\n")[1].split("\nBINARIES")[0], re.M))
    names = set(call.items()) | {(p, e[0]) for p, e in reasons.items()}
    for package, name in sorted(shipped ^ names):
        found.append(f"{package} {name}: differs between {LIST} and scripts/verify-release.sh")
    return found, len(built)


def self_test(root):
    """Add made-up programs to a copy and check that each one is noticed, and for the right reason."""
    build = 'load("@rattle//bazel:rules.bzl", "rattle_binary")\n\nrattle_binary(\n    name = "%s",\n    deps = [%s],\n)\n'
    plain = "fn main() -> u8 { 0 }\n"
    with tempfile.TemporaryDirectory() as scratch:
        def tree(name):
            copy = pathlib.Path(scratch) / name
            for path in files(root):
                relative = path.relative_to(root)
                if path.suffix in (".rt", ".bzl") or path.name.startswith("BUILD") or relative.as_posix() in (LIST, "scripts/verify-release.sh"):
                    (copy / relative).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, copy / relative)
            # The example starts from a tree in which every listed program is right.
            listed = json.loads((copy / LIST).read_text("utf-8"))
            for package in listed["call"]:
                (copy / package / "BUILD.bazel").write_text(build % (package, '"//support"'))
                (copy / package / "src/main.rt").write_text(
                    "fn main() -> u8 {\n    if !support::supported(&input) { return support::refuse(); }\n    0\n}\n")
            return copy, listed

        def add(copy, text=plain, deps=""):
            (copy / "madeup/src").mkdir(parents=True)
            (copy / "madeup/BUILD.bazel").write_text(build % ("madeup", deps))
            (copy / "madeup/src/main.rt").write_text(text)

        def put(copy, listed):
            (copy / LIST).write_text(json.dumps(listed))

        def ship(copy, line):
            path = copy / "scripts/verify-release.sh"
            path.write_text(path.read_text().replace("\nBINARIES", f"\n{line}\nBINARIES"))

        def expect(name, copy, *wanted):
            got, _ = problems(copy)
            if len(got) != len(wanted) or any(w not in g for w, g in zip(wanted, got)):
                raise SystemExit(f"self-test {name}: expected {wanted}, got {got}")
            print(f"self-test {name}: {got[0] if got else 'green'}")

        copy, _ = tree("right")
        expect("unchanged", copy)
        copy, _ = tree("new")
        add(copy)
        expect("new program", copy, "madeup: new program without the call")
        copy, _ = tree("calls")
        add(copy, "fn main() -> u8 { if !support::supported(b) { return support::refuse(); } 0 }\n", '"//support"')
        expect("new program that calls but isn't listed", copy, "madeup: new program without the call")
        copy, listed = tree("empty")
        add(copy)
        listed["no_call"]["madeup"] = ["madeup", ""]
        put(copy, listed)
        ship(copy, "madeup madeup")
        expect("empty reason", copy, "madeup: no written reason")
        copy, listed = tree("reason")
        add(copy)
        listed["no_call"]["madeup"] = ["madeup", "It takes two numbers and never an IFC file."]
        put(copy, listed)
        ship(copy, "madeup madeup")
        expect("written reason", copy)
        copy, listed = tree("comment")
        add(copy, "// support::supported(b) return support::refuse();\n" + plain, '"//support"')
        listed["call"]["madeup"] = "madeup"
        put(copy, listed)
        ship(copy, "madeup madeup")
        expect("call only in a comment", copy, "doesn't call", "doesn't end with")
        copy, _ = tree("removed")
        (copy / "parse/src/main.rt").write_text(plain)
        expect("call taken out", copy, "parse: main.rt doesn't call", "parse: main.rt doesn't end with")
        copy, _ = tree("nobuild")
        (copy / "madeup/src").mkdir(parents=True)
        (copy / "madeup/src/main.rt").write_text(plain)
        expect("main without a program", copy, "don't belong together")
        copy, _ = tree("alias")
        (copy / "madeup").mkdir()
        (copy / "madeup/BUILD.bazel").write_text('load("@rattle//bazel:rules.bzl", other = "rattle_binary")\nother(name = "madeup")\n')
        expect("program under another name", copy, "in a way this check can't read")


if __name__ == "__main__":
    here = pathlib.Path(__file__).resolve().parent.parent
    if sys.argv[1:] == ["--self-test"]:
        self_test(here)
        raise SystemExit(0)
    wrong, count = problems(pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else here)
    for line in wrong:
        print(line)
    if wrong:
        raise SystemExit(f"{len(wrong)} problems in {count} programs")
    print(f"{count} programs: each one asks support, or has a written reason")
