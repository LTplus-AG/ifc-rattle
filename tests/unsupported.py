"""Files that no program supports, by an oracle of its own. See support/README.md."""

import re

# Bytes outside 0x20 to 0x7E may stand in between.
PATTERN = re.compile(rb"\\[^ -~]*S[^ -~]*\\[^ -~]*'|\*[^ -~]+/|/\*/|\0")
ANSWER = (65, b"NOT SUPPORTED\n", b"")


def unsupported(source):
    return PATTERN.search(source) is not None


def answered(run):
    """A program refused the file with exactly this, and with nothing else."""
    return (run.returncode, run.stdout, run.stderr) == ANSWER
