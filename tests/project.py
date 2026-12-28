"""The global project constraint must refer to declaration keywords in a complete parse."""
import argparse
from pathlib import Path
import subprocess

from parser import build
from real_model import data_body


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()

    def check(data, expected):
        out = subprocess.run([args.project], input=data, stdout=subprocess.PIPE)
        assert out.returncode == expected and not out.stdout, (data[:96], out)

    one = b"#1=IFCPROJECT();"
    two = b"#2=IfcProject();"
    rest = b"#3=IFCPROJECTLIBRARY('IFCPROJECT');/*#4=IFCPROJECT();*/#4=IFCPROJECTEDCRS();"
    for data in (b"", one, two, rest, one+rest, rest+two, b"#42=IFCPROJECTX();"+one):
        check(build(data)[0], 0)
    for data in (one+two, one+one, rest+two+one, two+rest+one):
        check(build(data)[0], 2)
        check(build(data)[0]+b"!", 1)
    check(build(one + rest)[0].replace(b"();", b"(,);"), 1)
    check(build(one + b"#1=IFCWALL();")[0], 3)
    check(build(one + b"#2=IFCWALL(#9999);")[0], 3)
    if args.model:
        data_body(args.model)
        source = args.model.read_bytes()
        check(source, 0)
        check(source.replace(b"#66= IFCPROJECT", b"#123456= IFCPROJECT();#66= IFCPROJECT"), 2)
    print("Whole-file project count passed exact keywords, duplicates, shielding and late syntax errors.")
